"""Führt Befehle an den Echo selbst aus: Lautstärke, Stopp, Pause, Klang, Mikrofon.

Es sind dieselben Einstellungen, die die Verwaltung unter "Satelliten" zeigt.
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from cat.assistant.echo_words import (
    EVERYWHERE,
    MUSIC_ONLY,
    STEP,
    EchoCommand,
    about_music,
    parse_echo,
)
from cat.assistant.speakers import Speakers, same_room
from cat.assistant.turn import Done, Turn
from cat.assistant.words import german
from cat.esphome.entities import DeviceOffline, EntityError
from cat.music.talk import MusicTalk

if TYPE_CHECKING:
    from cat.esphome.link import DeviceLink

log = logging.getLogger("cat.assistant")

NOISE_LAYER, NOISE_OFF = "noise_layer_1", "None"
_VOLUME = frozenset({"step", "scale", "level", "ask", "mute", "unmute"})
_TONES = {"bass": "Bass", "treble": "Höhen"}
MIC_OFF = "Okay, mein Mikrofon ist aus. Einschalten geht nur mit der Taste am Echo oder in der Verwaltung."


class EchoTalk:
    def __init__(
        self,
        speakers: Speakers,
        skip: Callable[[str], bool] = lambda _: False,
        music: MusicTalk | None = None,
    ) -> None:
        self.speakers = speakers
        self._music = music or MusicTalk(None)
        self._skip = skip  # Heißt ein Gerät im Haus so? Dann ist nicht der Echo gemeint.
        self.playing: set[str] = set()  # Geräte, auf denen Cat etwas gestartet hat
        self.paused: set[str] = set()  # Geräte, die Cat angehalten hat

    def device(self, turn: Turn, room: str | None = None) -> "DeviceLink":
        """Der Echo im genannten Raum, sonst dort, wo der Nutzer spricht."""
        if device := self._find(room or turn.room, named=bool(room)):
            return device
        if len([s for s in self.speakers.all() if s.device]) > 1 and not (room or turn.room):
            raise DeviceOffline("Sag bitte den Raum dazu, es sind mehrere Echos verbunden.")
        raise DeviceOffline("Dafür brauche ich einen verbundenen Echo.")

    def _find(self, room: str | None, named: bool) -> "DeviceLink | None":
        if named:
            room = next((r for r in self.speakers.rooms() if same_room(r, room or "")), None)
            if room is None:
                return None
        return self.speakers.device(room)

    def parse(self, plain: str) -> tuple[EchoCommand | None, bool]:
        """Der Befehl, und ob er ausdrücklich der Anlage gilt ("Mach die Yamaha lauter")."""
        text, named = about_music(plain, self._music.amp_names())
        return parse_echo(text), named

    async def volume(self, turn: Turn) -> Done | None:
        """Nur Lautstärke und Stummschalten: eindeutig, egal worüber gerade gesprochen wird."""
        if done := self._music.ducking(turn):
            return done
        command, amp = self.parse(turn.plain)
        if command is None or command.action not in _VOLUME:
            return None
        if done := await self._music.transport(turn, command):
            return done
        return None if amp else self._run(turn, command)  # nie den Echo statt der Anlage

    async def handle(self, turn: Turn, sure: bool = False) -> Done | None:
        """`sure`: Das Modell hat entschieden, dass der Echo gemeint ist."""
        if done := self._music.ducking(turn):
            return done
        command, amp = self.parse(turn.plain)
        if command is None or (not sure and self._skip(turn.text)):
            return None
        if done := await self._music.transport(turn, command):
            return done
        if amp:
            return None
        if command.action in MUSIC_ONLY:
            return Done("Gerade läuft keine Musik.", "media_skip") if self._music.enabled else None
        if command.vague and not sure:
            device = self._find(command.room or turn.room, named=bool(command.room))
            if command.room != EVERYWHERE and device is None:
                return None
            if command.action == "play" and device and device.device.id not in self.paused:
                return None  # "Weiter" kann auch das Gespräch meinen
        return self._run(turn, command)

    def _run(self, turn: Turn, command: EchoCommand) -> Done:
        try:
            if command.room != EVERYWHERE:
                return self._do(self.device(turn, command.room), command)
            devices = [s.device for s in self.speakers.all() if s.device]
            if not devices:
                raise DeviceOffline("Dafür brauche ich einen verbundenen Echo.")
            return [self._do(device, command) for device in devices][-1]
        except (DeviceOffline, EntityError) as exc:
            return Done(str(exc), "speaker_failed")

    def _do(self, device: "DeviceLink", command: EchoCommand) -> Done:
        value = command.value
        match command.action:
            case "step" | "scale" | "level" | "ask":
                return self._volume(device, command)
            case "mute":
                device.media("mute")
                return Done("Okay, stumm.", "volume")
            case "unmute":
                device.media("unmute")
                return Done("Okay, der Ton ist wieder an.", "volume")
            case "stop":
                self.stop(device)
                return Done("Okay.", "media_stop")
            case "pause":
                device.media("pause")
                self.paused.add(device.device.id)
                return Done("Okay, Pause.", "media_pause")
            case "play":
                device.media("play")
                self.paused.discard(device.device.id)
                return Done("Okay.", "media_play")
            case "next" | "previous":
                if not device.press(f"{command.action}_track"):
                    raise EntityError("Titel wechseln kann dieser Echo nicht.")
                return Done("Okay.", "media_skip")
            case "mic_off":
                device.choose("mic_mute", True)
                return Done(MIC_OFF, "microphone")
            case "clearer":
                device.choose("clearer_speech", True)
                return Done("Okay, ich spreche jetzt deutlicher.", "sound")
            case "bass" | "treble":
                return self._tone(device, command.action, value)
            case "bass_step" | "treble_step":
                name = command.action.removesuffix("_step")
                now = device.setting(name)
                if not isinstance(now, int | float):
                    raise EntityError("Der Echo verrät mir diese Einstellung gerade nicht.")
                return self._tone(device, name, now + value)

    @staticmethod
    def _tone(device: "DeviceLink", name: str, value: float) -> Done:
        low, high = device.limits(name)
        value = min(high, max(low, value))
        device.choose(name, value)
        return Done(f"Okay, {_TONES[name]} {german(value, 0)}.", "sound")

    @staticmethod
    def _volume(device: "DeviceLink", command: EchoCommand) -> Done:
        share = command.value
        if command.action != "level":
            now = device.volume
            if now is None:
                raise DeviceOffline("Der Echo verrät mir seine Lautstärke gerade nicht.")
            if command.action == "ask":
                level = german(round(now * 10, 1), 1)
                return Done(f"Die Lautstärke steht auf {level} von 10.", "volume")
            share = now * share if command.action == "scale" else now + share
            if share < now:
                share = max(min(STEP, now), share)  # "leiser" macht nie ganz still
        share = min(1.0, max(0.0, share))
        if device.muted:
            device.media("unmute")
        device.set_volume(share)
        return Done(f"Okay, Lautstärke {german(round(share * 10, 1), 1)}.", "volume")

    def stop(self, device: "DeviceLink") -> None:
        device.media("stop")
        try:
            device.choose(NOISE_LAYER, NOISE_OFF)
        except EntityError:
            pass  # ältere Firmware ohne Geräusche
        self.playing.discard(device.device.id)
        self.paused.discard(device.device.id)
