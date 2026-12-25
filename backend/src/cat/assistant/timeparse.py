"""Deutsche Zeitangaben: Dauer ("anderthalb Stunden"), Uhrzeit ("Viertel vor acht"), Tag,
Wiederholung ("jeden Montag"). Gearbeitet wird auf `words.flat`, damit Fundstellen passen."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from cat.assistant.words import NUM, NUMBERS, german, join, number

DAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
DAY_NAMES = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = (
    "januar", "februar", "marz", "april", "mai", "juni", "juli", "august", "september",
    "oktober", "november", "dezember",
)  # fmt: skip
MONTH_NAMES = (
    "Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
    "Oktober", "November", "Dezember",
)  # fmt: skip
_DAY = "|".join((*DAYS, "sonnabend"))
_MONTH = "|".join(MONTHS)

Span = tuple[int, int]


def cut(text: str, spans: list[Span]) -> str:
    """Der Text ohne die Fundstellen."""
    out, pos = [], 0
    for start, end in sorted(spans):
        if start >= pos:
            out.append(text[pos:start])
        pos = max(pos, end)
    return " ".join([*out, text[pos:]])


def _blank(text: str, span: Span) -> str:
    """Eine Fundstelle unkenntlich machen, ohne die Positionen zu verschieben."""
    return text[: span[0]] + "\x00" * (span[1] - span[0]) + text[span[1] :]


# --- Dauer ---

_UNITS = {"sek": 1, "min": 60, "stu": 3600, "std": 3600, "h": 3600, "tag": 86400, "woc": 604800}
_UNIT = r"(?P<{0}>sekunden?|sek|minuten?|min|stunden?|std|h|tage?n?|wochen?)\b\.?"
_HALF = r"(?:(?:eine[rn]?|ne[rn]?)\s+)?(?:(?P<half>halben?\s+stunde)|(?P<quart>viertel\s?stunde)|(?P<three>dreiviertel\s?stunde))\b"
_PART = re.compile(rf"(?P<n>{NUM})\s*-?\s*" + _UNIT.format("u"))
_HALF_RE = re.compile(_HALF)
_GLUE = re.compile(r"\s*(?:,|und)?\s*")
_BARE_MINUTES = re.compile(rf"\s+(?:und\s+)?({NUM})\b(?!\s*(?:uhr|prozent|grad))")


def _duration_at(text: str, pos: int) -> tuple[float, int] | None:
    if found := _HALF_RE.match(text, pos):
        seconds = 1800.0 if found["half"] else 900.0 if found["quart"] else 2700.0
        return seconds, found.end()
    if found := _PART.match(text, pos):
        return number(found["n"]) * _UNITS[found["u"][:3]], found.end()
    return None


def find_duration(text: str) -> tuple[float, Span] | None:
    """Die erste Dauer im geglätteten Text (Sekunden, Fundstelle)."""
    for start in re.finditer(r"(?<![\w.,:])(?=[\w])", text):
        first = _duration_at(text, start.start())
        if first is None:
            continue
        total, end = first
        hours = total >= 3600 and total % 3600 == 0
        while True:
            glue = _GLUE.match(text, end)
            more = _duration_at(text, glue.end()) if glue and glue.end() > end else None
            if more is None:
                break
            total, end, hours = total + more[0], more[1], False
        # "eine Stunde dreißig"
        if hours and (bare := _BARE_MINUTES.match(text, end)) and number(bare[1]) < 60:
            total, end = total + number(bare[1]) * 60, bare.end()
        return total, (start.start(), end)
    return None


def say_duration(seconds: float, dative: bool = False) -> str:
    """5400 -> "1 Stunde und 30 Minuten"."""
    left = max(0, round(seconds))
    days = "Tagen" if dative else "Tage"
    parts: list[str] = []
    for size, one, many in ((86400, "Tag", days), (3600, "Stunde", "Stunden")):
        n, left = divmod(left, size)
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    minutes, secs = divmod(left, 60)
    if minutes:
        parts.append(f"{minutes} {'Minute' if minutes == 1 else 'Minuten'}")
    if secs and len(parts) < 2:
        parts.append(f"{secs} {'Sekunde' if secs == 1 else 'Sekunden'}")
    return join(parts) or "0 Sekunden"


def short_length(seconds: float) -> str:
    """Name eines Timers ohne Namen: "10-Minuten", "90-Sekunden", "1,5-Stunden"."""
    if seconds >= 3600 and seconds % 900 == 0:
        hours = seconds / 3600
        return f"{german(hours)}-Stunden" if hours != 1 else "1-Stunden"
    if seconds >= 60 and seconds % 60 == 0:
        return f"{int(seconds // 60)}-Minuten"
    return f"{int(seconds)}-Sekunden" if seconds < 60 else say_duration(seconds)


# --- Uhrzeit ---

_PRE = r"(?:(?:um|auf|fur|gegen|ab|bis|von|punkt)\s+(?:punkt\s+)?)"
_HOUR = rf"(?:[01]?\d|2[0-4]|{NUM})"
_CLOCK = [
    # 7:30, 7.30 Uhr, 07:30 Uhr
    re.compile(rf"{_PRE}?\b(?P<h>[01]?\d|2[0-4])(?::|\.)(?P<m>[0-5]\d)(?!\d|\.\d)(?:\s*uhr\b)?"),
    # fünf vor halb acht, zehn nach sieben, viertel vor acht
    re.compile(
        rf"{_PRE}?\b(?P<off>{NUM}|viertel)\s+(?:minuten?\s+)?(?P<dir>vor|nach)\s+"
        rf"(?P<half>halb\s+)?(?P<h>{_HOUR})\b(?!\s*(?:tag|woche|monat|minute|stunde))(?:\s*uhr\b)?"
    ),
    re.compile(rf"{_PRE}?\b(?P<frac>halb|dreiviertel|viertel)\s+(?P<h>{_HOUR})\b(?:\s*uhr\b)?"),
    # 7 Uhr 30, sieben Uhr dreißig, 7 Uhr
    re.compile(rf"{_PRE}?\b(?P<h>{_HOUR})\s*uhr\b(?:\s+(?P<m>{NUM})\b(?!\s*(?:minute|stunde|x)))?"),
]
_BARE_CLOCK = re.compile(
    rf"(?:um|auf|fur|gegen|ab|bis)\s+(?P<h>{_HOUR})\b"
    r"(?!\s*(?:-|minute|sekunde|stunde|tag|woche|prozent|grad|std|min\b|sek|\d|[.,:]\d))"
)
_NAMED_CLOCK = re.compile(r"\b(?:um\s+|zur?\s+)?(?P<name>mitternacht|mittagszeit)\b|\bam mittag\b")

_PART_OF_DAY = re.compile(
    r"\b(?:(?:am|in der|heute|jeden)\s+)?(?P<p>morgens|fruhmorgens|fruh|vormittags?|mittags?|"
    r"nachmittags?|abends?|nachts?)\b"
)
_AM_MORGEN = re.compile(r"\b(?:am|jeden)\s+morgen\b")
_DEFAULT_HOUR = {"morgen": 8, "vormittag": 10, "mittag": 12, "nachmittag": 15, "abend": 19}


@dataclass
class When:
    """Was der Satz über die Zeit sagt. `hour` fehlt, wenn keine Uhrzeit vorkam."""

    day: date | None = None
    hour: int | None = None
    minute: int = 0
    part: str = ""  # morgen, vormittag, mittag, nachmittag, abend, nacht
    repeat: tuple[int, ...] = ()  # Wochentage 0 bis 6, leer = einmalig
    delta: float | None = None  # "in 20 Minuten": Sekunden ab jetzt
    exact: bool = False  # 24-Stunden-Angabe oder Tageszeit genannt: nichts zu raten
    spans: list[Span] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return (
            self.day is None
            and self.hour is None
            and not self.part
            and not self.repeat
            and self.delta is None
        )


_DAY_SHIFT = re.compile(r"\b(?P<w>ubermorgen|heute|(?<!am )(?<!jeden )(?<!guten )morgen(?!s))\b")
_WEEKDAY = re.compile(
    rf"\b(?:(?:am|fur|ab|bis)\s+)?(?:(?P<next>nachste[nr]?|kommende[nr]?|diese[nr]?)\s+)?"
    rf"(?P<d>{_DAY})(?P<part>fruh|morgen|vormittag|mittag|nachmittag|abend|nacht)?\b"
)
_DATE = re.compile(
    rf"\b(?:(?:am|fur|zum|bis|bis zum|den|der)\s+)*(?P<d>\d{{1,2}})\.\s*"
    rf"(?:(?P<m>\d{{1,2}})\.(?!\d{{3}})|(?P<mn>{_MONTH})\b)\s*(?P<y>(?:20)?\d{{2}}\b(?!\s*(?::|uhr)))?"
)
_WORD_DATE = re.compile(
    rf"\b(?:(?:am|fur|zum|den|der)\s+)*(?P<d>[a-z]+?)(?:ste[nr]?|te[nr]?|ten)\s+(?P<m>{_MONTH})\b"
)
_IN = re.compile(r"\b(?:in|nach)\s+(?:etwa\s+|circa\s+|ca\.\s+|ungefahr\s+|genau\s+)?")
_EVERY_DAY = re.compile(r"\b(?:jeden\s+tag|taglich|alle\s+tage|tag\s+fur\s+tag)\b")
_WORKDAYS = re.compile(
    r"\b(?:werktags|unter\s+der\s+woche|(?:an|fur)?\s*(?:jedem\s+|allen\s+)?"
    r"(?:werktagen?|wochentagen?|arbeitstagen?)|(?:jeden\s+)?(?:werktag|arbeitstag)|"
    r"(?:von\s+)?montags?\s+bis\s+freitags?)\b"
)
_WEEKENDS = re.compile(r"\b(?:jedes\s+wochenende|wochenends|an\s+wochenenden|am\s+wochenende)\b")
_EVERY = re.compile(
    rf"\bjeden\s+(?P<a>{_DAY})(?P<more>(?:\s*(?:,|und)\s*(?:jeden\s+)?(?:{_DAY})\b)*)"
)
_EACH_S = re.compile(rf"\b(?:{_DAY})s\b(?:\s*(?:,|und)\s*(?:{_DAY})s\b)*")


def _weekday(name: str) -> int:
    return 5 if name == "sonnabend" else DAYS.index(name)


def _ordinal(word: str) -> int | None:
    """ "vierundzwanzig" (Stamm von "vierundzwanzigsten") -> 24."""
    special = {"er": 1, "zwei": 2, "drit": 3, "sieb": 7, "ach": 8}
    if word in special:
        return special[word]
    value = NUMBERS.get(word)
    return int(value) if value is not None and 1 <= value <= 31 else None


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _next_date(today: date, month: int, day: int) -> date | None:
    for year in range(today.year, today.year + 5):  # 29. Februar
        found = _safe_date(year, month, day)
        if found and found >= today:
            return found
    return None


def find_date(text: str, today: date) -> tuple[date, Span] | None:
    """Ein Kalenderdatum: 24.12., 3. März 2027, vierundzwanzigster Dezember."""
    for found in _DATE.finditer(text):
        month = int(found["m"]) if found["m"] else MONTHS.index(found["mn"]) + 1
        if found["y"]:
            year = int(found["y"])
            day = _safe_date(year + 2000 if year < 100 else year, month, int(found["d"]))
        else:
            day = _next_date(today, month, int(found["d"])) if 1 <= month <= 12 else None
        if day:
            return day, (found.start(), len(found.group().rstrip()) + found.start())
    for found in _WORD_DATE.finditer(text):
        ordinal = _ordinal(found["d"]) or _ordinal(found["d"].removesuffix("s"))
        if ordinal and (day := _next_date(today, MONTHS.index(found["m"]) + 1, ordinal)):
            return day, found.span()
    return None


def _repeat(text: str) -> tuple[tuple[int, ...], Span] | None:
    for pattern, days in (
        (_EVERY_DAY, tuple(range(7))),
        (_WORKDAYS, tuple(range(5))),
        (_WEEKENDS, (5, 6)),
    ):
        if found := pattern.search(text):
            if pattern is _WEEKENDS and found.group().startswith("am"):
                continue  # "am Wochenende" ist meist das nächste
            return days, found.span()
    if found := (_EVERY.search(text) or _EACH_S.search(text)):
        names = re.findall(_DAY, found.group())
        return tuple(sorted({_weekday(n) for n in names})), found.span()
    return None


def _clock(text: str) -> tuple[int, int, Span, bool] | None:
    """(Stunde, Minute, Fundstelle, eindeutig als 24-Stunden-Zeit gesprochen)."""
    for index, pattern in enumerate(_CLOCK):
        for found in pattern.finditer(text):
            hour = number(found["h"])
            if hour != int(hour) or hour > 24:
                continue
            minute = 0
            if index in (0, 3):
                minute = int(number(found["m"])) if found["m"] else 0
                if minute > 59:
                    continue
            elif index == 1:
                offset = 15 if found["off"] == "viertel" else int(number(found["off"]))
                base = int(hour) * 60 - (30 if found["half"] else 0)
                total = base + (offset if found["dir"] == "nach" else -offset)
                hour, minute = divmod(total % 1440, 60)
            else:
                part = {"halb": 30, "viertel": 45, "dreiviertel": 15}[found["frac"]]
                hour, minute = divmod((int(hour) * 60 - part) % 1440, 60)
            clear = int(hour) > 12 or (found["h"].startswith("0") and len(found["h"]) == 2)
            return int(hour) % 24, minute, found.span(), clear or int(hour) == 0
    if found := _NAMED_CLOCK.search(text):
        midnight = found["name"] == "mitternacht"
        return (0 if midnight else 12), 0, found.span(), True
    if (found := _BARE_CLOCK.search(text)) and number(found["h"]) in range(25):
        hour = int(number(found["h"]))
        return hour % 24, 0, found.span(), hour > 12
    return None


def parse_when(text: str, now: datetime) -> When:
    """Alle Zeitangaben im geglätteten Text."""
    when = When()
    rest = text

    def take(span: Span) -> None:
        nonlocal rest
        when.spans.append(span)
        rest = _blank(rest, span)

    if found := _repeat(rest):
        when.repeat = found[0]
        take(found[1])
    elif dated := find_date(rest, now.date()):
        when.day = dated[0]
        take(dated[1])
    if not when.repeat and when.day is None:
        for lead in _IN.finditer(rest):
            length = find_duration(rest[lead.end() :])
            if length is None or length[1][0] != 0:
                continue
            seconds, end = length[0], lead.end() + length[1][1]
            take((lead.start(), end))
            if seconds % 86400 == 0:  # "in drei Tagen": der Tag, nicht die Uhrzeit
                when.day = now.date() + timedelta(days=int(seconds // 86400))
            else:
                when.delta = seconds
                return when
            break
    # Tageszeit vor dem Tag: "morgen früh", "am Morgen"
    if found_m := _AM_MORGEN.search(rest):
        when.part = "morgen"
        if found_m.group().startswith("jeden") and not when.repeat:
            when.repeat = tuple(range(7))
        take(found_m.span())
    if when.day is None and not when.repeat:
        if found_d := _DAY_SHIFT.search(rest):
            shift = {"heute": 0, "morgen": 1, "ubermorgen": 2}[found_d["w"]]
            when.day = now.date() + timedelta(days=shift)
            take(found_d.span())
        elif found_w := _WEEKDAY.search(rest):
            ahead = (_weekday(found_w["d"]) - now.weekday()) % 7
            when.day = now.date() + timedelta(days=ahead or 7)
            when.part = _part_name(found_w["part"] or "")
            take(found_w.span())
    if when.day is None and not when.repeat and (found_e := _WEEKENDS.search(rest)):
        # "am Wochenende": der Samstag, am Sonntag selbst heute
        ahead = 0 if now.weekday() == 6 else 5 - now.weekday()
        when.day = now.date() + timedelta(days=ahead)
        take(found_e.span())
    if clock := _clock(rest):
        when.hour, when.minute, span, when.exact = clock
        take(span)
    if not when.part and (found_p := _PART_OF_DAY.search(rest)):
        when.part = _part_name(found_p["p"])
        if found_p.group().startswith("jeden") and not when.repeat:
            when.repeat = tuple(range(7))
        take(found_p.span())
    if when.part and when.hour is not None:
        when.hour = with_part(when.hour, when.part)
        when.exact = True
    return when


def _part_name(word: str) -> str:
    word = word.removesuffix("s")
    return "morgen" if word in ("fruh", "fruhmorgen", "morgen") else word


def with_part(hour: int, part: str) -> int:
    if part in ("nachmittag", "abend") and hour < 12:
        return hour + 12
    if part == "abend" and hour == 12:
        return 0
    if part == "nacht":
        return 0 if hour == 12 else hour + 12 if 8 <= hour < 12 else hour
    if part == "mittag" and 1 <= hour <= 3:
        return hour + 12
    return hour


# --- Nächster Zeitpunkt ---


def at(day: date, hour: int, minute: int, now: datetime) -> datetime:
    """Ortszeit an diesem Tag (Sommerzeit beachtet, weil `now` eine echte Zeitzone trägt)."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)


