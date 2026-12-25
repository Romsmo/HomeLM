"""Sprachbefehle für Musik: "Spiel ...", "Was läuft da?", Pause und Lautstärke der Anlage."""

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from cat.assistant.echo_words import EVERYWHERE, EchoCommand
from cat.assistant.speakers import same_room
from cat.assistant.turn import Done, Turn
from cat.assistant.words import flat, german, join
from cat.music.client import MusicError, Row
from cat.music.words import (
    AMP_NAMES,
    Wish,
    asks_now,
    asks_playlists,
    parse_ducking,
    parse_search,
    parse_wish,
    picked,
)

if TYPE_CHECKING:
    from cat.music.service import MusicService

log = logging.getLogger("cat.music")

PATIENCE_S = 7.0
READ_OUT = 4  # so viele Treffer nennt Cat
OFFER_S = 180.0  # so lange gilt "Nummer zwei"
_NUMBERS = ("Eins", "Zwei", "Drei", "Vier")
# "Lauter" ist an einer Anlage in kleineren Schritten sinnvoll als am kleinen Echo.
STEP_SHARE = 0.4
_ACTIONS = {
    "pause": ("pause", "Okay, Pause.", "media_pause"),
    "stop": ("pause", "Okay.", "media_stop"),  # Pause statt Ende: "weiter" geht danach noch
    "play": ("play", "Okay.", "media_play"),
    "next": ("next", "Okay.", "media_skip"),
    "previous": ("previous", "Okay.", "media_skip"),
    "restart": ("restart", "Okay, von vorn.", "media_skip"),
    "shuffle_on": ("shuffle_on", "Okay, gemischt.", "media_skip"),
    "shuffle_off": ("shuffle_off", "Okay, der Reihe nach.", "media_skip"),
    "repeat_one": ("repeat_one", "Okay, das Lied läuft in Dauerschleife.", "media_skip"),
    "repeat_off": ("repeat_off", "Okay, ohne Wiederholung.", "media_skip"),
}
_VOLUME = frozenset({"step", "scale", "level", "ask", "mute"})
# Damit ist ausdrücklich der Echo gemeint, auch wenn die Musik woanders läuft.
_ECHO = ("echo", "stimme", "dich", "sprich", "rede", "bist du", "alexa")


