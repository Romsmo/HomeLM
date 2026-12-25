"""Kleine Auskünfte, die man ausrechnen kann: Feiertage, Mond, Primzahl, Zufall, Buchstabieren.

Ergänzt `assistant/quick.py` (Uhrzeit, Rechnen, Umrechnen). Nur Text rein, Text raus.
"""

import calendar
import math
import random
import re
from datetime import UTC, date, datetime, timedelta

from cat.assistant import quick
from cat.assistant import timeparse as tp
from cat.assistant.words import NUM, NUMBERS, flat, join, number, tidy

_rng = random.SystemRandom()

# --- Datum ---

_DAY_WORD = re.compile(
    r"^(?:datum|tag|wochentag)$|^(?:welcher (?:tag|wochentag)|welches datum|was fur ein (?:tag|datum)|"
    r"der wievielte|den wievielten)"
    r"(?: (?:war|ist|haben wir|hatten wir|wird))? (?P<rel>gestern|vorgestern|morgen|ubermorgen)$"
)
_REL = {"gestern": -1, "vorgestern": -2, "morgen": 1, "ubermorgen": 2}
_YEAR = re.compile(
    r"^(?:welches jahr|was fur ein jahr) (?:haben wir|ist)(?: (?:es|gerade|heute))*$"
)
_MONTH = re.compile(
    r"^(?:welchen|welcher|was fur ein(?:en)?) monat (?:haben wir|ist)(?: (?:es|gerade))*$"
)
_LEAP = re.compile(r"^ist (?:(?P<y>\d{4})|(?:dieses jahr|heuer)) ein schaltjahr$")
_HOLIDAY = re.compile(
    r"^(?:wann ist|was ist|welcher ist|wie heist) (?:der )?nachste(?:r)? feiertag$|"
    r"^nachster feiertag$|^wann (?:ist|haben wir)(?: (?:das|den))? nachste(?:n|s)?(?: mal)? (?:frei|feiertag)$"
)
_CLOCK_CHANGE = re.compile(
    r"^wann (?:(?:ist|kommt) (?:die )?(?:nachste )?(?:zeitumstellung|sommerzeit|winterzeit)|"
    r"(?:wird|werden|stellen wir) (?:die )?(?:uhr|uhren|zeit)(?: (?:wieder|das nachste mal))*"
    r"(?: (?:um)?gestellt| um| vor| zuruck)?)$"
)
_MOON = re.compile(
    r"^wann (?:ist|haben wir)(?: (?:der|wieder|das nachste mal|nachste[rn]?))* (?P<m>vollmond|neumond)$|"
    r"^(?:nachster )?(?P<m2>vollmond|neumond)$"
)
_PHASE = re.compile(
    r"^(?:welche mondphase (?:haben wir|ist)|wie (?:steht|ist) der mond|(?:ist|haben wir) (?:heute )?vollmond|"
    r"mondphase)(?: (?:heute|gerade|jetzt))*$"
)

# Bundesweite Feiertage: Name -> (Monat, Tag) oder Abstand zu Ostern
_FIXED = {
    "Neujahr": (1, 1), "der Tag der Arbeit": (5, 1), "der Tag der Deutschen Einheit": (10, 3),
    "der erste Weihnachtstag": (12, 25), "der zweite Weihnachtstag": (12, 26),
}  # fmt: skip
_MOVING = {
    "Karfreitag": "karfreitag", "Ostermontag": "ostermontag",
    "Christi Himmelfahrt": "christi himmelfahrt", "Pfingstmontag": "pfingstmontag",
}  # fmt: skip


def next_holiday(today: date) -> tuple[str, date]:
    """Der nächste bundesweite Feiertag, heute zählt mit."""
    rows = [
        (name, date(year, *day))
        for name, day in _FIXED.items()
        for year in (today.year, today.year + 1)
    ]
    for name, key in _MOVING.items():
        found = quick.named_day(key, today)
        if found:
            rows.append((name, found))
    return min((r for r in rows if r[1] >= today), key=lambda r: r[1])


