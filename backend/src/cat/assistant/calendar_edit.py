"""Termine finden, verschieben und löschen: Sätze verstehen und den iCalendar-Text ändern."""

import re
from datetime import UTC, date, datetime, timedelta

from cat.assistant import timeparse as tp
from cat.assistant.caldav import STAMP, CalendarError, Event, fold, unfold
from cat.assistant.words import flat

_CALENDAR = re.compile(r"termin|kalender|kalendereintrag")
_DROP = re.compile(
    r"^(?:losch\w*|streich\w*|entfern\w*|nimm|sag\w*|storniere?)\s+(?P<what>.*(?:termin|kalender).*)$"
)
_DROP_END = re.compile(r"\s+(?:ab|raus|heraus|weg)$")
_MOVE = re.compile(r"^(?:verschieb\w*|verleg\w*|schieb\w*)\s+(?P<what>.+)\s+auf\s+(?P<to>.+)$")
_WHEN_IS = re.compile(
    r"^wann (?:ist|sind|habe ich|haben wir|hat \w+)\s+(?P<what>(?!mein nachst|unser nachst).+)$"
)
_FILLER = frozenset(
    """den die das der dem des ein eine einen einem mein meine meinen meinem unser unsere unseren
    unserem termin termine terminen kalender familienkalender kalendereintrag eintrag aus im in vom von am beim bei
    zum zur mit bitte mal mir uns wieder denn eigentlich noch und um namens""".split()
)
# "Sag den Kindern, dass der Termin ..." ist eine Durchsage, kein Absagen.
_SAYING = re.compile(r"^sag\w*\s(?!.*\sab$)")


def name_words(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", flat(text))
    words = [re.sub(r"(?<=[a-z]{3})s?termin$", "", w) for w in words]
    return [w for w in words if w not in _FILLER]


def wants_drop(text: str, now: datetime) -> tuple[list[str], date | None] | None:
    """(Wörter des Titels, Tag) für "Lösch den Termin Zahnarzt morgen"."""
    plain = " ".join(flat(text).split())
    found = _DROP.match(plain)
    if not found or _SAYING.match(plain):
        return None
    what = _DROP_END.sub("", found["what"])
    when = tp.parse_when(what, now)
    return name_words(tp.cut(what, when.spans)), when.day


def wants_move(text: str, now: datetime) -> tuple[list[str], date | None, tp.When, bool] | None:
    """(Wörter des Titels, bisheriger Tag, neue Zeit, Kalender genannt?)."""
    plain = " ".join(flat(text).split())
    found = _MOVE.match(plain)
    if not found:
        return None
    to = tp.parse_when(found["to"], now)
    if to.empty or to.repeat or to.delta is not None:
        return None
    what = tp.parse_when(found["what"], now)
    words = name_words(tp.cut(found["what"], what.spans))
    return words, what.day, to, bool(_CALENDAR.search(plain))


def asks_when(text: str) -> list[str] | None:
    """Die Wörter des Titels für "Wann ist der Zahnarzt?"."""
    found = _WHEN_IS.match(" ".join(flat(text).split()))
    return (name_words(found["what"]) or None) if found else None


def matching(events: list[Event], words: list[str]) -> list[Event]:
    return [e for e in events if all(w in flat(e.title) for w in words)]


def new_start(event: Event, to: tp.When, now: datetime) -> tuple[datetime, bool]:
    """(neuer Beginn, ganztägig). Was der Satz nicht nennt, bleibt wie es war."""
    day = to.day or event.start.date()
    if to.hour is None and not to.part:
        clock = event.start
        return clock.replace(year=day.year, month=day.month, day=day.day), event.all_day
    fixed = tp.When(
        day=day, hour=to.hour, minute=to.minute, part=to.part, exact=to.exact, spans=to.spans
    )
    moment = tp.resolve(fixed, now, guess_evening=True)
    if moment is None:
        raise CalendarError("Diese Zeit ist schon vorbei.")
    return moment, False


def move(raw: str, event: Event, start: datetime, all_day: bool) -> str:
    """Der Termin mit neuer Zeit. Alles andere (Ort, Erinnerungen, Teilnehmer) bleibt stehen."""
    length = (event.end or event.start) - event.start
    if event.all_day and not all_day:
        length = timedelta(hours=1)
    if all_day:
        days = max(1, round(length / timedelta(days=1)))
        last = start.date() + timedelta(days=days)
        times = {
            "DTSTART": f"DTSTART;VALUE=DATE:{start:%Y%m%d}",
            "DTEND": f"DTEND;VALUE=DATE:{last:%Y%m%d}",
        }
    else:
        begin = start.astimezone(UTC)
        times = {
            "DTSTART": f"DTSTART:{begin.strftime(STAMP)}",
            "DTEND": f"DTEND:{(begin + length).strftime(STAMP)}",
        }
    out: list[str] = []
    inside, depth, sequence = False, 0, 0
    for line in unfold(raw):
        head, _, value = line.partition(":")
        name = head.partition(";")[0].upper()
        if name == "BEGIN" and value.upper() == "VEVENT":
            inside, depth = True, 0
        elif inside and name == "BEGIN":
            depth += 1
        elif inside and name == "END" and value.upper() != "VEVENT":
            depth -= 1
        elif inside and name == "END":
            inside = False
            stamp = datetime.now(UTC).strftime(STAMP)
            out += [*times.values(), f"SEQUENCE:{sequence + 1}"]
            out += [f"DTSTAMP:{stamp}", f"LAST-MODIFIED:{stamp}"]
        elif inside and depth == 0:
            if name in ("RRULE", "RDATE", "RECURRENCE-ID"):
                raise CalendarError(series(event))
            if name == "SEQUENCE":
                sequence = int(value) if value.strip().isdigit() else 0
            if name in ("DTSTART", "DTEND", "DURATION", "SEQUENCE", "DTSTAMP", "LAST-MODIFIED"):
                continue
        out.append(line)
    return fold(out)


def is_series(raw: str) -> bool:
    return bool(re.search(r"^(?:RRULE|RDATE|RECURRENCE-ID)[;:]", "\n".join(unfold(raw)), re.M))


def series(event: Event) -> str:
    return f"{event.title} wiederholt sich. Serien änderst du bitte auf der Kalenderseite."
