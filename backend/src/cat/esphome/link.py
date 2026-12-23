"""Verbindung zu einem ESPHome-Satelliten: aufbauen, halten, Gespräche annehmen."""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aioesphomeapi import (
    APIClient,
    APIConnectionError,
    EntityInfo,
    EntityState,
    InvalidEncryptionKeyAPIError,
    RequiresEncryptionAPIError,
    VoiceAssistantConfigurationResponse,
    VoiceAssistantEventType,
    VoiceAssistantFeature,
)

from cat.dialog import handle_user_text
from cat.esphome.audio import AudioShelf, ReplyStream, paced_chunks
from cat.esphome.entities import KINDS, EntityError, command, describe, entity_key
from cat.esphome.store import EsphomeDevice
from cat.esphome.turn import Turn
from cat.state import AppState
from cat.voice.audio import duration_s
from cat.voice.pipeline import Reply, VoiceSession
from cat.ws.protocol import VoiceState

log = logging.getLogger("cat.esphome")

RETRY_MIN_S = 2.0
RETRY_MAX_S = 60.0
CONFIG_TIMEOUT_S = 10.0


class DeviceOffline(RuntimeError):
    """Das Gerät ist gerade nicht verbunden oder antwortet nicht (Text für den Nutzer)."""


def _reason(exc: BaseException) -> str:
    if isinstance(exc, InvalidEncryptionKeyAPIError):
        return "Der Geräteschlüssel passt nicht."
    if isinstance(exc, RequiresEncryptionAPIError):
        return "Das Gerät verlangt einen Geräteschlüssel."
    return "Das Gerät ist nicht erreichbar."