def next_clock_change(today: date) -> date:
    """Letzter Sonntag im März oder Oktober."""
    for year in (today.year, today.year + 1):
        for month in (3, 10):
            last = date(year, month, 31)
            day = last - timedelta(days=(last.weekday() + 1) % 7)
            if day >= today:
                return day
    raise AssertionError


def moon(after: datetime, full: bool = True) -> datetime:
    """Der nächste Vollmond oder Neumond, nach Meeus (Astronomical Algorithms, Kap. 49) mit den
    größten Störungsgliedern. Auf einige Minuten genau, das reicht für den Kalendertag."""
    offset = 0.5 if full else 0.0
    k = (
        math.floor((after.year + (after.timetuple().tm_yday / 365.25) - 2000) * 12.3685)
        - 1
        + offset
    )
    while True:
        t = k / 1236.85
        jde = 2451550.09766 + 29.530588861 * k + 0.00015437 * t * t
        sun = math.radians(2.5534 + 29.1053567 * k)
        moon_m = math.radians(201.5643 + 385.81693528 * k)
        node = math.radians(160.7108 + 390.67050284 * k)
        e = 1 - 0.002516 * t
        first = (-0.40614, 0.17302 * e) if full else (-0.40720, 0.17241 * e)
        jde += (
            first[0] * math.sin(moon_m)
            + first[1] * math.sin(sun)
            + 0.0161 * math.sin(2 * moon_m)
            + 0.0104 * math.sin(2 * node)
            + 0.0074 * e * math.sin(moon_m - sun)
            - 0.0051 * e * math.sin(moon_m + sun)
            + 0.0021 * e * e * math.sin(2 * sun)
        )
        # 2440587.5: Julianisches Datum des 1.1.1970. Terrestrische Zeit geht rund 70 s vor.
        moment = datetime.fromtimestamp((jde - 2440587.5) * 86400 - 70, UTC)
        if moment >= after.astimezone(UTC):
            return moment.astimezone(after.tzinfo)
        k += 1


def _on(day: date, today: date) -> str:
    left = (day - today).days
    when = {0: "heute", 1: "morgen", 2: "übermorgen"}.get(left)
    if when:
        return when
    return f"am {tp.DAY_NAMES[day.weekday()]}, dem {day.day}. {tp.MONTH_NAMES[day.month - 1]}"


def about_dates(plain: str, now: datetime) -> str | None:
    today = now.date()
    if found := _DAY_WORD.match(plain):
        rel = found["rel"]
        day = today + timedelta(days=_REL.get(rel or "", 0))
        verb = "war" if day < today else "ist"
        lead = {"ubermorgen": "Übermorgen"}.get(rel or "", (rel or "heute").capitalize())
        return (
            f"{lead} {verb} {tp.DAY_NAMES[day.weekday()]}, der {day.day}. "
            f"{tp.MONTH_NAMES[day.month - 1]} {day.year}."
        )
    if _YEAR.match(plain):
        return f"Wir haben das Jahr {now.year}."
    if _MONTH.match(plain):
        return f"Wir haben {tp.MONTH_NAMES[now.month - 1]}."
    if found := _LEAP.match(plain):
        year = int(found["y"] or now.year)
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return f"{'Ja' if leap else 'Nein'}, {year} {'ist' if leap else 'ist kein'}{' ein' if leap else ''} Schaltjahr."
    if _HOLIDAY.match(plain):
        name, day = next_holiday(today)
        return f"Der nächste bundesweite Feiertag ist {name}, {_on(day, today)}."
    if _CLOCK_CHANGE.match(plain):
        day = next_clock_change(today)
        spring = day.month == 3
        return (
            f"Die Uhr wird {_on(day, today)} umgestellt, eine Stunde "
            f"{'vor auf Sommerzeit' if spring else 'zurück auf Winterzeit'}."
        )
    if found := _MOON.match(plain):
        full = (found["m"] or found["m2"]) == "vollmond"
        day = moon(now.replace(hour=0, minute=0, second=0, microsecond=0), full).date()
        return f"{'Vollmond' if full else 'Neumond'} ist {_on(day, today)}."
    if _PHASE.match(plain):
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        full_at, new_at = moon(midnight, True), moon(midnight, False)
        shape = "Der Mond nimmt zu" if full_at < new_at else "Der Mond nimmt ab"
        next_name, next_at = ("Vollmond", full_at) if full_at < new_at else ("Neumond", new_at)
        if next_at.date() == today:
            return f"Heute ist {next_name}."
        return f"{shape}. {next_name} ist {_on(next_at.date(), today)}."
    return None


