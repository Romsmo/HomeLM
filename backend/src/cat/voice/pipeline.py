"""Sprachpipeline: Audio rein -> VAD -> STT -> Dialog -> TTS-Stücke raus, mit Latenzmessung."""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from cat.voice.fast_stt import NOT_ADDRESSED, UNCLEAR, UNDERSTOOD, Rate
from cat.voice.sentences import SentenceChunker
from cat.voice.vad import Segmenter, SegmentEvent, VadConfig
from cat.voice.wake import WakeDetector, WakeWindow

log = logging.getLogger("cat.voice")


UNDERSTOOD_PAUSE_S = 0.7  # die erste Stufe weiß schon, was zu tun ist
QUESTION_PAUSE_S = 0.8  # eine fertige Frage an das Modell
_CLOSED = re.compile(r"[\w%?!.]\s*$")
# "Stell einen Timer auf zwölf Minuten" (und dreißig?), "Erinnere mich um acht" (woran?)
_DANGLING = re.compile(
    r"^(?:erinner\w*|sag\w*|merk\w*|schreib\w*)\b(?!.*\b(?:an|dass|liste)\b)|"
    r"\b(?:und|oder|aber|mit|auf|um|in|im|am|bei|von|für|der|die|das|den|dem|ein|eine|einen|wenn|dass|weil)"
    r"\W*$",
    re.IGNORECASE,
)


class Stt(Protocol):
    async def transcribe(self, pcm: bytes, prompt: str = "", rate: Rate | None = None) -> str: ...


class Tts(Protocol):
    sample_rate: int

    def synthesize(self, text: str) -> Any:  # AsyncIterator[bytes]
        ...


@dataclass(frozen=True)
class Reply:
    """Ergebnis des Dialogs: Antworttext und Zeit bis zur ersten Ausgabe."""

    text: str
    first_output_s: float | None = None
    fastpath: bool = False


# (Text, Raum, on_delta) -> Antwort. Wird von dialog.handle_user_text bedient.
HandleText = Callable[[str, str | None, Callable[[str], Awaitable[None]]], Awaitable[Reply]]
SendJson = Callable[[dict[str, Any]], Awaitable[None]]
SendAudio = Callable[[bytes], Awaitable[None]]
StateHook = Callable[[str], Awaitable[None]]
# Ist der erkannte Satz für sich vollständig? Dann muss niemand die ganze Pause abwarten.
Complete = Callable[[str], bool]


@dataclass
class Latency:
    """Zeiten in Millisekunden, gemessen ab dem erkannten Ende der Äußerung."""

    pause_ms: int = 0  # Stille, bis das Ende feststand
    stt_ms: int = 0
    first_token_ms: int | None = None  # Dialog: erstes Wort bzw. Fast-Path-Antwort
    first_audio_ms: int | None = None  # bis das erste Audio rausgeht
    total_ms: int = 0
    via_fastpath: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def as_event(self) -> dict[str, Any]:
        return {"type": "voice.latency", **{k: v for k, v in self.__dict__.items() if k != "extra"}}


class VoiceEngine:
    """Geladene Modelle, einmal pro Prozess. Die Sitzungen teilen sie sich."""

    def __init__(
        self,
        stt: Stt,
        tts: Tts,
        vad_factory: Callable[[], Callable[..., float]],
        vad_config: VadConfig | None = None,
        prompt: Callable[[], str] = lambda: "",
    ) -> None:
        self.stt = stt
        self.tts = tts
        self._vad_factory = vad_factory
        self.vad_config = vad_config or VadConfig()
        self.prompt = prompt
        # Ein Sprach-Auftrag zur Zeit: STT und TTS laufen auf der CPU des Heimservers.
        self.lock = asyncio.Lock()
        self.ready = False
        self.error: str | None = None
        self.speaker: Any = None  # SpeakerEncoder, wenn die Stimmerkennung geladen ist

    def new_segmenter(self, min_speech_s: float | None = None) -> Segmenter:
        config = self.vad_config
        if min_speech_s is not None:
            config = replace(config, min_speech_s=min_speech_s)
        return Segmenter(self._vad_factory(), config)


