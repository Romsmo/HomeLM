"""Sprachbefehle für die Lautsprecher: Durchsagen, "Nicht stören", Radio, Geräusche."""

import logging
import re
import time
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from cat.assistant import timeparse as tp
from cat.assistant.clock import Clock
from cat.assistant.echo_talk import NOISE_LAYER, EchoTalk
from cat.assistant.echo_words import EchoCommand
from cat.assistant.radio import Radio, wanted_station
from cat.assistant.speakers import Speakers, same_room
from cat.assistant.store import JsonStore
from cat.assistant.turn import Done, Turn
from cat.assistant.words import flat, join, tidy
from cat.esphome.entities import DeviceOffline, EntityError
from cat.music.talk import MusicTalk

if TYPE_CHECKING:
    pass

log = logging.getLogger("cat.assistant")

EVERYWHERE = "*"

_ANNOUNCE = re.compile(
    r"^(?:(?:mache?|starte?|sende?|schicke?|sprich)\s+)?(?:(?:bitte|mal|eine)\s+)*"
    r"(?:durchsage|ansage)\b(?P<rest>.*)$"
)
_SAY_ALL = re.compile(
    r"^(?:sage?|rufe?|melde)\s+(?:(?:bitte|mal)\s+)*(?:allen|uberall|im ganzen haus|in allen (?:raumen|zimmern))"
    r"(?:\s+bescheid)?\s*[,:]?\s*(?P<text>.*)$"
)
_SAY_ROOM = re.compile(
    r"^(?:sage?|rufe?|melde)\s+(?:(?:bitte|mal)\s+)*(?P<rest>(?:in|im|an)\s+.+)$"
)
_IN_ROOM = re.compile(r"^(?:in\s+(?:der|dem|das|die|den)|in|im|ins|an\s+(?:die|den|das)|an)\s+")
_ANY_ROOM = re.compile(
    r"^(?:in\s+(?:der|dem)|im)\s+(?P<room>[\w-]+(?:\s+(?!bescheid)[\w-]+)?)(?:\s+bescheid)?\s*(?:,|:|\bdass\b)"
)
_AFTER_ROOM = re.compile(r"^(?:\s+bescheid)?\s*[,:]?\s*")

_DND = re.compile(
    r"^(?:(?:aktiviere?|deaktiviere?|schalte?|stelle?|mache?|beende)\s+)?(?:(?:bitte|den|modus)\s+)*"
    r"(?:nicht[\s-]storen)(?:[\s-]modus)?\b(?P<rest>.*)$|^store?\s+(?:mich|uns)\b(?P<rest2>.*)\bnicht(?:\s+mehr)?$"
)
_DND_OFF = re.compile(r"\b(?:aus|ausschalten|beenden|deaktivieren|ab)\b")

_WHAT = r"(?:die\s+|das\s+)?(?:musik|radio|wiedergabe|gerausche?|rauschen)"
_OFF = re.compile(
    rf"^(?:(?:mache?|schalte?|stelle?|stoppe?|beende|halte?)\s+)?{_WHAT}(?:\s+(?:aus|ab|stopp?|stoppen|"
    r"beenden|ausschalten|ausmachen))?$"
)
# "Musik", "Mach Musik": Das heißt nicht aus
_NO_ORDER = re.compile(r"^(?:(?:mache?|schalte?|stelle?) )?(?:das |die )?(?:radio|musik)$")
_PAUSE = re.compile(
    rf"^(?:pausiere?\s+{_WHAT}|{_WHAT}\s+(?:pausieren|pause|anhalten)|halte?\s+{_WHAT}\s+an)$"
)
_GO_ON = re.compile(
    rf"^(?:(?:setze?|spiele?)\s+{_WHAT}\s+(?:fort|weiter)|{_WHAT}\s+(?:weiter|fortsetzen)|spiele?\s+weiter|"
    r"weiterspielen)$"
)
_SLEEP = re.compile(
    r"\b(?:sleep\s?-?timer|schlaf\s?-?timer|einschlaf\s?-?timer)\b|"
    rf"^(?:(?:mache?|schalte?|stelle?|stoppe?|beende)\s+)?{_WHAT}\b.*\b(?:in|nach)\b.*\b(?:aus|ab|stopp?)?$|"
    rf"^spiele?\s+{_WHAT}?\s*noch\b"
)