# --- Zahlen ---

_PRIME = re.compile(r"^ist (?:die )?(?:zahl )?(?P<n>\d+) (?:eine )?primzahl$")
_PART = re.compile(
    rf"^(?:was ist |wie ?viel ist )?(?:die |das |ein |eine )?(?P<p>halfte|doppelte|dreifache|halbe|drittel|"
    rf"viertel|zehntel|quadrat|achtel|funftel) (?:von|aus) (?P<n>{NUM})$"
)
_PARTS = {
    "halfte": 1 / 2, "halbe": 1 / 2, "doppelte": 2, "dreifache": 3, "drittel": 1 / 3,
    "viertel": 1 / 4, "funftel": 1 / 5, "achtel": 1 / 8, "zehntel": 1 / 10,
}  # fmt: skip
_ONE_OF = re.compile(
    r"^(?:entscheide?(?: dich| du)?|wahle?|such(?:e)?(?: dir)?(?: eins)? aus|was ist besser|was soll ich nehmen|hilf mir(?: bei der entscheidung| entscheiden)?)"
    r"[\s:,]*(?:fur mich )?(?:zwischen |aus )?(?P<x>.+)$"
)
_YES_NO = re.compile(
    r"^(?:sag )?(?:ja )?oder nein$|^(?:soll ich|entscheide(?: du)?(?: fur mich)?)$"
)
_CARD = re.compile(
    r"^(?:zieh(?:e)?|nimm|wahle?|gib mir|zeig mir) (?:mir )?(?:eine |irgendeine )(?:zufallige )?"
    r"(?:spiel)?karte(?: ziehen)?$|^karte ziehen$"
)
_NUMBER = re.compile(
    r"^(?:(?:nenn|nenne|sag|sage|gib|wahle?|denk dir) (?:mir )?)?(?:eine |irgendeine )?"
    r"(?:zufallszahl|zufallige zahl|zahl)(?: aus)?$"
)
_DICE = re.compile(
    rf"^(?:(?:wirf|werfe?|rolle?|wurfle?|wurfel) (?:mal )?)?(?:(?P<n>{NUM}|einen|den) )?"
    rf"(?:(?P<s>\d+|{'|'.join(sorted((w for w in NUMBERS if len(w) > 2), key=len, reverse=True))})[ -]?seitigen? wurfeln?|"
    rf"wurfeln? mit (?P<s2>{NUM}) seiten|w(?P<s3>\d+))$"
)
_SPELL = re.compile(
    r"^(?:buchstabier(?:e|en|st du)?|wie (?:schreibt|buchstabiert) man)(?: mir)?(?: das wort)? "
    r"(?P<w>[^\s]+(?: [^\s]+)?)(?: geschrieben)?$|^wie wird (?:das wort )?(?P<w2>[^\s]+) geschrieben$"
)
_SUITS = ("Kreuz", "Pik", "Herz", "Karo")
_RANKS = ("Sieben", "Acht", "Neun", "Zehn", "Bube", "Dame", "König", "Ass")


_BASES = {"binar": 2, "dual": 2, "oktal": 8, "hexadezimal": 16, "hex": 16, "dezimal": 10}
_BASE = r"(?:im |in |ins |als |auf )?(?:die |das )?(?P<{}>binar|dual|oktal|hexadezimal|hex|dezimal)(?:zahl|system|e|e zahl)?"
_CONVERT = re.compile(
    r"^(?:was ist|wie viel ist|wie lautet|rechne|wandle|konvertiere|ubersetze) (?:die (?:zahl )?)?(?P<n>[0-9a-f]+)"
    rf"(?: {_BASE.format('a')})? (?:in |nach |als |ins |zu )?{_BASE.format('b')}(?: um)?$"
)