class VoiceSession:
    """Eine Audio-Verbindung (Browser oder Satellit). Halbduplex: Während Cat denkt oder
    spricht, wird eingehendes Audio verworfen (kein Echo, keine Selbstgespräche)."""

    def __init__(
        self,
        engine: VoiceEngine,
        handle_text: HandleText,
        send_json: SendJson,
        send_audio: SendAudio,
        room: str | None = None,
        on_state: StateHook | None = None,
        wake: WakeDetector | None = None,
        min_speech_s: float | None = None,
        complete: Complete | None = None,
        understands: Callable[[str], Awaitable[bool]] | None = None,
    ) -> None:
        self._engine = engine
        self._understands = understands  # siehe voice/fast_stt.py
        self._complete = complete
        self._handle_text = handle_text
        self._send_json = send_json
        self._send_audio = send_audio
        self.room = room
        self._on_state = on_state
        self._segmenter = engine.new_segmenter(min_speech_s)
        self._busy = False
        self._tasks: set[asyncio.Task[None]] = set()
        # Aktivierungsphrase (nur Browser): ohne sie und ohne offenes Gesprächsfenster
        # wird eine Äußerung verworfen.
        self._wake = wake
        self._sentences: asyncio.Queue[str | None] | None = None
        self.last_pcm: bytes | None = None  # die Äußerung, für die Stimmerkennung
        self.channel = f"voice:{uuid.uuid4().hex[:8]}"
        self._guess: tuple[bytes, asyncio.Task[str]] | None = None  # vorgezogene Erkennung
        self._next_guess: bytes | None = None  # die nächste Pause, solange noch eine läuft
        self._understood: str | None = None  # der letzte Text, den Cat sicher versteht
        self._window = WakeWindow(wake.followup_s) if wake else None

    async def _state(self, name: str) -> None:
        await self._send_json({"type": "voice.state", "state": name})
        if self._on_state:
            await self._on_state(name)

    async def feed(self, pcm: bytes) -> None:
        if self._busy or not self._engine.ready:
            return
        await self._handle(self._segmenter.feed(pcm))

    async def finish(self) -> None:
        """Das Gerät meldet das Ende der Aufnahme: nicht mehr auf die Pause warten."""
        if not self._busy and self._engine.ready:
            await self._handle(self._segmenter.flush())

    @property
    def busy(self) -> bool:
        """Eine Äußerung ist vollständig und wird gerade beantwortet."""
        return self._busy

    async def wait(self) -> None:
        """Wartet, bis die laufende Antwort fertig ist."""
        if self._tasks:
            await asyncio.wait(set(self._tasks))

    async def _handle(self, events: list[SegmentEvent]) -> None:
        for event in events:
            if event.kind == "start":
                await self._state("listening")
            elif event.kind == "timeout":
                await self._send_json({"type": "voice.timeout"})
                await self._state("idle")
            elif event.kind == "pause":
                self._start_guess(event.pcm)
            elif event.kind == "end":
                self._busy = True
                task = asyncio.create_task(self._utterance(event.pcm, event.pause_s))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                return  # alles Weitere gehört schon zur Antwortphase

    async def _transcribe(self, pcm: bytes, guessing: bool = False) -> str:
        async def rate(text: str) -> int:
            if guessing and not self._segmenter.silent_since(pcm):
                return UNDERSTOOD  # es geht schon weiter: keine Gegenprobe für einen halben Satz
            return await self._rate(text)

        return await self._engine.stt.transcribe(
            pcm, self._engine.prompt(), rate if self._understands else None
        )

    async def _rate(self, text: str) -> int:
        """Wie viel Cat mit einem erkannten Text anfangen kann (voice/fast_stt.py)."""
        assert self._understands is not None
        if self._wake is not None and self._window is not None:
            heard = self._wake.match(text)
            if heard.woke:
                text = heard.rest
                if not text:
                    return UNDERSTOOD  # nur "Hey Cat"
            elif not self._window.is_open:
                return NOT_ADDRESSED
        if not await self._understands(text):
            return UNCLEAR
        self._understood = text
        return UNDERSTOOD

    def _start_guess(self, pcm: bytes) -> None:
        """Die Pause ist noch nicht lang genug, aber meistens ist der Satz zu Ende: schon
        erkennen. Nur, wenn die Spracheinheit gerade frei ist."""
        if self._guess and not self._guess[1].done():
            self._next_guess = pcm  # der Satz ging weiter: gleich danach diesen erkennen
            return
        if self._engine.lock.locked():
            return

        async def run() -> str:
            async with self._engine.lock:
                return await self._transcribe(pcm, guessing=True)

        def done(task: asyncio.Task[str]) -> None:
            if task.cancelled():
                return
            newer, self._next_guess = self._next_guess, None
            if newer is not None and not self._busy and self._segmenter.silent_since(newer):
                self._start_guess(newer)
            elif task.exception() is None:
                self._finish_early(pcm, task.result())

        task = asyncio.create_task(run())
        task.add_done_callback(done)
        self._guess = (pcm, task)

    def _finish_early(self, pcm: bytes, text: str) -> None:
        """Ein vollständiger Befehl, und niemand spricht weiter: sofort antworten. Bei anderen
        Sätzen genügt eine kürzere Pause, wenn sie verstanden oder klar zu Ende sind."""
        if self._busy or self._complete is None or not self._segmenter.silent_since(pcm):
            return
        if self._wake is not None and self._window is not None:
            heard = self._wake.match(text)
            if not heard.woke and not self._window.is_open:
                return
            text = heard.rest if heard.woke else text
        if not text:
            return
        if not self._complete(text):
            wait = self._enough_pause(text) - self._segmenter.silence_s
            if wait > 0:
                task = asyncio.create_task(self._finish_later(pcm, wait))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                return
        self._finish_now()

    def _enough_pause(self, text: str) -> float:
        full = self._engine.vad_config.silence_s
        if len(text.split()) < 3 or not _CLOSED.search(text) or _DANGLING.search(text):
            return full
        if text == self._understood:
            return min(full, UNDERSTOOD_PAUSE_S)
        return min(full, QUESTION_PAUSE_S) if text.rstrip().endswith("?") else full

    async def _finish_later(self, pcm: bytes, wait: float) -> None:
        await asyncio.sleep(wait)
        if not self._busy and self._segmenter.silent_since(pcm):
            self._finish_now()

    def _finish_now(self) -> None:
        # Sofort abschließen: Was ab jetzt kommt, gehört nicht mehr zu diesem Satz.
        events = self._segmenter.flush()
        if any(e.kind == "end" for e in events):
            task = asyncio.create_task(self._handle(events))
            self._busy = True
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _guessed(self, pcm: bytes) -> str | None:
        """Der schon erkannte Text, None wenn danach noch weitergesprochen wurde."""
        guess, self._guess = self._guess, None
        if guess is None or guess[0] != pcm:
            return None
        try:
            return await guess[1]
        except Exception:
            log.warning("Vorgezogene Erkennung fehlgeschlagen, zweiter Versuch")
            return None

    async def _utterance(self, pcm: bytes, pause_s: float) -> None:
        latency = Latency(pause_ms=round(pause_s * 1000))
        t0 = time.perf_counter()
        ignored = False

        def since() -> int:
            return round((time.perf_counter() - t0) * 1000)

        try:
            thinking = self._guess is not None and self._guess[0] == pcm
            if thinking:
                await self._state("thinking")
            text = await self._guessed(pcm)
            async with self._engine.lock:
                if not thinking:
                    await self._state("thinking")
                if text is None:
                    text = await self._transcribe(pcm)
                latency.stt_ms = since()
                if not text:
                    await self._send_json({"type": "voice.empty"})
                    return
                if self._wake is not None and self._window is not None:
                    heard = self._wake.match(text)
                    if heard.woke:
                        text = heard.rest
                    elif not self._window.is_open:
                        ignored = True  # nicht an Cat gerichtet: verwerfen, nichts speichern
                        await self._send_json({"type": "voice.ignored"})
                        return
                    if not text:
                        await self._send_json({"type": "voice.woke"})
                        await self._say(self._wake.ack(), latency, since)
                        await self._open_window()
                        return
                await self._send_json({"type": "voice.transcript", "text": text})
                self.last_pcm = pcm
                await self._answer(text, latency, since)
                await self._open_window()
        except Exception:
            log.exception("Sprachverarbeitung fehlgeschlagen")
            await self._send_json(
                {"type": "error", "message": "Die Sprachverarbeitung ist fehlgeschlagen."}
            )
        finally:
            latency.total_ms = since()
            if not ignored:
                await self._send_json(latency.as_event())
                log.info(
                    "voice latency: pause=%s stt=%s first_token=%s first_audio=%s total=%s ms "
                    "(fastpath=%s)",
                    latency.pause_ms,
                    latency.stt_ms,
                    latency.first_token_ms,
                    latency.first_audio_ms,
                    latency.total_ms,
                    latency.via_fastpath,
                )
            self._segmenter.reset()
            self._busy = False
            await self._state("idle")

    async def announce(self, text: str) -> bool:
        """Eine Durchsage ohne vorherige Frage (Verwaltung). False, wenn gerade gesprochen wird."""
        if self._busy or not self._engine.ready:
            return False
        self._busy = True
        try:
            async with self._engine.lock:
                await self._say(text, Latency(), lambda: 0, expects_reply=False)
            return True
        finally:
            self._segmenter.reset()
            self._busy = False
            await self._state("idle")

    async def say_filler(self, text: str) -> None:
        """Füllsatz sprechen, während Cat noch nachdenkt (nicht Teil der Antwort)."""
        if self._sentences is not None:
            await self._sentences.put(text)

    async def _open_window(self) -> None:
        """Nach einer Antwort darf der Nutzer ohne Phrase weitersprechen."""
        if self._window is not None:
            self._window.open()
            await self._send_json({"type": "voice.window", "seconds": self._window._seconds})

    async def _say(
        self,
        text: str,
        latency: Latency,
        since: Callable[[], int],
        expects_reply: bool = True,
    ) -> None:
        """Einen kurzen Satz sprechen (Rückmeldung), ohne Dialog."""
        started = False
        async for chunk in self._engine.tts.synthesize(text):
            if not started:
                started = True
                latency.first_audio_ms = since()
                await self._state("speaking")
                await self._send_json(
                    {
                        "type": "tts.start",
                        "rate": self._engine.tts.sample_rate,
                        "channels": 1,
                        "format": "s16le",
                    }
                )
            await self._send_audio(chunk)
        if started:
            await self._send_json({"type": "tts.end", "expects_reply": expects_reply})

    async def _answer(self, text: str, latency: Latency, since: Callable[[], int]) -> None:
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        chunker = SentenceChunker()
        self._sentences = sentences
        spoken: list[str] = []
        started = False

        async def on_delta(delta: str) -> None:
            for sentence in chunker.feed(delta):
                await sentences.put(sentence)

        async def speak() -> None:
            nonlocal started
            while (sentence := await sentences.get()) is not None:
                spoken.append(sentence)
                async for chunk in self._engine.tts.synthesize(sentence):
                    if not started:
                        started = True
                        latency.first_audio_ms = since()
                        await self._state("speaking")
                        await self._send_json(
                            {
                                "type": "tts.start",
                                "rate": self._engine.tts.sample_rate,
                                "channels": 1,
                                "format": "s16le",
                            }
                        )
                    await self._send_audio(chunk)

        speaker = asyncio.create_task(speak())
        try:
            reply = await self._handle_text(text, self.room, on_delta)
            if (rest := chunker.flush()) is not None:
                await sentences.put(rest)
        except asyncio.CancelledError:
            speaker.cancel()  # abgebrochen: nicht noch die restlichen Sätze erzeugen
            raise
        finally:
            self._sentences = None
            await sentences.put(None)
            await speaker
        if reply.first_output_s is not None:
            # Der Dialog beginnt direkt nach der Erkennung: STT-Zeit plus Zeit bis zum ersten Wort.
            latency.first_token_ms = round(latency.stt_ms + reply.first_output_s * 1000)
        latency.via_fastpath = reply.fastpath
        await self._send_json({"type": "voice.reply", "text": reply.text})
        if started:
            await self._send_json(
                {"type": "tts.end", "expects_reply": reply.text.rstrip().endswith("?")}
            )

    async def close(self) -> None:
        if self._guess is not None:
            self._guess[1].cancel()
            self._guess = None
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