# techo5 bringt diese Geräusche mit (Auswahl "White noise layer 1").
_NOISES = {
    "regen": "Rain", "meer": "Ocean", "wellen": "Ocean", "ozean": "Ocean", "bach": "Brook",
    "wind": "Wind", "feuer": "Fire", "kamin": "Fire", "grillen": "Crickets", "ventilator": "Fan",
    "weises": "White", "rosa": "Pink", "braunes": "Brown", "hutte": "Cabin",
}  # fmt: skip
_NOISE = re.compile(
    r"^(?:(?:spiele?|mache?|starte?)\s+)?(?:(?:mir|mal|bitte|ein|etwas|das)\s+)*"
    rf"(?P<kind>{'|'.join(_NOISES)})(?:es|s)?[\s-]*(?:gerausche?|rauschen|knistern|platschern|zirpen)"
    r"(?:\s+(?:an|ab))?$"
)

# Nur was nach einem Sender klingt, wird gesucht. "Spiel ein Quiz" geht an das Modell.
_STATION = re.compile(
    r"\b(?:radio\w*|sender|fm|ndr|wdr|swr|br|hr|mdr|rbb|sr|dlf|deutschlandfunk\w*|antenne\w*|ffn|"
    r"bayern|energy|bigfm|sunshine|klassik|bremen|rsh|jump|sputnik|njoy|n-joy|1live|1\s?live|eins\s?live|"
    r"fritz|cosmo|unser\s?ding|kiss|delta|hit|star|rock\s?antenne|dasding)\b"
)


def said(text: str) -> str:
    """ "dass das Essen fertig ist" -> "Ich soll sagen, dass das Essen fertig ist."."""
    text = tidy(text)
    if flat(text).startswith("dass "):
        return f"Ich soll sagen, {text}."
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else f"{text}."


