"""Verbindung zu einem ESPHome-Satelliten: aufbauen, halten, Gespräche annehmen."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aioesphomeapi import (
    APIClient,
    APIConnectionError,
    EntityInfo,
    EntityState,
    InvalidEncryptionKeyAPIError,
    MediaPlayerCommand,
    MediaPlayerEntityState,
    MediaPlayerInfo,
    NumberInfo,
    RequiresEncryptionAPIError,
    VoiceAssistantConfigurationResponse,
    VoiceAssistantEventType,
    VoiceAssistantFeature,
    VoiceAssistantTimerEventType,
)

from cat.dialog import handle_user_text
from cat.esphome.audio import AudioShelf, ReplyStream, paced_chunks
from cat.esphome.entities import KINDS, DeviceOffline, EntityError, command, describe, entity_key
from cat.esphome.store import EsphomeDevice
from cat.esphome.turn import Turn
from cat.music.ducking import LEVEL
from cat.state import AppState
from cat.voice.audio import duration_s
from cat.voice.pipeline import Reply, VoiceSession
from cat.ws.protocol import VoiceState

log = logging.getLogger("cat.esphome")

RETRY_MIN_S = 2.0
RETRY_MAX_S = 60.0
CONFIG_TIMEOUT_S = 10.0
# Nach dem Aktivierungswort zählt auch ein kurzes "Aus" oder "Stopp" als Sprache.
SHORT_SPEECH_S = 0.12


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
        self._channel = f"esphome:{device.id}"  # fest: eine kurze Trennung vergisst nichts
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
            self._state.assistant.clock.resend(self, self.device.room)
            self._state.music.echo_ducking.apply(self)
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
        # Während noch gesprochen wird, das Modell bereit machen: Nach einer Ruhe muss der Server es
        # sonst erst wieder in den Speicher holen, wenn die Frage schon da ist.
        if prepare := getattr(self._state.responder, "prepare", None):
            self._state.spawn(prepare(self.device.room))
        self._state.music.talking(True)  # Musik an der Anlage leiser, sonst versteht Cat nichts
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
            min_speech_s=SHORT_SPEECH_S,
            complete=lambda text: state.reflex.complete(text, self._channel, self.device.room),
            understands=lambda text: state.reflex.understands(
                text, self._channel, self.device.room
            ),
        )
        try:
            await turn.run(session)
        finally:
            if self._turn in (turn, None):  # sonst läuft schon das nächste Gespräch
                self._state.music.talking(False, turn.rest_s)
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
        key = entity_key(state)
        before = getattr(self._states.get(key), "state", None)
        self._states[key] = state
        info = self._entities.get(key)
        if info and info.object_id == "sounding" and before and not getattr(state, "state", None):
            self._spawn(self._state.assistant.clock.device_quiet(self.device.id))
        if info and info.object_id == LEVEL:
            self._state.music.echo_ducking.apply(self)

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

    # --- Alltagsfunktionen (cat/assistant) ---

    @property
    def connected(self) -> bool:
        return self._client is not None

    def _timer(
        self, event: str, timer_id: str, name: str, total: float, left: float, active: bool
    ) -> None:
        if self._client is None:
            return
        kind = VoiceAssistantTimerEventType[f"VOICE_ASSISTANT_TIMER_{event}"]
        try:
            self._client.send_voice_assistant_timer_event(
                kind, timer_id, name, round(total), round(left), active
            )
        except APIConnectionError:
            log.debug("Satellit %s: Timer-Ereignis nicht zugestellt", self.device.id)

    def show_timer(self, timer_id: str, name: str, total: float, left: float, active: bool) -> None:
        """Zeigt einen laufenden Timer am Lichtring (oder bringt ihn auf den neuen Stand)."""
        self._timer("STARTED", timer_id, name, total, left, active)

    def cancel_timer(self, timer_id: str) -> None:
        self._timer("CANCELLED", timer_id, "", 0, 0, False)

    def finish_timer(self, timer_id: str, name: str) -> None:
        """Das Gerät klingelt, bis dort jemand "Stopp" sagt oder die Taste drückt."""
        self._timer("FINISHED", timer_id, name, 0, 0, False)

    def press(self, object_id: str) -> bool:
        for info in self._entities.values():
            if info.object_id == object_id and self._client is not None:
                command(self._client, info, None)()
                return True
        return False

    def choose(self, object_id: str, value: str | bool | float) -> None:
        """Stellt etwas ein, z. B. das Hintergrundgeräusch (Auswahl), Bass (Zahl) oder Mikrofon."""
        command(self._online(), self._setting(object_id)[1], value)()

    def force_number(self, object_id: str, value: float) -> None:
        """Wie `choose`, aber auch außerhalb des Bereichs, den das Gerät für seine Regler nennt."""
        info = self._setting(object_id)[1]
        self._online().number_command(info.key, value, device_id=info.device_id)

    def _setting(self, object_id: str) -> tuple[str, EntityInfo]:
        for key, info in self._entities.items():
            if info.object_id == object_id:
                return key, info
        raise EntityError("Das kann dieses Gerät nicht.")

    def setting(self, object_id: str) -> Any:
        """Aktueller Wert einer Einstellung, None wenn das Gerät ihn noch nicht gemeldet hat."""
        state = self._states.get(self._setting(object_id)[0])
        return getattr(state, "state", None)

    def limits(self, object_id: str) -> tuple[float, float]:
        info = self._setting(object_id)[1]
        if not isinstance(info, NumberInfo):
            raise EntityError("Das kann dieses Gerät nicht.")
        return info.min_value, info.max_value

    def _player(self) -> tuple[APIClient, MediaPlayerInfo, MediaPlayerEntityState | None]:
        client = self._online()
        for key, info in self._entities.items():
            if isinstance(info, MediaPlayerInfo):
                state = self._states.get(key)
                return client, info, state if isinstance(state, MediaPlayerEntityState) else None
        raise DeviceOffline("Dieses Gerät hat keinen Lautsprecher, den ich steuern kann.")

    @property
    def volume(self) -> float | None:
        _, _, state = self._player()
        return state.volume if state else None

    @property
    def muted(self) -> bool:
        _, _, state = self._player()
        return bool(state and state.muted)

    def set_volume(self, volume: float) -> None:
        client, info, _ = self._player()
        level = min(1.0, max(0.0, volume))
        client.media_player_command(info.key, volume=level, device_id=info.device_id)

    def media(self, action: str) -> None:
        """play, pause, stop, mute oder unmute."""
        client, info, _ = self._player()
        client.media_player_command(
            info.key, command=MediaPlayerCommand[action.upper()], device_id=info.device_id
        )

    def play_url(self, url: str) -> None:
        client, info, _ = self._player()
        client.media_player_command(info.key, media_url=url, device_id=info.device_id)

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
