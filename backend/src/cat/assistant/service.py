"""Verteilt einen Satz an Timer, Listen, Durchsagen und die übrigen Alltagsfunktionen.

Alles hier läuft ohne Sprachmodell: Uhrzeiten und Mengen müssen exakt stimmen, und auf dem Server
braucht das Modell viele Sekunden. Im Zweifel gibt `intercept` None zurück, dann ist das Modell
dran. Es kann umständliche Sätze über das Werkzeug `assistant` in einen klaren Befehl umschreiben.
"""

import copy
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import httpx

from cat.agent.tools import Tool, ToolContext, ToolError
from cat.assistant import (
    caldav,
    calendar_edit,
    calendar_openhab,
    calendar_talk,
    quick,
    weather_talk,
)
from cat.assistant import timeparse as tp
from cat.assistant.clock import SNOOZE_S, Clock, Entry
from cat.assistant.house_talk import HouseTalk
from cat.assistant.later_talk import LaterTalk
from cat.assistant.lists import SHOPPING, TASKS, Lists
from cat.assistant.news import News, asks_news
from cat.assistant.radio import Radio
from cat.assistant.speakers import NoSpeakers, Speakers
from cat.assistant.store import JsonStore, NullStore
from cat.assistant.time_talk import TimeTalk
from cat.assistant.turn import Done, Turn
from cat.assistant.words import count, flat, join, strip_lead
from cat.devices.commands import DeviceError
from cat.devices.models import DeviceSpec
from cat.intents.replies import confirm_many
from cat.intents.text import is_abort
from cat.music.talk import MusicTalk
from cat.people.parse import parse_yes_no
from cat.plugins.weather import WeatherPlugin
from cat.ws.protocol import WidgetUpdate

if TYPE_CHECKING:
    from cat.state import AppState

log = logging.getLogger("cat.assistant")

ASK_TTL_S = 60.0
SHUTTER_RUN_S = 75.0  # so lange kann ein Rollladen nach dem Befehl noch fahren
HTTP_TIMEOUT_S = 10.0
MAX_CHARS = 400

_STOP = re.compile(
    r"^(?:stopp?|halt|aus|ruhe|aufhoren|hor auf|sei (?:still|ruhig|leise)|schluss|danke|genug|"
    r"ich bin (?:schon )?wach|(?:den |der )?(?:wecker|timer|alarm) (?:aus|stopp?|stoppen|ausmachen|"
    r"ausschalten)|(?:stoppe?|mache?|schalte?) (?:den |das )?(?:wecker|timer|alarm|klingeln)(?: aus| ab)?)$"
)
_HOLD = re.compile(r"^(?:stopp?|halt|anhalten|stoppen|halt an|das reicht|reicht)$")
_SNOOZE = re.compile(
    r"^(?:schlummern?|schlummermodus|snooze|noch (?:\w+ )?(?:minuten|minute)(?: schlafen)?|"
    r"weck(?:e)? mich (?:gleich |spater )?(?:noch ?mal|noch einmal|wieder)\b.*|(?:gleich|spater) noch ?mal)$"
)
_REPEAT = re.compile(
    r"^(?:wiederhole?(?: (?:das|es))?(?: (?:bitte|noch ?mal|noch einmal))*|"
    r"sage? (?:das|es) (?:bitte )?(?:noch ?mal|noch einmal)|was hast du (?:gerade |eben )?gesagt|"
    r"wie bitte|kannst du das wiederholen|(?:das )?(?:noch ?mal|noch einmal) wiederholen)$"
)
_BRIEFING = re.compile(
    r"^(?:(?:gib|gibt|sage?|zeige?|lies)? ?(?:(?:mir|uns|bitte|einen|den|meinen|mein|das) )*"
    r"(?:tagesuberblick|tagesbriefing|tagesbericht|uberblick (?:uber|fur) (?:den|meinen) tag|morgenbericht)|"
    r"was (?:steht|liegt) (?:heute|fur heute|noch heute)(?: (?:noch|so|alles))* an|wie (?:sieht|wird) mein tag(?: heute)?(?: aus)?)$"
)