class DeviceLink:
    def __init__(
        self, state: AppState, device: EsphomeDevice, key: str | None, shelf: AudioShelf
    ) -> None:
        self.device = device
        self.key = key
        self._state = state
        self._shelf = shelf
        self._client: APIClient | None = None  # nur gesetzt, solange verbunden
        self._task: asyncio.Task[None] | None = None
        self._jobs: set[asyncio.Task[None]] = set()
        self._turn: Turn | None = None
        self._turn_task: asyncio.Task[None] | None = None
        self._push_task: asyncio.Task[None] | None = None  # Ersatzweg, siehe _push_audio
        self._channel = f"esphome:{uuid.uuid4().hex[:8]}"
        self._entities: dict[str, EntityInfo] = {}
        self._states: dict[str, EntityState] = {}
        self._wake: VoiceAssistantConfigurationResponse | None = None
        self._api_audio = False
        self.since: float | None = None
        self.model = ""
        self.firmware = ""
        self.error: str | None = None if key else "Der Geräteschlüssel fehlt."

    # --- Lebenszyklus ---

    def start(self) -> None:
        if self.key:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        wait = RETRY_MIN_S
        while True:
            try:
                async with self._connected() as gone:
                    wait = RETRY_MIN_S
                    await gone.wait()
                self.error = "Die Verbindung wurde getrennt."
            except (APIConnectionError, OSError, TimeoutError) as exc:
                if (reason := _reason(exc)) != self.error:
                    self.error = reason
                    log.warning("Satellit %s: %s (%s)", self.device.id, reason, exc)
            except Exception:
                self.error = "Unerwarteter Fehler, Details im Log."
                log.exception("Satellit %s: Verbindung fehlgeschlagen", self.device.id)
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MAX_S)

    @asynccontextmanager
    async def _connected(self) -> AsyncIterator[asyncio.Event]:
        gone = asyncio.Event()

        async def on_stop(expected: bool) -> None:
            gone.set()

        client = APIClient(
            self.device.host,
            self.device.port,
            client_info="Cat",
            noise_psk=self.key,
            timezone=self._state.settings.timezone,
        )
        try:
            await client.connect(on_stop=on_stop, log_errors=False)
            info, entities, _ = await client.device_info_and_list_entities()
            self.model = " ".join(p for p in (info.manufacturer, info.model) if p)
            self.firmware = info.project_version or info.esphome_version
            self._entities = {entity_key(e): e for e in entities if type(e) in KINDS}
            self._states = {}
            client.subscribe_states(self._on_state)
            features = info.voice_assistant_feature_flags_compat(client.api_version)
            if not features & VoiceAssistantFeature.API_AUDIO:
                raise APIConnectionError("Das Gerät hat keinen Sprachassistenten")
            # Diese Fähigkeit meldet techo5 erst, wenn es eine Antwort nicht per HTTP holen konnte.
            self._api_audio = bool(features & VoiceAssistantFeature.SPEAKER)
            self._client = client
            client.subscribe_voice_assistant(
                handle_start=self._on_start, handle_stop=self._on_stop, handle_audio=self._on_audio
            )
            self._wake = await client.get_voice_assistant_configuration(CONFIG_TIMEOUT_S)
            self.since, self.error = time.time(), None
            log.info("Satellit %s (Raum %s) verbunden", self.device.id, self.device.room)
            yield gone
        finally:
            self._client = None
            self.since = None
            self._wake = None
            self._cancel_turn()
            for job in list(self._jobs):
                job.cancel()
            await asyncio.gather(*self._jobs, return_exceptions=True)
            self._state.people.drop_channel(self._channel)
            client.force_disconnect()

    def _spawn(self, coro: Any) -> asyncio.Task[None]:
        task: asyncio.Task[None] = asyncio.create_task(coro)
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)
        return task

    # --- Gespräch ---

    async def _on_start(self, _conversation: str, _flags: int, _audio: Any, wake: Any) -> int:
        self._cancel_turn()
        self._cancel_push()
        turn = Turn(self._send_event, self._open_audio)
        engine = self._state.voice
        if engine is None or not engine.ready:
            turn.fail("cat-not-ready", "Die Spracherkennung von Cat ist nicht bereit.")
            return 0
        log.info("Satellit %s: Gespräch (Wake-Word %s)", self.device.id, wake or "keins")
        self._turn = turn
        self._turn_task = self._spawn(self._converse(turn))
        return 0  # Audio kommt über diese Verbindung, nicht über einen eigenen Port

    async def _on_audio(self, data: bytes, _second: bytes | None = None) -> None:
        if self._turn is not None:
            self._turn.feed(data)

    async def _on_stop(self, aborted: bool) -> None:
        if aborted:
            self._cancel_push()
        if self._turn is None:
            return
        if aborted:
            self._turn.abandon()
            self._cancel_turn()
        else:
            self._turn.end_of_audio()

    def _cancel_turn(self) -> None:
        if self._turn_task is not None:
            self._turn_task.cancel()
        self._turn = self._turn_task = None

    def _cancel_push(self) -> None:
        """Der Rest einer unterbrochenen Antwort darf nicht in das nächste Gespräch laufen."""
        if self._push_task is not None and not self._push_task.done():
            self._push_task.cancel()
            self._send_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_STREAM_END, {})
        self._push_task = None

    async def _converse(self, turn: Turn) -> None:
        state = self._state
        assert state.voice is not None

        async def handle_text(text: str, room: str | None, on_delta: Any) -> Reply:
            return await handle_user_text(
                state,
                text,
                room,
                spoken=True,
                on_delta=on_delta,
                on_filler=lambda filler: session.say_filler(filler),
                channel=self._channel,
                voice_pcm=session.last_pcm,
                manage_voice_state=False,
                wait=True,
            )

        async def on_state(name: str) -> None:
            if name in ("listening", "thinking"):
                state.touch()  # Hintergrundaufgaben des Modells machen Platz
            await state.emit(VoiceState(state=name))  # type: ignore[arg-type]

        # In einem Thread: Das Laden des VAD-Modells würde sonst alle Verbindungen kurz anhalten.
        session = await asyncio.to_thread(
            VoiceSession,
            state.voice,
            handle_text,
            turn.on_json,
            turn.on_audio,
            room=self.device.room,
            on_state=on_state,
        )
        try:
            await turn.run(session)
        finally:
            await state.emit(VoiceState(state="idle"))
            if self._turn is turn:
                self._turn = self._turn_task = None

    def _send_event(self, event: VoiceAssistantEventType, data: dict[str, str]) -> None:
        if self._client is None:
            return
        try:
            self._client.send_voice_assistant_event(event, data)
        except APIConnectionError:
            log.debug("Satellit %s: Ereignis %s nicht zugestellt", self.device.id, event)

    def _open_audio(self, stream: ReplyStream) -> None:
        if self._api_audio:
            self._push_task = self._spawn(self._push_audio(stream))
            return
        event = VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END
        self._send_event(event, {"url": self._url(stream)})

    def _url(self, stream: ReplyStream) -> str:
        base = self._state.settings.audio_url
        return f"{base}/api/esphome/audio/{self._shelf.put(stream)}.wav"

    async def _push_audio(self, stream: ReplyStream) -> None:
        """Ersatzweg: Ton über die Geräteverbindung (nur 16 kHz)."""
        self._send_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_STREAM_START, {})
        try:
            async for chunk in paced_chunks(stream):
                if self._client is None:
                    return
                self._client.send_voice_assistant_audio(chunk)
        except APIConnectionError:
            return
        self._send_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_STREAM_END, {})

    # --- Verwaltung ---

    def _on_state(self, state: EntityState) -> None:
        self._states[entity_key(state)] = state

    def _online(self) -> APIClient:
        if self._client is None:
            raise DeviceOffline("Das Gerät ist nicht verbunden.")
        return self._client

    def status(self) -> dict[str, Any]:
        wake = self._wake
        return {
            "id": self.device.id,
            "name": self.device.name,
            "room": self.device.room,
            "host": self.device.host,
            "port": self.device.port,
            "has_key": self.key is not None,
            "connected": self.since is not None,
            "since": self.since,
            "error": self.error,
            "model": self.model,
            "firmware": self.firmware,
            "wake_words": [{"id": w.id, "phrase": w.wake_word} for w in wake.available_wake_words]
            if wake
            else [],
            "active_wake_words": list(wake.active_wake_words) if wake else [],
            "max_wake_words": wake.max_active_wake_words if wake else 0,
        }

    def entities(self) -> list[dict[str, Any]]:
        self._online()
        return [describe(info, self._states.get(key)) for key, info in self._entities.items()]

    def set_entity(self, key: str, value: Any) -> str:
        """Setzt eine Einstellung und gibt ihren Namen zurück (für das Audit-Log)."""
        client = self._online()
        info = self._entities.get(key)
        if info is None:
            raise EntityError("Diese Einstellung gibt es nicht.")
        run = command(client, info, value)
        try:
            run()
        except APIConnectionError as exc:
            raise DeviceOffline("Das Gerät antwortet nicht.") from exc
        return info.name

    async def set_wake_words(self, active: list[str]) -> None:
        client = self._online()
        if self._wake is None:
            raise DeviceOffline("Das Gerät ist nicht verbunden.")
        known = {w.id for w in self._wake.available_wake_words}
        if not active or len(set(active)) != len(active) or not set(active) <= known:
            raise EntityError("Bitte mindestens ein Wake-Word wählen, das das Gerät kennt.")
        if len(active) > self._wake.max_active_wake_words:
            raise EntityError(f"Höchstens {self._wake.max_active_wake_words} Wake-Words zugleich.")
        try:
            await client.set_voice_assistant_configuration(active)
            self._wake = await client.get_voice_assistant_configuration(CONFIG_TIMEOUT_S)
        except (APIConnectionError, TimeoutError) as exc:
            raise DeviceOffline("Das Gerät antwortet nicht.") from exc

    async def announce(self, text: str) -> bool:
        """Spricht einen Satz. True, wenn das Gerät ihn ganz abgespielt hat."""
        client = self._online()
        engine = self._state.voice
        if engine is None or not engine.ready:
            raise DeviceOffline("Die Sprachausgabe von Cat ist nicht bereit.")
        if not self._state.settings.audio_url:
            raise DeviceOffline("CAT_AUDIO_BASE_URL fehlt, das Gerät kann nichts abholen.")
        async with engine.lock:
            chunks = [chunk async for chunk in engine.tts.synthesize(text)]
        pcm = b"".join(chunks)
        stream = ReplyStream(engine.tts.sample_rate)
        stream.write(pcm)
        stream.close()
        timeout = duration_s(pcm, engine.tts.sample_rate) + 15
        try:
            done = await client.send_voice_assistant_announcement_await_response(
                self._url(stream), timeout, text
            )
        except (APIConnectionError, TimeoutError) as exc:
            raise DeviceOffline("Das Gerät hat die Ansage nicht bestätigt.") from exc
        return bool(done.success)