def about_bases(plain: str) -> str | None:
    """ "Was ist 42 in binär?", "Was ist ff hexadezimal in dezimal?"."""
    found = _CONVERT.match(plain)
    if found is None:
        return None
    source, target = _BASES[found["a"] or "dezimal"], _BASES[found["b"]]
    try:
        value = int(found["n"], source)
    except ValueError:
        return f"{found['n'].upper()} ist dort keine gültige Zahl."
    if value > 2**32:
        return "Die Zahl ist mir zu groß."
    digits = {2: f"{value:b}", 8: f"{value:o}", 10: str(value), 16: f"{value:X}"}[target]
    return f"Das ist {digits}."


def about_numbers(plain: str, text: str) -> str | None:
    if told := about_bases(plain):
        return told
    if found := _PRIME.match(plain):
        n = int(found["n"])
        if n > 10**12:
            return "Die Zahl ist mir zu groß."
        if n < 2:
            return f"Nein, {n} ist keine Primzahl."
        for d in range(2, math.isqrt(n) + 1):
            if n % d == 0:
                return f"Nein, {n} ist durch {d} teilbar."
        return f"Ja, {n} ist eine Primzahl."
    if found := _PART.match(plain):
        value = number(found["n"])
        value = value * value if found["p"] == "quadrat" else value * _PARTS[found["p"]]
        return f"Das ist {quick._result(value)}."
    if found := _DICE.match(plain):
        sides = int(number(found["s"] or found["s2"] or found["s3"]))
        many = found["n"]
        n = 1 if many in (None, "einen", "den") else int(number(many))
        if not 2 <= sides <= 1000 or not 1 <= n <= 20:
            return "So einen Würfel habe ich nicht."
        rolls = [_rng.randint(1, sides) for _ in range(n)]
        return f"{join([str(r) for r in rolls])}." + (f" Zusammen {sum(rolls)}." if n > 1 else "")
    if _CARD.match(plain):
        return f"{_rng.choice(_SUITS)} {_rng.choice(_RANKS)}."
    if _NUMBER.match(plain):
        return f"{_rng.randint(1, 100)}."
    if _YES_NO.match(plain):
        return _rng.choice(("Ja.", "Nein.", "Ich sage ja.", "Lieber nicht."))
    if found := _ONE_OF.match(plain):
        raw = text[found.start("x") : found.end("x")]
        options = [tidy(p) for p in re.split(r"\s*,\s*|\s+(?:und|oder)\s+", raw) if tidy(p)]
        if 2 <= len(options) <= 10 and all(len(o.split()) <= 4 for o in options):
            return _rng.choice(("Ich nehme {}.", "{}.", "Ganz klar: {}.")).format(
                _rng.choice(options)
            )
        return None
    if found := _SPELL.match(plain):
        group = "w" if found["w"] else "w2"
        word = tidy(text[found.start(group) : found.end(group)])
        letters = [c.upper() if c != "ß" else "scharfes S" for c in word if not c.isspace()]
        if 1 < len(letters) <= 40:
            return f"{word}: {', '.join(letters)}."
    return None


_DATE_OF = re.compile(r"^welches datum ist (?P<d>.+)$")
_DAYS_IN = re.compile(rf"^wie viele tage hat (?:der (?:monat )?)?(?P<m>{'|'.join(tp.MONTHS)})$")


def _days_in(plain: str, now: datetime) -> str | None:
    found = _DAYS_IN.match(plain)
    if found is None:
        return None
    month = tp.MONTHS.index(found["m"]) + 1
    if month == 2:
        return "Der Februar hat 28 Tage, im Schaltjahr 29."
    return f"Der {tp.MONTH_NAMES[month - 1]} hat {calendar.monthrange(now.year, month)[1]} Tage."


def answer(text: str, now: datetime) -> str | None:
    """`text` ohne Anrede und Satzzeichen am Ende."""
    text = " ".join(text.split())
    plain = flat(text)
    if len(plain) > 160 or len(plain) != len(text):
        return None
    if (asked := _DATE_OF.match(plain)) and (day := tp.find_date(asked["d"], now.date())):
        moment = day[0]
        return (
            f"{tp.DAY_NAMES[moment.weekday()]} ist der {moment.day}. "
            f"{tp.MONTH_NAMES[moment.month - 1]}."
        )
    return _days_in(plain, now) or about_dates(plain, now) or about_numbers(plain, text)