def next_repeat(days: tuple[int, ...], hour: int, minute: int, after: datetime) -> datetime:
    for ahead in range(8):
        day = after.date() + timedelta(days=ahead)
        moment = at(day, hour, minute, after)
        if day.weekday() in days and moment.timestamp() > after.timestamp():
            return moment
    raise ValueError("kein Wochentag")


def resolve(
    when: When, now: datetime, guess_evening: bool = False, night_hour: int = 21
) -> datetime | None:
    """Der gemeinte Zeitpunkt, None ohne Uhrzeit oder wenn er vorbei ist.

    `guess_evening`: "um 5" am Mittag meint 17 Uhr, nicht den nächsten Morgen."""
    if when.delta is not None:
        return datetime.fromtimestamp(now.timestamp() + when.delta, now.tzinfo)
    hour, minute = when.hour, when.minute
    if hour is None:
        if when.part:
            hour = _DEFAULT_HOUR.get(when.part, night_hour)
        elif when.day is not None and when.day > now.date():
            hour = 9
        else:
            return None
    if when.repeat:
        return next_repeat(when.repeat, hour, minute, now)
    if when.day is not None:
        day = when.day
        # "heute Nacht um 2" und "heute um Mitternacht" liegen schon im nächsten Tag.
        if day == now.date() and hour < 5 and at(day, hour, minute, now) <= now:
            day += timedelta(days=1)
        moment = at(day, hour, minute, now)
        if moment <= now and not when.exact and hour < 12:
            moment = at(day, hour + 12, minute, now)
        return moment if moment > now else None
    moment = at(now.date(), hour, minute, now)
    if moment > now:
        return moment
    if guess_evening and not when.exact and hour < 12:
        later = at(now.date(), hour + 12, minute, now)
        if later > now:
            return later
    return at(now.date() + timedelta(days=1), hour, minute, now)