class HouseTalk:
    def __init__(
        self,
        speakers: Speakers,
        clock: Clock,
        store: JsonStore,
        radio: Radio | None,
        is_device: Callable[[str], bool],
        spawn: Callable[[Coroutine[Any, Any, None]], None],
        music: MusicTalk | None = None,
    ) -> None:
        self.speakers = speakers
        self.clock = clock
        self.radio = radio
        self._store = store
        self.is_device = is_device
        self._spawn = spawn
        self.music = music or MusicTalk(None)
        self.echo = EchoTalk(speakers, is_device, self.music)
        # Raum -> bis wann (None = bis auf Weiteres)
        self.quiet: dict[str, float | None] = {}
        for room, until in (store.load().get("quiet") or {}).items():
            if until is None or isinstance(until, int | float):
                self.quiet[str(room)] = until

    async def handle(self, turn: Turn) -> Done | None:
        try:
            for part in (
                self._announce,
                self._dnd,
                self._timed_stop,
                self.echo.handle,
                self._media,
            ):
                if (done := await part(turn)) is not None:
                    return done
        except (DeviceOffline, EntityError) as exc:
            return Done(str(exc), "speaker_failed")
        return None

    # --- Durchsagen ---

    async def announce(
        self, text: str, room: str | None = None, *, skip: str | None = None
    ) -> list[str]:
        """Spricht im Hintergrund auf den Lautsprechern (Raum oder alle) und schreibt es in den
        Chat. Gibt die Räume zurück. Wartet nie: Während eines Gesprächs ist die Sprachausgabe
        belegt, ein Warten darauf aus dem Gespräch heraus würde nie enden."""
        targets = self.speakers.in_room(room) if room else self.speakers.all()
        targets = [s for s in targets if not self.is_quiet(s.room)]
        if skip and not room:
            targets = [s for s in targets if not same_room(s.room, skip)]

        async def run() -> None:
            await self.speakers.note(f"Durchsage: {text}")
            await self.speakers.say(text, targets)

        self._spawn(run())
        return list(dict.fromkeys(s.room for s in targets))

    def _known_room(self, rest: str) -> tuple[str, int] | None:
        """(Raum, Ende im Text), wenn der Text mit "in der Küche" beginnt."""
        plain = flat(rest)
        lead = _IN_ROOM.match(plain)
        if not lead:
            return None
        for room in sorted(self.speakers.rooms(), key=len, reverse=True):
            if re.match(rf"{re.escape(flat(room))}\b", plain[lead.end() :]):
                return room, lead.end() + len(room)
        return None

    async def _announce(self, turn: Turn) -> Done | None:
        plain = turn.plain
        room: str | None = None
        if found := _SAY_ALL.match(plain):
            text = turn.text[found.start("text") :]
        elif found := (_ANNOUNCE.match(plain) or _SAY_ROOM.match(plain)):
            rest = turn.text[found.start("rest") :].lstrip(" ,:")
            if known := self._known_room(rest):
                room = known[0]
                rest = rest[known[1] :]
                rest = rest[_AFTER_ROOM.match(flat(rest)).end() :]  # type: ignore[union-attr]
            elif other := _ANY_ROOM.match(flat(rest)):
                name = rest[other.start("room") : other.end("room")]
                rooms = self.speakers.rooms()
                reach = f"Ich erreiche: {join(rooms)}." if rooms else "Gerade ist keiner verbunden."
                return Done(f"In „{name}“ habe ich keinen Lautsprecher. {reach}", "announce")
            elif found.re is _SAY_ROOM:
                return None
            text = rest
        else:
            return None
        if not self.speakers.all():
            return Done("Gerade ist kein Lautsprecher verbunden.", "announce")
        if tidy(text):
            return await self._send(turn, text, room)

        async def with_text(answer: Turn) -> Done | None:
            return await self._send(turn, answer.text, room)

        return Done("Was soll ich durchsagen?", "ask", with_text)

    async def _send(self, turn: Turn, text: str, room: str | None) -> Done:
        rooms = await self.announce(said(text), room, skip=turn.room)
        if rooms:
            return Done(f"Okay, ich sage es durch: {join(rooms)}.", "announce")
        if room and self.is_quiet(room):
            return Done(
                f"In „{room}“ ist „Nicht stören“ an, deshalb sage ich dort nichts.", "announce"
            )
        return Done("Außer hier erreiche ich gerade keinen Lautsprecher.", "announce")

    # --- Nicht stören ---

    def is_quiet(self, room: str) -> bool:
        now = time.time()
        return any(
            (name == EVERYWHERE or same_room(name, room)) and (until is None or until > now)
            for name, until in self.quiet.items()
        )

    async def rename_room(self, old: str, new: str) -> None:
        if any(same_room(name, old) for name in self.quiet):
            self.quiet = {new if same_room(r, old) else r: u for r, u in self.quiet.items()}
            await self._store.save({"quiet": self.quiet})

    async def _dnd(self, turn: Turn) -> Done | None:
        found = _DND.match(turn.plain)
        if not found:
            return None
        rest = found["rest"] or found["rest2"] or ""
        where = turn.room or EVERYWHERE
        if _DND_OFF.search(rest) or turn.plain.startswith(("deaktivier", "beende")):
            self.quiet = {
                r: u
                for r, u in self.quiet.items()
                if turn.room and r != EVERYWHERE and not same_room(r, turn.room)
            }
            await self._store.save({"quiet": self.quiet})
            return Done("Okay, „Nicht stören“ ist aus.", "do_not_disturb")
        now = self.clock.now()
        until: float | None = None
        if length := tp.find_duration(rest):
            until = now.timestamp() + length[0]
        elif moment := tp.resolve(tp.parse_when(rest, now), now, guess_evening=True):
            until = moment.timestamp()
        self.quiet[where] = until
        await self._store.save({"quiet": self.quiet})
        end = ""
        if until is not None:
            end = f" bis {tp.say_moment(datetime.fromtimestamp(until, now.tzinfo), now)}"
        place = "hier" if turn.room else "überall"
        return Done(
            f"Okay, {place} gibt es{end} keine Durchsagen. Wecker, Timer und Erinnerungen klingeln weiter.",
            "do_not_disturb",
        )

    # --- Radio und Geräusche ---

    async def _timed_stop(self, turn: Turn) -> Done | None:
        plain = turn.plain
        if not _SLEEP.search(plain) or not (length := tp.find_duration(plain)):
            return None
        room = self.echo.device(turn).device.room
        await self.clock.remove([e for e in self.clock.of("sleep") if e.room == room])
        await self.clock.add("sleep", "", room, time.time() + length[0])
        return Done(
            f"Okay, in {tp.say_duration(length[0], dative=True)} ist es still.", "sleep_timer"
        )

    async def _media(self, turn: Turn) -> Done | None:
        plain = turn.plain
        if self.is_device(turn.text):
            return None  # Es gibt ein Gerät dieses Namens: Smart Home geht vor
        if _GO_ON.match(plain):
            return await self.echo.handle(Turn("weiter", turn.channel, turn.room), sure=True)
        if _PAUSE.match(plain):
            return await self.echo.handle(Turn("pause", turn.channel, turn.room), sure=True)
        if found := _NOISE.match(plain):
            device = self.echo.device(turn)
            device.choose(NOISE_LAYER, _NOISES[found["kind"]])
            self.echo.playing.add(device.device.id)
            return Done("Okay.", "media_noise")
        if _OFF.match(plain) and not _NO_ORDER.match(plain):
            if done := await self.music.transport(turn, EchoCommand("stop")):
                return done
            self.echo.stop(self.echo.device(turn))
            return Done("Okay.", "media_stop")
        return await self._play(turn) or await self.music.handle(turn)

    async def sleep(self, room: str | None) -> None:
        """Der Sleeptimer ist abgelaufen."""
        await self.music.sleep()
        for speaker in self.speakers.in_room(room):
            if speaker.device:
                try:
                    self.echo.stop(speaker.device)
                except (DeviceOffline, EntityError) as exc:
                    log.info("Sleeptimer: %s", exc)

    def _means_music(self, turn: Turn, name: str) -> bool:
        """Mit Apple Music ist "Spiel Musik" oder "Spiel Star von X" kein Radiosender mehr."""
        if re.search(r"\b(?:radio\w*|sender)\b", turn.plain):
            return False
        known = self.radio is not None and bool(name) and self.radio.is_own(name)
        return not known and (not name or self.radio is None or " von " in flat(name))

    async def _play(self, turn: Turn) -> Done | None:
        name = wanted_station(turn.text)
        if name is None or (self.music.enabled and self._means_music(turn, name)):
            return None
        if self.radio is None:
            if name and not _STATION.search(flat(name)):
                return None
            return Done(
                "Radio ist ausgeschaltet. Einschalten geht mit CAT_RADIO=true in der .env.", "radio"
            )
        if name and not (_STATION.search(flat(name)) or self.radio.is_own(name)):
            return None
        outside = self.music.takes_radio(turn.room)
        device = None if outside else self.echo.device(turn)
        try:
            station = await self.radio.find(name)
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Sendersuche fehlgeschlagen: %s", exc)
            return Done("Die Sendersuche ist gerade nicht erreichbar.", "radio")
        if station is None:
            if not name:

                async def which(answer: Turn) -> Done | None:
                    return await self._play(
                        Turn(
                            f"spiele Radio {answer.text}", answer.channel, answer.room or turn.room
                        )
                    )

                return Done("Welchen Sender?", "ask", which)
            return Done(f"Den Sender „{name}“ finde ich nicht.", "radio")
        title, url = station
        self.radio.last = station
        if device is None:
            return await self.music.radio(url, title, turn)
        device.play_url(url)
        self.echo.playing.add(device.device.id)
        return Done(f"Okay, {title}.", "radio")
