"""Ein Gesprächszug eines ESPHome-Satelliten: vom Wake-Word bis zur gesprochenen Antwort.

Cat übernimmt hier die Rolle, die sonst Home Assistant hat. Die Reihenfolge der Ereignisse
(RUN_START, STT_START, ..., RUN_END) erwartet das Gerät genau so; daraus macht es Töne und Licht.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from aioesphomeapi import VoiceAssistantEventType as Event

from cat.esphome.audio import START_S, ReplyStream
from cat.voice.audio import duration_s
from cat.voice.pipeline import VoiceSession

log = logging.getLogger("cat.esphome")

SendEvent = Callable[[Event, dict[str, str]], None]
OpenAudio = Callable[[ReplyStream], None]

# Diesen Code behandelt das Gerät als "niemand hat etwas gesagt": kein Fehlerton, kein rotes Licht.
NO_TEXT = "stt-no-text-recognized"


class Turn:
    def __init__(self, send_event: SendEvent, open_audio: OpenAudio) -> None:
        self._send_event = send_event
        self._open_audio = open_audio
        self._audio: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._stream: ReplyStream | None = None
        self._silent = False
        self._understood = False
        self._expects_reply = False
        self._error: str | None = None
        self._ended = False
        self._speaks_until = 0.0

    @property
    def rest_s(self) -> float:
        """So lange dauert es ungefähr noch, bis die Antwort zu Ende gesprochen ist."""
        return max(0.0, self._speaks_until - time.monotonic())

    # --- vom Gerät ---

    def feed(self, pcm: bytes) -> None:
        self._audio.put_nowait(pcm)

    def end_of_audio(self) -> None:
        self._audio.put_nowait(None)

    def abandon(self) -> None:
        """Abgebrochen (Taste, neues Wake-Word): nichts mehr senden, den Lauf aber schließen, denn
        darauf wartet das Gerät, bevor es den nächsten beginnt."""
        self._event(Event.VOICE_ASSISTANT_RUN_END)
        self._ended = True

    # --- von der Sprachpipeline (dieselben Nachrichten wie auf /ws/voice) ---

    async def on_json(self, payload: dict[str, Any]) -> None:
        match payload["type"]:
            case "voice.state" if payload["state"] == "listening":
                self._event(Event.VOICE_ASSISTANT_STT_VAD_START)
            case "voice.state" if payload["state"] == "thinking":
                self._event(Event.VOICE_ASSISTANT_STT_VAD_END)
            case "voice.timeout":
                self._silent = True
            case "voice.transcript":
                self._understood = True
                self._event(Event.VOICE_ASSISTANT_STT_END, text=payload["text"])
                self._event(Event.VOICE_ASSISTANT_INTENT_START)
            case "tts.start":
                self._stream = ReplyStream(payload["rate"])
                self._event(Event.VOICE_ASSISTANT_TTS_START, text="")
                self._open_audio(self._stream)
            case "tts.end":
                self._expects_reply = bool(payload["expects_reply"])
            case "error":
                self._error = payload["message"]

    async def on_audio(self, pcm: bytes) -> None:
        if self._stream is not None:
            self._stream.write(pcm)
            length = duration_s(pcm, self._stream.rate)
            self._speaks_until = max(self._speaks_until, time.monotonic() + START_S) + length

    # --- Ablauf ---

    async def run(self, session: VoiceSession) -> None:
        try:
            self._event(Event.VOICE_ASSISTANT_RUN_START)
            self._event(Event.VOICE_ASSISTANT_STT_START)
            while not session.busy and not self._silent:
                pcm = await self._audio.get()
                if pcm is None:
                    await session.finish()
                    break
                await session.feed(pcm)
            await session.wait()
            self._conclude()
        except Exception:
            log.exception("Gesprächszug fehlgeschlagen")
            self.fail("cat-failed", "Die Sprachverarbeitung ist fehlgeschlagen.")
        finally:
            if self._stream is not None:
                self._stream.close()
            await session.close()

    def fail(self, code: str, message: str) -> None:
        self._event(Event.VOICE_ASSISTANT_ERROR, code=code, message=message)
        self._event(Event.VOICE_ASSISTANT_RUN_END)

    def _conclude(self) -> None:
        if self._error is not None:
            self.fail("cat-failed", self._error)
        elif self._stream is not None:
            # Vor dem Ende des Tons: Das Gerät öffnet das Mikrofon, sobald er abgespielt ist.
            follow_up = "1" if self._expects_reply else "0"
            self._event(Event.VOICE_ASSISTANT_INTENT_END, continue_conversation=follow_up)
            self._event(Event.VOICE_ASSISTANT_RUN_END)
        elif self._understood:
            self.fail("cat-no-reply", "Cat hat keine Antwort.")
        else:
            self.fail(NO_TEXT, "Es wurde nichts verstanden.")

    def _event(self, event: Event, **data: str) -> None:
        if not self._ended:
            self._send_event(event, data)