class MusicTalk:
    def __init__(self, music: "MusicService | None", probe: bool = False) -> None:
        self._music = music if music and music.enabled else None
        self._probe = probe  # nur prüfen, ob der Satz verstanden wird
        self._jobs: set[asyncio.Task[str]] = set()
        self._offered: dict[str, tuple[float, list[Row]]] = {}  # Raum -> vorgelesene Treffer

    @property
    def enabled(self) -> bool:
        return self._music is not None

    def amp_names(self) -> list[str]:
        """So kann die Anlage in "Mach die Yamaha lauter" heißen, geglättet."""
        if self._music is None or not (self._music.playing and self._music.on_amp):
            return []
        return [*AMP_NAMES, flat(self._music.place).strip()]

    def takes_radio(self, room: str | None) -> bool:
        """Soll ein Radiosender über die Anlage laufen statt über den Echo selbst?"""
        if self._music is None:
            return False
        try:
            return self._music.where(room).echo is None
        except MusicError:
            return False

    async def radio(self, url: str, title: str, turn: Turn) -> Done:
        assert self._music is not None
        return await self._patient(self._music.play_url(url, title, turn.room), turn, "radio")

    async def handle(self, turn: Turn) -> Done | None:
        """ "Spiel ...", "Such ..." und "Was läuft gerade?" """
        music = self._music
        if music is None:
            return None
        if asks_now(turn.plain):
            if not (music.playing or music.paused):
                return None  # "Was ist das?" kann vieles meinen
            return Done(
                f"Das ist {music.now()}." if music.now() else "Das weiß ich nicht.", "music"
            )
        if row := self._chosen(turn):
            work = music.play_item(row["kind"], row["id"], _spoken(row), turn.room)
            return await self._patient(work, turn, "music")
        search = parse_search(turn.text)
        if search or asks_playlists(turn.plain):
            if self._probe:
                return Done("Okay.", "music_search")
            work = self._find(*search, turn) if search else self._own_playlists(turn)
            return await self._patient(work, turn, "music_search", tell=True)
        wish = parse_wish(turn.text, music.places())
        if wish is None:
            return None
        if self._probe:
            return Done("Okay.", "music")
        return await self.play(wish, turn)

    async def play(self, wish: Wish, turn: Turn) -> Done:
        assert self._music is not None
        return await self._patient(self._music.play(wish, turn.room), turn, "music")

    # --- Suchen und auswählen ---

    def _chosen(self, turn: Turn) -> Row | None:
        number = picked(turn.plain)
        at, rows = self._offered.get(turn.room or "", (0.0, []))
        if number is None or number > len(rows) or time.monotonic() - at > OFFER_S:
            return None
        return rows[number - 1]

    def _offer(self, rows: list[Row], turn: Turn) -> str:
        """Liest die ersten Treffer vor und merkt sie sich für "Nummer zwei"."""
        rows = rows[:READ_OUT]
        self._offered[turn.room or ""] = (time.monotonic(), rows)
        return " ".join(f"{n}: {_spoken(r)}." for n, r in zip(_NUMBERS, rows, strict=False))

    async def _find(self, term: str, kind: str | None, turn: Turn) -> str:
        assert self._music is not None
        rows = await self._music.client.search(term)
        rows = [r for r in rows if kind in (None, r["kind"])]
        if not rows:
            return f"Zu {term} finde ich bei Apple Music nichts."
        return f"{self._offer(rows, turn)} Sag zum Beispiel: Spiel Nummer eins."

    async def _own_playlists(self, turn: Turn) -> str:
        assert self._music is not None
        rows = await self._music.client.playlists()
        if not rows:
            return "In deiner Mediathek sind keine Playlists."
        if len(rows) == 1:
            return f"Du hast eine Playlist: {rows[0]['title']}."
        names = join([r["title"] for r in rows[:8]])
        if len(rows) > 8:
            return f"Du hast {len(rows)} Playlists, zum Beispiel {names}."
        return f"Du hast {len(rows)} Playlists: {names}."

    async def _patient(self, work, turn: Turn, action: str, tell: bool = False) -> Done:  # type: ignore[no-untyped-def]
        """Beim ersten Mal startet der Browser. Dann antwortet Cat schon, bevor Musik läuft.
        `tell`: Das Ergebnis selbst ist die Antwort und wird nachgereicht."""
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
                    text = await job
                    if tell:
                        await music._state.announce(text, turn.room)
                except MusicError as exc:
                    log.info("Musik: %s", exc)
                    await music._state.announce(str(exc), turn.room)

            music._state.spawn(report())
            return Done("Einen Moment, ich starte Apple Music.", action)

    def ducking(self, turn: Turn) -> Done | None:
        """ "Mach die Musik beim Sprechen nicht mehr leiser": ändert die Einstellung."""
        music = self._music
        on = parse_ducking(turn.plain)
        if music is None or on is None:
            return None
        if not self._probe:
            try:
                music.set_ducking(on)
            except (OSError, ValueError) as exc:
                log.warning("Einstellung nicht gespeichert: %s", exc)
                return Done("Das konnte ich nicht speichern.", "speaker_failed")
        how = "wird die Musik leiser" if on else "bleibt die Musik gleich laut"
        return Done(f"Okay, beim Sprechen {how}.", "sound")

    async def transport(self, turn: Turn, command: EchoCommand) -> Done | None:
        """Pause, Weiter, Lauter: gilt der Musik, wenn welche läuft. Sonst None (dann der Echo)."""
        music = self._music
        if music is None or self._probe or command.room == EVERYWHERE:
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
        assert self._music is not None
        return bool(self._music.room) and same_room(self._music.room, room)

    async def _volume(self, command: EchoCommand) -> Done:
        music = self._music
        assert music is not None
        now, name = music.volume, music.place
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


def _spoken(row: Row) -> str:
    """ "Innuendo von Queen", "das Album Innuendo von Queen" """
    what = {"albums": "das Album ", "playlists": "die Playlist "}.get(row["kind"], "")
    by = f" von {row['artist']}" if row.get("artist") and row["kind"] in ("songs", "albums") else ""
    return f"{what}{row['title']}{by}"