_WASTE = re.compile(
    r"^(?:welche|was fur eine) (?:mull)?tonne (?:ist|kommt|wird|muss)\b.*|^(?:wann )?(?:kommt|ist|wird) (?:heute |morgen |ubermorgen |wieder |denn )*(?:die |der |das )?"
    r"(?:nachste )?(?:mullabfuhr|mull|restmull|biotonne|biomull|papiertonne|altpapier|gelbe (?:tonne|sack)|gelber sack|(?:gelbe |schwarze |blaue |braune )?tonne)\b.*|"
    r"^wann (?:muss|mussen) (?:die |der )?.*\b(?:tonne|mull|sack)\b.*\b(?:raus|rausgestellt|abgeholt)\b.*$"
)
_WASTE_WORD = re.compile(r"mull|tonne|abfuhr|gelber sack|gelbe sack|altpapier|wertstoff|biogut")

EXAMPLES = (
    "Stell einen Timer auf 10 Minuten; Weck mich morgen um 7; Erinnere mich um 18 Uhr an den Müll; "
    "Setz Milch auf die Einkaufsliste; Was steht auf der Einkaufsliste; Sag in der Küche, dass das "
    "Essen fertig ist; Lautstärke 5; Wie wird das Wetter morgen; Welche Termine habe ich am Freitag; "
    "Trag morgen um 15 Uhr Friseur in den Kalender ein; Verschieb den Termin Friseur auf Montag"
)
TOOL_NAME = "assistant"
ELLIPSIS_S = 180.0
_AND_THEN = re.compile(r"^und\s+(?:wie (?:wird|ist) es\s+)?(?P<when>[^?.!]{2,40}?)\s*[?.!]*$", re.I)
# Ändert etwas, lässt sich aber nicht (oder nicht so) zurücknehmen.
_FINAL = frozenset(
    "announce volume calendar_add timer_shift timer_pause timer_resume alarm_move sleep_timer "
    "do_not_disturb radio music media_stop media_play media_pause media_noise "
    "media_skip microphone sound".split()
)
ECHO_COMMANDS = (
    "lauter, leiser, viel leiser, Lautstärke 5, stumm, Ton an, pause, weiter, stopp, nächstes Lied, "
    "voriges Lied, mehr Bass, weniger Bass, mehr Höhen, weniger Höhen, Bass normal, sprich deutlicher"
)


# Diese Wörter können auch in einem Gerätenamen stehen.
_SHARED_WORDS = frozenset(
    "timer countdown wecker erinnerung radio musik wiedergabe gerausche rauschen".split()
)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", flat(text)))


