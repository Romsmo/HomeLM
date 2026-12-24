"""Sprachbefehle für Musik: "Spiel ...", "Was läuft da?", Pause und Lautstärke der Anlage."""

import asyncio
import logging
from typing import TYPE_CHECKING

from cat.assistant.echo_words import EVERYWHERE, EchoCommand
from cat.assistant.speakers import same_room
from cat.assistant.turn import Done, Turn
from cat.assistant.words import german
from cat.music.client import MusicError
from cat.music.words import Wish, asks_now, parse_wish

if TYPE_CHECKING:
    from cat.music.service import MusicService

log = logging.getLogger("cat.music")

PATIENCE_S = 7.0
# "Lauter" ist an einer Anlage in kleineren Schritten sinnvoll als am kleinen Echo.
STEP_SHARE = 0.4
_ACTIONS = {
    "pause": ("pause", "Okay, Pause.", "media_pause"),
    "stop": ("pause", "Okay.", "media_stop"),  # Pause statt Ende: "weiter" geht danach noch
    "play": ("play", "Okay.", "media_play"),
    "next": ("next", "Okay.", "media_skip"),
    "previous": ("previous", "Okay.", "media_skip"),
}
_VOLUME = frozenset({"step", "scale", "level", "ask", "mute"})
# Damit ist ausdrücklich der Echo gemeint, auch wenn die Musik woanders läuft.
_ECHO = ("echo", "stimme", "dich", "sprich", "rede", "bist du", "alexa")


class MusicTalk:
    def __init__(self, music: "MusicService | None", probe: bool = False) -> None:
        self._music = music if music and music.enabled else None
        self._probe = probe  # nur prüfen, ob der Satz verstanden wird
        self._jobs: set[asyncio.Task[str]] = set()

    @property
    def enabled(self) -> bool:
        return self._music is not None

    def takes_radio(self, room: str | None) -> bool:
        """Soll ein Radiosender über die Anlage laufen statt über den Echo selbst?"""
        if self._music is None:
            return False
        try:
            return self._music.where(room).amp is not None
        except MusicError:
            return False

    async def radio(self, url: str, title: str, turn: Turn) -> Done:
        assert self._music is not None
        return await self._patient(self._music.play_url(url, title, turn.room), turn, "radio")

    async def handle(self, turn: Turn) -> Done | None:
        """ "Spiel ..." und "Was läuft gerade?" """
        music = self._music
        if music is None:
            return None
        if asks_now(turn.plain):
            if not (music.playing or music.paused):
                return None  # "Was ist das?" kann vieles meinen
            return Done(
                f"Das ist {music.now()}." if music.now() else "Das weiß ich nicht.", "music"
            )
        wish = parse_wish(turn.text, music.places())
        if wish is None:
            return None
        if self._probe:
            return Done("Okay.", "music")
        return await self.play(wish, turn)

    async def play(self, wish: Wish, turn: Turn) -> Done:
        assert self._music is not None
        return await self._patient(self._music.play(wish, turn.room), turn, "music")

    async def _patient(self, work, turn: Turn, action: str) -> Done:  # type: ignore[no-untyped-def]
        """Beim ersten Mal startet der Browser. Dann antwortet Cat schon, bevor Musik läuft."""
        music = self._music
        assert music is not None
        job: asyncio.Task[str] = asyncio.create_task(work)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        try:
            return Done(await asyncio.wait_for(asyncio.shield(job), PATIENCE_S), action)
        except MusicError as exc:
            return Done(str(exc), "speaker_failed")
        except TimeoutError:

            async def report() -> None:
                try:
                    await job
                except MusicError as exc:
                    log.info("Musik: %s", exc)
                    await music._state.announce(str(exc), turn.room)

            music._state.spawn(report())
            return Done("Einen Moment, ich starte Apple Music.", action)

    async def transport(self, turn: Turn, command: EchoCommand) -> Done | None:
        """Pause, Weiter, Lauter: gilt der Musik, wenn welche läuft. Sonst None (dann der Echo)."""
        music = self._music
        if music is None or self._probe or command.room == EVERYWHERE or not music.target:
            return None
        if any(word in turn.plain for word in _ECHO):
            return None
        if command.room and not self._here(command.room):
            return None
        try:
            if command.action in _ACTIONS:
                if not (music.playing or (command.action == "play" and music.paused)):
                    return None
                action, text, name = _ACTIONS[command.action]
                await music.control(action)
                return Done(text, name)
            if command.action in _VOLUME and music.playing and music.on_amp:
                return await self._volume(command)
        except MusicError as exc:
            return Done(str(exc), "speaker_failed")
        return None

    def _here(self, room: str) -> bool:
        assert self._music is not None and self._music.target is not None
        target = self._music.target
        place = target.amp.room if target.amp else target.echo.device.room if target.echo else ""
        return bool(place) and same_room(place, room)

    async def _volume(self, command: EchoCommand) -> Done:
        music = self._music
        assert music is not None and music.target is not None
        now, name = music.volume, music.target.name
        if command.action == "ask" or (now is None and command.action != "level"):
            if now is None:
                return Done("Die Anlage verrät mir ihre Lautstärke gerade nicht.", "volume")
            return Done(f"Die Lautstärke steht auf {german(now, 0)} Prozent.", "volume")
        if command.action == "mute":
            await music.control("pause")
            return Done("Okay, Pause.", "media_pause")
        if command.action == "level":
            wanted = command.value * 100
        else:
            assert now is not None
            step = command.value * 100 * STEP_SHARE
            wanted = now * command.value if command.action == "scale" else now + step
            if wanted < now:
                wanted = max(min(4.0, now), wanted)  # "leiser" macht nie ganz still
        level = await music.set_volume(wanted)
        text = f"Okay, {name} auf {german(level, 0)} Prozent."
        if wanted > level + 0.5:
            text = f"Mehr als {german(level, 0)} Prozent sind für {name} nicht erlaubt."
        return Done(text, "volume")

    async def sleep(self) -> None:
        """Der Sleeptimer ist abgelaufen."""
        if self._music and self._music.playing:
            try:
                await self._music.control("pause")
            except MusicError as exc:
                log.info("Sleeptimer: %s", exc)