# --- Sprechen ---


def say_time(moment: datetime) -> str:
    return f"{moment.hour}:{moment.minute:02d} Uhr" if moment.minute else f"{moment.hour} Uhr"


def say_day(moment: date, today: date) -> str:
    ahead = (moment - today).days
    if ahead in (0, 1, 2):
        return ("heute", "morgen", "übermorgen")[ahead]
    if 0 < ahead < 7:
        return f"am {DAY_NAMES[moment.weekday()]}"
    text = f"am {DAY_NAMES[moment.weekday()]}, dem {moment.day}. {MONTH_NAMES[moment.month - 1]}"
    # Das Jahr sagt man erst dazu, wenn der Tag sonst mit dem in diesem Jahr zu verwechseln wäre.
    near = moment.year == today.year or 0 < ahead < 300
    return text if near else f"{text} {moment.year}"


def say_moment(moment: datetime, now: datetime) -> str:
    return f"{say_day(moment.date(), now.date())} um {say_time(moment)}"


def say_repeat(days: tuple[int, ...]) -> str:
    if len(days) == 7:
        return "jeden Tag"
    if days == (0, 1, 2, 3, 4):
        return "von Montag bis Freitag"
    if days == (5, 6):
        return "jeden Samstag und Sonntag"
    return "jeden " + join([DAY_NAMES[d] for d in days])