class AssistantService:
    def __init__(self, state: "AppState") -> None:
        settings = state.settings
        self._state = state
        self.enabled = settings.assistant
        self.http = httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_S, headers={"User-Agent": "cat-assistant"}
        )
        self.speakers = Speakers(state)
        self.clock = Clock(
            JsonStore(settings.clock_file),
            self.speakers,
            settings.timezone,
            self.publish,
            self._sleep,
            self._switch,
        )
        self.later = LaterTalk(self.clock, state.devices)
        self.lists = Lists(JsonStore(settings.lists_file))
        self.news = News(settings.news_url, self.http) if settings.news else None
        radio = (
            Radio(settings.radio_file, settings.radio_search_url, self.http)
            if settings.radio
            else None
        )
        self.house = HouseTalk(
            self.speakers,
            self.clock,
            JsonStore(settings.quiet_file),
            radio,
            lambda text: self._names_device(text, whole=False),
            state.spawn,
            MusicTalk(state.music),
        )
        self.time = TimeTalk(self.clock)
        self._calendar_http: httpx.AsyncClient | None = None
        self.calendar = self._open_calendar()
        self._asked: dict[str, tuple[float, Callable[[Turn], Awaitable[Done | None]]]] = {}
        self._weather_at: dict[str, float] = {}
        self._current: tuple[str, str | None] = ("chat", None)

    def _open_calendar(self) -> caldav.Calendar | None:
        settings = self._state.settings
        zone = self.clock.now().tzinfo
        assert zone is not None
        if settings.calendar_openhab:  # geht vor: openHAB hat den Zugang, Cat braucht keinen
            token = settings.openhab_token
            transport = calendar_openhab.OpenHabTransport(
                self.http, settings.openhab_url, token.get_secret_value() if token else ""
            )
            self._calendar_http = httpx.AsyncClient(transport=transport)
            url = calendar_openhab.URL
            return caldav.Calendar(url, "", "", zone, self._calendar_http, write=True, found=[url])
        password = settings.caldav_password
        if not (settings.caldav_url and settings.caldav_user and password):
            return None
        return caldav.Calendar(
            settings.caldav_url,
            settings.caldav_user,
            password.get_secret_value(),
            zone,
            self.http,
            settings.caldav_write,
            settings.caldav_calendar,
        )

    def _names_device(self, text: str, whole: bool = True) -> bool:
        """Heißt ein Gerät im Haus so ("Timer Bewässerung", "Radio Küche")? Smart Home geht vor.
        `whole`: Der ganze Gerätename muss im Satz stehen, sonst reicht das gemeinsame Wort."""
        spoken = _words(text)
        if not spoken & _SHARED_WORDS:
            return False
        for spec in self._state.devices.specs:
            for name in (spec.name, *spec.synonyms):
                words = _words(name)
                if words & spoken & _SHARED_WORDS and (not whole or words <= spoken):
                    return True
        return False

    # --- Lebenszyklus ---

    async def start(self) -> None:
        if self.enabled:
            self.clock.start()
        await self.publish()

    async def stop(self) -> None:
        await self.clock.stop()
        if self._calendar_http:
            await self._calendar_http.aclose()
        await self.http.aclose()

    async def _switch(self, entry: Entry) -> None:
        await self.speakers.note(await self.later.run(entry))

    async def _sleep(self, room: str | None) -> None:
        await self.house.sleep(room)

    # --- Anzeige ---

    async def publish(self) -> None:
        rows = {
            "timers": ("Timer und Wecker", self.clock.listing()),
            "lists": ("Listen", {"lists": self.lists.listing()}),
        }
        for kind, (title, data) in rows.items():
            if kind not in self._state.widgets and not any(
                isinstance(value, list) and value for value in data.values()
            ):
                continue  # Eine leere Karte erscheint erst, wenn sie gebraucht wurde
            update = WidgetUpdate(
                id=kind,
                kind=kind,
                title=title,
                status="ok",
                data=cast("dict[str, object]", data),
                updated_at=time.time(),
            )
            self._state.widgets[kind] = update
            await self._state.emit(update)

    # --- Dialog ---

    async def hush(self, text: str) -> str | None:
        """ "Stopp" und "Schlummern", solange etwas klingelt. Geht allem anderen vor."""
        if not self.enabled or not self.clock.stoppable:
            return None
        plain = flat(strip_lead(text)) or flat(text).strip(" .!?")
        ring = self.clock.last_ring()
        if _SNOOZE.match(plain) and ring:
            length = tp.find_duration(plain)
            entry = await self.clock.snooze(length[0] if length else SNOOZE_S)
            assert entry is not None
            return await self._finish(
                text, Done(f"Okay, bis {tp.say_time(self.clock.moment(entry))}.", "snooze")
            )
        if _STOP.match(plain):
            await self.clock.silence()
            return await self._finish(text, Done("Okay.", "ring_stop"))
        return None

    def asking(self, channel: str) -> bool:
        """Wartet hier noch eine Rückfrage auf Antwort?"""
        asked = self._asked.get(channel)
        return asked is not None and asked[0] > time.monotonic()

    async def intercept(self, text: str, channel: str, room: str | None) -> str | None:
        """Die Antwort, wenn der Satz eine Alltagsfunktion meint, sonst None."""
        self._current = (channel, room)
        if not self.enabled or len(text) > MAX_CHARS:
            return None
        asked = self._asked.pop(channel, None)
        if asked and asked[0] > time.monotonic() and is_abort(text):
            return await self._finish(text, Done("Okay, dann nicht.", "ask_cancelled"))
        text = self._continued(text, channel)
        turn = Turn(strip_lead(text) or " ".join(text.split()).rstrip(" .!?"), channel, room)
        entries, lists = list(self.clock.entries), copy.deepcopy(self.lists.lists)
        try:
            done = await asked[1](turn) if asked and asked[0] > time.monotonic() else None
            done = done or await self._answer(turn)
        except ValueError as exc:  # Text für den Nutzer (z. B. zu viele Einträge)
            log.info("Alltagsfunktion abgelehnt: %s", exc)
            done = Done(str(exc), "rejected")
        except Exception:
            # Nicht an das Modell weitergeben: Der Befehl kann schon halb ausgeführt sein.
            log.exception("Alltagsfunktion fehlgeschlagen")
            done = Done("Das hat gerade nicht geklappt. Details stehen im Log.", "failed")
        if done is None:
            return None
        if done.ask:
            self._asked[channel] = (time.monotonic() + ASK_TTL_S, done.ask)
        if done.action == "weather":
            self._weather_at[channel] = time.monotonic()
        self._remember_undo(done, entries, lists)
        return await self._finish(text, done)

    def _continued(self, text: str, channel: str) -> str:
        """ "Und morgen?" kurz nach einer Wetterfrage meint wieder das Wetter."""
        if time.monotonic() - self._weather_at.get(channel, -1e9) > ELLIPSIS_S:
            return text
        found = _AND_THEN.match(text.strip())
        if found is None:
            return text
        full = f"Wie wird das Wetter {found['when']}"
        when = weather_talk.asks_weather(full, self.clock.now())
        return full if when is not None and not when.empty else text

    def _remember_undo(self, done: Done, entries: list[Entry], lists: dict[str, list[str]]) -> None:
        """Was dieser Satz an Timern, Weckern und Listen geändert hat, lässt sich mit "mach das
        rückgängig" zurücknehmen. Bei allem anderen sagt Cat, dass es nicht geht."""
        added = [e for e in self.clock.entries if e not in entries]
        removed = [e for e in entries if e not in self.clock.entries]
        label = done.text.removeprefix("Okay, ").rstrip(".")
        if added or removed:

            async def restore_clock() -> None:
                await self.clock.remove(added)
                await self.clock.restore(removed)
                await self.publish()

            self._state.actions.add(label, restore_clock)
        elif self.lists.lists != lists:

            async def restore_lists() -> None:
                self.lists.lists = lists
                await self.lists.save()
                await self.publish()

            self._state.actions.add(label, restore_lists)
        elif done.action in _FINAL and not done.text.startswith("Die Lautstärke steht"):
            self._state.actions.add(label if label != "Okay" else "die Wiedergabe am Gerät")

    async def volume(self, text: str, channel: str, room: str | None) -> str | None:
        """Lautstärke des Echos. Läuft vor allen Rückfragen, sonst würde "Leiser" ein Name."""
        if not self.enabled or len(text) > MAX_CHARS:
            return None
        done = await self.house.echo.volume(Turn(strip_lead(text), channel, room))
        if done is None:
            return None
        self._remember_undo(done, self.clock.entries, self.lists.lists)
        return await self._finish(text, done)

    async def _stop_shutter(self, turn: Turn) -> Done | None:
        """ "Stopp", kurz nachdem ein Rollladen losgefahren ist, meint den Rollladen."""
        if not _HOLD.match(turn.plain):
            return None
        devices = self._state.devices
        moving = [
            spec
            for spec, command in devices.last_group(SHUTTER_RUN_S)
            if spec.type == "shutter" and command != "stop"
        ]
        if not moving:
            return None
        done: list[tuple[DeviceSpec, str]] = []
        problems: list[str] = []
        for spec in moving:
            try:
                await devices.command(spec.id, "stop", source="assistant")
                done.append((spec, "stop"))
            except DeviceError as exc:
                problems.append(str(exc))
        return Done(" ".join([*confirm_many(done), *problems]), "shutter_stop")

    async def command(self, text: str, room: str | None) -> str | None:
        """Ein vollständiger Befehl aus einem Skill. Rückfragen gibt es dort nicht: Fehlt etwas,
        gilt er als nicht verstanden."""
        if not self.enabled:
            return None
        done = await self._answer(Turn(strip_lead(text), "skill", room))
        return None if done is None or done.ask else await self._finish(text, done)

    async def check(self, text: str) -> str | None:
        """Probe ohne Wirkung für einen Skill: was gegen den Befehl spricht, sonst None. Dieselben
        Muster laufen auf leeren Speichern und ohne Lautsprecher, nichts geht ins Internet."""
        unclear = (
            f"„{text}“ ist kein vollständiger Befehl, den ich verstehe. So geht es: {EXAMPLES}."
        )
        if not self.enabled:
            return "Die Alltagsfunktionen sind ausgeschaltet."

        async def nothing(*_: object) -> None: ...

        state, turn = self._state, Turn(strip_lead(text), "probe", None)
        speakers = NoSpeakers(state)
        zone = state.settings.timezone
        clock = Clock(NullStore(), speakers, zone, nothing, nothing, nothing)
        radio = self.house.radio
        is_device = self.house.is_device
        house = HouseTalk(
            speakers,
            clock,
            NullStore(),
            radio,
            is_device,
            state.spawn,
            MusicTalk(state.music, probe=True),
        )
        # Gefüllt, damit "Leere die Einkaufsliste" auffällt: Das braucht ein Ja, das ein Skill
        # nicht geben kann.
        lists = Lists(NullStore())
        lists.lists = {n: ["Probe"] for n in (SHOPPING, TASKS, *self.lists.lists)}
        named = self._names_device(turn.text)
        if self.house.echo.parse(turn.plain)[0]:
            return None
        done = await house.handle(turn)
        if done is None and not named:
            done = await TimeTalk(clock).handle(turn)
        done = done or await LaterTalk(clock, state.devices).handle(turn)
        if done:
            return done.text if done.action == "rejected" else unclear if done.ask else None
        if listed := await lists.handle(turn.text):
            return unclear if listed[1] else None
        now = clock.now()
        if event := calendar_talk.wants_event(turn.text, now):
            timed = _event_start(event, now) is not None and not event.when.repeat
            return None if event.title and timed else unclear
        known = (
            _REPEAT.match(turn.plain)
            or _BRIEFING.match(turn.plain)
            or calendar_talk.asks_calendar(turn.text, now)
            or weather_talk.asks_weather(turn.text, now)
            or weather_talk.elsewhere(turn.text, now)
            or asks_news(turn.text)
            or quick.answer(turn.text, now)
        )
        return None if known else unclear

    async def rename_room(self, old: str, new: str) -> None:
        await self.clock.rename_room(old, new)
        await self.house.rename_room(old, new)

    async def _finish(self, text: str, done: Done) -> str:
        ok = done.action not in ("failed", "rejected", "speaker_failed")
        await self._state.audit.record(
            f"assistant.{done.action}", {"text": text}, done.text, ok=ok, source="assistant"
        )
        return done.text

    async def _answer(self, turn: Turn) -> Done | None:
        plain = turn.plain
        now = self.clock.now()
        if _REPEAT.match(plain):
            last = next((m for m in reversed(self._state.chat) if m.role == "assistant"), None)
            return Done(last.text if last else "Ich habe noch nichts gesagt.", "repeat")
        # Durchsagen zuerst: "Sag in der Küche, dass der Timer läuft" ist kein Timer-Befehl.
        named = self._names_device(turn.text)
        if done := await self._stop_shutter(turn):
            return done
        for part in (
            self.house.handle,
            *([] if named else [self.time.handle]),
            self._lists,
            self._calendar,
        ):
            if done := await part(turn):
                return done
        if done := await self.later.handle(turn):
            return done
        if _BRIEFING.match(plain):
            return Done(await self.briefing(), "briefing")
        quick_on = self._state.quick.on
        when = weather_talk.asks_weather(turn.text, now) if quick_on("wetter") else None
        lead = ""
        if when is None and quick_on("wetter"):
            if found := weather_talk.elsewhere(turn.text, now):
                place, when = found
                if there := await self._state.web.weather_at(place):
                    told = weather_talk.answer(turn.text, when, there, now)
                    return Done(f"In {there['name']}: {told}", "weather")
                lead = f"Das Wetter für {place} kenne ich nicht, nur das bei euch. "
        if when:
            if data := await self._weather():
                return Done(lead + weather_talk.answer(turn.text, when, data, now), "weather")
            return None
        if asks_news(turn.text):
            if self.news is None:
                hint = "Nachrichten sind ausgeschaltet. Einschalten geht mit CAT_NEWS=true in der .env."
                return Done(hint, "news")
            return Done(await self.news.answer(), "news")
        if quick_on("auskunft") and (reply := quick.answer(turn.text, now)):
            return Done(reply, "quick")
        return await self._when_is(turn)

    async def _lists(self, turn: Turn) -> Done | None:
        result = await self.lists.handle(turn.text)
        if result is None:
            return None
        text, to_clear = result
        await self.publish()
        if to_clear is None:
            return Done(text, "list")

        async def confirm(answer: Turn) -> Done | None:
            yes = parse_yes_no(answer.text)
            if yes is None:
                return None
            if not yes:
                return Done("Okay, es bleibt alles stehen.", "list")
            cleared = await self.lists.clear(to_clear)
            await self.publish()
            return Done(cleared, "list_clear")

        return Done(text, "ask", confirm)

    async def _weather(self) -> dict[str, Any] | None:
        manager = self._state.plugins
        plugin = manager.running("weather") if manager else None
        return await plugin.current() if isinstance(plugin, WeatherPlugin) else None

    async def weather(self) -> dict[str, Any] | None:
        return await self._weather()

    # --- Kalender ---

    async def _calendar(self, turn: Turn) -> Done | None:
        now = self.clock.now()
        if wanted := calendar_talk.wants_event(turn.text, now):
            if self.calendar is None:
                return Done(_NO_CALENDAR, "calendar")
            if not self.calendar.writable:
                return Done(
                    "Ich darf den Kalender nur lesen. Eintragen erlaubst du mit "
                    "CAT_CALDAV_WRITE=true in der .env.",
                    "calendar",
                )
            return await self._add_event(wanted)
        if _WASTE.match(turn.plain):
            return await self._waste(now)
        if done := await self._edit_event(turn, now):
            return done
        asked = calendar_talk.asks_calendar(turn.text, now)
        if asked is None or _BRIEFING.match(turn.plain):
            return None
        if self.calendar is None:
            return (
                Done(_NO_CALENDAR, "calendar") if re.search("termin|kalender", turn.plain) else None
            )
        if not asked.sure and self.clock.of("switch") and "geplant" in turn.plain:
            return None  # "Was ist geplant?" meint dann die geplanten Schaltungen
        try:
            events = await self._events_for(asked, now)
            if asked.who:
                events = [e for e in events if asked.who in flat(e.title)]
                if not events and not asked.sure:
                    return None
            if asked.open and not events:
                far = replace(asked, last=now.date() + timedelta(days=365), nearest=1)
                later = await self._events_for(far, now)
                later = [e for e in later if asked.who in flat(e.title)]
                if later:
                    event = calendar_talk.say_event(later[0], now)
                    text = f"In den nächsten zwei Wochen steht nichts an. Danach kommt {event}."
                    return Done(text, "calendar")
        except caldav.CalendarError as exc:
            return Done(str(exc), "calendar")
        return Done(calendar_talk.say_events(events, asked, now), "calendar")

    async def _events_for(self, asked: calendar_talk.Asked, now: datetime) -> list[caldav.Event]:
        assert self.calendar is not None
        events = await self.calendar.events(asked.first, asked.last)
        return calendar_talk.coming(events, now) if asked.coming else events

    async def _waste(self, now: datetime) -> Done:
        """ "Welche Tonne ist dran?": die nächste Abholung aus Kalender und Erinnerungen."""
        rows = [
            (self.clock.moment(e), e.label)
            for e in self.clock.of("reminder")
            if _WASTE_WORD.search(flat(e.label))
        ]
        if self.calendar:
            try:
                events = await self.calendar.events(now.date(), now.date() + timedelta(days=30))
            except caldav.CalendarError as exc:
                return Done(str(exc), "calendar")
            rows += [
                (e.start, e.title)
                for e in events
                if _WASTE_WORD.search(flat(e.title)) and (e.all_day or e.start > now)
            ]
        if not rows:
            return Done(
                "Dazu steht nichts im Kalender. Trag die Termine ein, zum Beispiel: Trag am "
                "Montag Papiertonne in den Kalender ein.",
                "calendar",
            )
        rows.sort(key=lambda r: r[0])
        day = rows[0][0].date()
        names = join(list(dict.fromkeys(name for moment, name in rows if moment.date() == day)))
        when = tp.say_day(day, now.date())
        return Done(f"{when[0].upper()}{when[1:]}: {names}.", "calendar")

    async def _add_event(self, event: calendar_talk.Wanted) -> Done:
        assert self.calendar is not None
        now = self.clock.now()
        title, when = event.title, event.when
        if when.repeat:
            return Done("Wiederkehrende Termine kann ich nicht eintragen.", "calendar")
        start = _event_start(event, now)
        if not title or start is None:

            async def more(answer: Turn) -> Done | None:
                told = calendar_talk.read_event(answer.text, now)
                if title and told.when.empty:
                    return None
                timed = event if told.when.empty else told
                return await self._add_event(replace(timed, title=title or told.title))

            question = "Wann ist der Termin?" if title else "Wie heißt der Termin?"
            return Done(question, "ask", more)
        moment, all_day = start
        end: datetime | None = moment + event.length if event.length else None
        if event.last and event.last > moment.date():
            end = tp.at(event.last, moment.hour, moment.minute, now)
            all_day = True
        try:
            await self.calendar.add(title, moment, all_day, end)
        except caldav.CalendarError as exc:
            return Done(str(exc), "calendar")
        text = calendar_talk.say_added(title, moment, all_day, end, now)
        return Done(text, "calendar_add")

    async def _edit_event(self, turn: Turn, now: datetime) -> Done | None:
        """Verschieben oder löschen."""
        drop = calendar_edit.wants_drop(turn.text, now)
        move = None if drop else calendar_edit.wants_move(turn.text, now)
        if not drop and not move:
            return None
        sure = bool(drop) or bool(move and move[3])  # "Termin" oder "Kalender" kommt vor
        if self.calendar is None or not self.calendar.writable:
            hint = _NO_CALENDAR if self.calendar is None else "Ich darf den Kalender nur lesen."
            return Done(hint, "calendar") if sure else None
        if move:
            return await self._pick_event(move[0], move[1], move[2], sure)
        assert drop is not None
        return await self._pick_event(*drop, None, True)

    async def _pick_event(
        self, words: list[str], day: date | None, to: tp.When | None, sure: bool
    ) -> Done | None:
        assert self.calendar is not None
        now = self.clock.now()
        today = now.date()
        if not words and day is None:

            async def named(answer: Turn) -> Done | None:
                when = tp.parse_when(answer.plain, now)
                rest = calendar_edit.name_words(tp.cut(answer.plain, when.spans))
                return (
                    await self._pick_event(rest, when.day, to, True) if rest or when.day else None
                )

            return Done("Welchen Termin meinst du?", "ask", named) if sure else None
        try:
            events = await self.calendar.events(day or today, day or today + timedelta(days=365))
        except caldav.CalendarError as exc:
            return Done(str(exc), "calendar")
        # Von einer Serie zählt nur der nächste Termin.
        hits = list({e.url: e for e in reversed(calendar_edit.matching(events, words))}.values())
        hits.sort(key=lambda e: e.start)
        if not hits:
            return (
                Done("So einen Termin finde ich nicht im Kalender.", "calendar") if sure else None
            )
        if len(hits) > 1:

            async def which(answer: Turn) -> Done | None:
                when = tp.parse_when(answer.plain, now)
                rest = calendar_edit.name_words(tp.cut(answer.plain, when.spans))
                if when.day is None and not rest:
                    return None
                return await self._pick_event([*words, *rest], when.day or day, to, True)

            rows = join([calendar_talk.say_event(e, now) for e in hits[:4]], "oder")
            return Done(f"Welchen meinst du: {rows}?", "ask", which)
        event = hits[0]
        try:
            raw, etag = await self.calendar.load(event)
            if calendar_edit.is_series(raw):
                return Done(calendar_edit.series(event), "calendar")
            if to is not None:
                start, all_day = calendar_edit.new_start(event, to, now)
                changed = calendar_edit.move(raw, event, start, all_day)
                await self.calendar.replace(event, changed, etag)
                moved = caldav.Event(start, event.title, all_day)
                return Done(
                    f"Okay, verschoben: {calendar_talk.say_event(moved, now)}.", "calendar_move"
                )
        except caldav.CalendarError as exc:
            return Done(str(exc), "calendar")

        async def confirm(answer: Turn) -> Done | None:
            assert self.calendar is not None
            yes = parse_yes_no(answer.text)
            if yes is None:
                return None
            if not yes:
                return Done("Okay, der Termin bleibt.", "calendar")
            try:
                await self.calendar.delete(event, etag)
            except caldav.CalendarError as exc:
                return Done(str(exc), "calendar")
            return Done(f"Okay, {event.title} ist gelöscht.", "calendar_delete")

        return Done(f"Soll ich {calendar_talk.say_event(event, now)} löschen?", "ask", confirm)

    async def _when_is(self, turn: Turn) -> Done | None:
        """ "Wann ist der Zahnarzt?" Steht nichts Passendes im Kalender, ist das Modell dran."""
        now = self.clock.now()
        which = calendar_talk.asks_when(turn.text, now)
        if self.calendar is None or not which:
            return None
        today, year = now.date(), timedelta(days=365)
        try:
            if which.past:
                events = await self.calendar.events(today - year, today)
                events = [e for e in reversed(events) if e.start <= now]
            else:
                events = await self.calendar.events(today, today + year)
                events = [e for e in events if e.all_day or e.start > now]
        except caldav.CalendarError as exc:
            return Done(str(exc), "calendar") if which.sure else None
        if hits := calendar_talk.about(events, which.words):
            return Done(calendar_talk.say_when(hits, which, now), "calendar")
        if near := calendar_talk.maybe(events, which.words):
            rows = join([calendar_talk.say_event(e, now) for e in near[:3]])
            return Done(f"Genau das finde ich nicht im Kalender. Dort steht: {rows}.", "calendar")
        return Done("Dazu steht nichts im Kalender.", "calendar") if which.sure else None

    # --- Tagesüberblick ---

    async def briefing(self) -> str:
        now = self.clock.now()
        day = f"{tp.DAY_NAMES[now.weekday()]}, der {now.day}. {tp.MONTH_NAMES[now.month - 1]}"
        parts = [f"Heute ist {day}."]
        if data := await self._weather():
            parts.append(weather_talk.answer("wetter heute", tp.When(day=now.date()), data, now))
        if self.calendar:
            try:
                events = await self.calendar.events(now.date(), now.date())
                coming = [e for e in events if e.all_day or e.start > now - timedelta(minutes=30)]
                today = calendar_talk.Asked(now.date(), now.date())
                parts.append(calendar_talk.say_events(coming, today, now))
            except caldav.CalendarError as exc:
                parts.append(str(exc))
        parts += self.time.today()
        if tasks := self.lists.lists.get(TASKS):
            rows = join(tasks[:3]) + (" und mehr" if len(tasks) > 3 else "")
            amount = count(len(tasks), "eine Aufgabe", "Aufgaben")
            parts.append(
                f"Auf der Aufgabenliste {'steht' if len(tasks) == 1 else 'stehen'} {amount}: {rows}."
            )
        return " ".join(parts)

    # --- Werkzeug für die Sprachmodelle ---

    def tools(self) -> list[Tool]:
        return [self.tool(), self.echo_tool()]

    def echo_tool(self) -> Tool:
        """Freie Formulierungen ("Das dröhnt ja") übersetzt das Modell in einen Echo-Befehl."""

        async def run(args: dict[str, Any], ctx: ToolContext) -> str:
            text = args.get("command")
            if not isinstance(text, str) or not text.strip():
                raise ToolError("command fehlt.")
            done = await self.house.echo.handle(Turn(strip_lead(text), *self._current), sure=True)
            if done is None:
                raise ToolError(f"Nicht verstanden. Möglich sind: {ECHO_COMMANDS}.")
            if done.action == "speaker_failed":
                raise ToolError(done.text)
            ctx.final_replies.append(done.text)
            return done.text

        return Tool(
            name="echo",
            description=(
                "Steuert den Lautsprecher (Echo), über den der Nutzer spricht: Lautstärke, Klang, "
                f"laufende Musik. command ist einer von: {ECHO_COMMANDS}. Ein Raum geht dazu: "
                "leiser in der Küche."
            ),
            parameters={
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Echo-Befehl"}},
                "required": ["command"],
            },
            handler=run,
            risk="low",
        )

    def tool(self) -> Tool:
        async def run(args: dict[str, Any], ctx: ToolContext) -> str:
            text = args.get("command")
            if not isinstance(text, str) or not text.strip():
                raise ToolError("command fehlt.")
            reply = await self.intercept(text, *self._current)
            if reply is None:
                raise ToolError(f"Nicht verstanden. So geht es: {EXAMPLES}.")
            ctx.final_replies.append(reply)
            return reply

        return Tool(
            name=TOOL_NAME,
            description=(
                "Timer, Wecker, Erinnerungen, Listen, Durchsagen in Räume, Lautstärke, Radio und "
                f"Kalender. command ist ein kurzer deutscher Befehl. Beispiele: {EXAMPLES}."
            ),
            parameters={
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Befehl auf Deutsch"}},
                "required": ["command"],
            },
            handler=run,
            risk="low",
        )


def _event_start(event: calendar_talk.Wanted, now: datetime) -> tuple[datetime, bool] | None:
    """(Beginn, ganztägig), None ohne brauchbare Zeit."""
    when = event.when
    all_day = when.hour is None and when.delta is None and not when.part
    if all_day and when.day is not None and not when.repeat:
        return tp.at(when.day, 9, 0, now), True  # auch heute, die Uhrzeit zählt nicht
    moment = tp.resolve(when, now, guess_evening=True)
    return None if moment is None else (moment, all_day)


_NO_CALENDAR = "Es ist kein Kalender eingerichtet. Wie das geht, steht in docs/assistant.md im Abschnitt Kalender."
