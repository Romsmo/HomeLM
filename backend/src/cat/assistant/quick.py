"""Kurze Auskünfte ohne Modell: Uhrzeit, Datum, Rechnen, Umrechnen, Zufall."""

import math
import random
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from cat.assistant import timeparse as tp
from cat.assistant.words import NUM, NUMBERS, flat, german, number

_rng = random.SystemRandom()

# --- Uhrzeit und Datum ---

_NOW = re.compile(
    r"^(?:wie spat(?: (?:ist|haben wir)(?: es)?)?|wie viel uhr(?: (?:ist|haben wir)(?: es)?)?|"
    r"wieviel uhr(?: (?:ist|haben wir)(?: es)?)?|(?:sag mir |nenn mir )?(?:die |aktuelle )*uhrzeit|"
    r"was ist die uhrzeit)(?: (?:jetzt|gerade|denn|eigentlich))*(?: in (?P<city>[\w .'-]+))?$"
)
_TODAY = re.compile(
    r"^(?:welche[rsn]? (?:wochentag|tag|datum) (?:ist|haben wir)(?: (?:denn|heute))*|"
    r"(?:welches datum|was) (?:ist|haben wir) (?:denn )?heute(?: fur ein(?:en)? (?:tag|datum))?|"
    r"(?:der )?wievielte[rn]? (?:ist|haben wir) (?:es )?heute|den wievielten haben wir(?: heute)?|"
    r"(?:das )?heutige datum)$"
)
_WEEK = re.compile(
    r"^(?:welche|in welcher|die wievielte) (?:kalenderwoche|kw)(?: (?:ist|haben|sind))?.*$"
)
_UNTIL = re.compile(
    r"^(?:wie ?viele|wie lange)(?: (?P<unit>tage|wochen))?(?: (?:sind|ist|dauert)(?: es)?)?"
    r"(?: (?:noch|denn))* bis (?:zu[mr]? |zum |an )?(?P<what>.+)$"
)
_WHICH_DAY = re.compile(
    r"^(?:welcher (?:wochentag|tag) (?:ist|war|wird)|was fur ein (?:wochentag|tag) (?:ist|war|wird)|"
    r"(?:an welchem tag|wann) (?:ist|sind|war|beginnt|fangt|kommt|wird))(?: (?:der|das|dieses jahr|nachstes jahr))? "
    r"(?P<what>.+)$"
)

CITIES = {
    "new york": "America/New_York", "washington": "America/New_York", "miami": "America/New_York",
    "boston": "America/New_York", "toronto": "America/Toronto", "chicago": "America/Chicago",
    "denver": "America/Denver", "los angeles": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles", "las vegas": "America/Los_Angeles",
    "seattle": "America/Los_Angeles", "vancouver": "America/Vancouver", "hawaii": "Pacific/Honolulu",
    "mexiko stadt": "America/Mexico_City", "sao paulo": "America/Sao_Paulo",
    "rio de janeiro": "America/Sao_Paulo", "buenos aires": "America/Argentina/Buenos_Aires",
    "london": "Europe/London", "england": "Europe/London", "dublin": "Europe/Dublin",
    "lissabon": "Europe/Lisbon", "portugal": "Europe/Lisbon", "madrid": "Europe/Madrid",
    "spanien": "Europe/Madrid", "mallorca": "Europe/Madrid", "teneriffa": "Atlantic/Canary",
    "paris": "Europe/Paris", "rom": "Europe/Rome", "italien": "Europe/Rome", "wien": "Europe/Vienna",
    "zurich": "Europe/Zurich", "berlin": "Europe/Berlin", "warschau": "Europe/Warsaw",
    "polen": "Europe/Warsaw", "prag": "Europe/Prague", "stockholm": "Europe/Stockholm",
    "helsinki": "Europe/Helsinki", "kiew": "Europe/Kyiv", "athen": "Europe/Athens",
    "griechenland": "Europe/Athens", "istanbul": "Europe/Istanbul", "turkei": "Europe/Istanbul",
    "moskau": "Europe/Moscow", "kairo": "Africa/Cairo", "kapstadt": "Africa/Johannesburg",
    "nairobi": "Africa/Nairobi", "dubai": "Asia/Dubai", "delhi": "Asia/Kolkata",
    "neu delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "indien": "Asia/Kolkata",
    "bangkok": "Asia/Bangkok", "thailand": "Asia/Bangkok", "bali": "Asia/Makassar",
    "singapur": "Asia/Singapore", "hongkong": "Asia/Hong_Kong", "peking": "Asia/Shanghai",
    "shanghai": "Asia/Shanghai", "china": "Asia/Shanghai", "seoul": "Asia/Seoul",
    "tokio": "Asia/Tokyo", "japan": "Asia/Tokyo", "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne", "auckland": "Pacific/Auckland",
    "neuseeland": "Pacific/Auckland",
}  # fmt: skip


def _easter(year: int) -> date:
    """Ostersonntag (Gregorianischer Kalender, Verfahren von Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return date(year, f // 31, f % 31 + 1)


def _advent(year: int, nth: int) -> date:
    christmas = date(year, 12, 25)
    fourth = christmas - timedelta(days=christmas.weekday() + 1)
    return fourth - timedelta(weeks=4 - nth)


_FIXED = {
    "weihnachten": (12, 24), "heiligabend": (12, 24), "heilig abend": (12, 24),
    "heiligabend dieses jahr": (12, 24), "silvester": (12, 31), "neujahr": (1, 1),
    "nikolaus": (12, 6), "halloween": (10, 31), "valentinstag": (2, 14),
    "tag der arbeit": (5, 1), "tag der deutschen einheit": (10, 3), "allerheiligen": (11, 1),
    "heilige drei konige": (1, 6), "martinstag": (11, 11), "reformationstag": (10, 31),
}  # fmt: skip
_BY_EASTER = {
    "rosenmontag": -48, "aschermittwoch": -46, "karfreitag": -2, "ostern": 0, "ostersonntag": 0,
    "ostermontag": 1, "christi himmelfahrt": 39, "himmelfahrt": 39, "vatertag": 39,
    "pfingsten": 49, "pfingstsonntag": 49, "pfingstmontag": 50, "fronleichnam": 60,
}  # fmt: skip
_BY_ADVENT = {"erster advent": 1, "ersten advent": 1, "1. advent": 1, "vierter advent": 4,
              "vierten advent": 4}  # fmt: skip


# Beginn der Jahreszeiten nach Meeus, Kapitel 27 (auf etwa eine Viertelstunde genau)
_SEASONS = {
    "fruhling": (2451623.80984, 365242.37404, 0.05169),
    "fruhjahr": (2451623.80984, 365242.37404, 0.05169),
    "sommer": (2451716.56767, 365241.62603, 0.00325),
    "herbst": (2451810.21715, 365242.01767, -0.11575),
    "winter": (2451900.05952, 365242.74049, -0.06223),
}
_EPOCH = 2440587.5  # 1970-01-01 als julianisches Datum


def _season(name: str, year: int) -> date:
    base, per_millennium, square = _SEASONS[name]
    y = (year - 2000) / 1000
    julian = base + per_millennium * y + square * y * y
    moment = datetime.fromtimestamp((julian - _EPOCH) * 86400, ZoneInfo("Europe/Berlin"))
    return moment.date()


def named_day(name: str, today: date) -> date | None:
    """Der nächste Feiertag dieses Namens oder ein Datum."""
    name = re.sub(r"\s+(?:dieses jahr|in diesem jahr)$", "", name.strip())
    for year in (today.year, today.year + 1):
        found: date | None = None
        if name in _FIXED:
            found = date(year, *_FIXED[name])
        elif name in _BY_EASTER:
            found = _easter(year) + timedelta(days=_BY_EASTER[name])
        elif name in _SEASONS:
            found = _season(name, year)
        elif name in _BY_ADVENT:
            found = _advent(year, _BY_ADVENT[name])
        elif name == "muttertag":
            first = date(year, 5, 1)
            found = first + timedelta(days=(6 - first.weekday()) % 7 + 7)
        if found and found >= today:
            return found
    return None


def _long_day(day: date) -> str:
    return (
        f"{tp.DAY_NAMES[day.weekday()]}, der {day.day}. {tp.MONTH_NAMES[day.month - 1]} {day.year}"
    )


def about_time(plain: str, text: str, now: datetime) -> str | None:
    if found := _NOW.match(plain):
        if not found["city"]:
            return f"Es ist {now.hour}:{now.minute:02d} Uhr."
        city = re.sub(r"^(?:der|den|die)\s+", "", found["city"].strip())
        zone = CITIES.get(city)
        if zone is None:
            return None  # das Modell kennt vielleicht die Zeitzone
        there = now.astimezone(ZoneInfo(zone))
        shown = text[found.start("city") : found.end("city")].strip()
        day = "" if there.date() == now.date() else f" ({tp.DAY_NAMES[there.weekday()]})"
        return f"In {shown} ist es {there.hour}:{there.minute:02d} Uhr{day}."
    if _TODAY.match(plain):
        return f"Heute ist {_long_day(now.date())}."
    if _WEEK.match(plain):
        return f"Wir haben Kalenderwoche {now.isocalendar().week}."
    if found := _UNTIL.match(plain):
        return _until(found["what"], text[found.start("what") :], now)
    if found := _WHICH_DAY.match(plain):
        what = re.sub(r" an$", "", found["what"].strip())
        exact = tp.find_date(what, now.date())
        day_of = named_day(what, now.date()) or (exact[0] if exact else None)
        if day_of is None or (exact and tp.cut(what, [exact[1]]).strip()):
            return None
        shown = text[found.start("what") : found.start("what") + len(what)].strip()
        if what in _SEASONS:
            return f"Der {shown} beginnt am {_long_day(day_of)}.".replace(", der", ", dem")
        if exact:
            return f"Der {shown.removeprefix('der ')} ist ein {tp.DAY_NAMES[day_of.weekday()]}."
        return f"{shown[:1].upper()}{shown[1:]} ist am {_long_day(day_of)}.".replace(
            ", der", ", dem"
        )
    return None


def _until(what: str, shown: str, now: datetime) -> str | None:
    when = tp.parse_when(what, now)
    day = named_day(what, now.date())
    if day is None:
        if tp.cut(what, when.spans).strip():
            return None
        if when.hour is not None and when.day is None:
            moment = tp.resolve(when, now)
            assert moment is not None
            left = tp.say_duration((moment - now).total_seconds() // 60 * 60)
            return f"Bis {tp.say_time(moment)} sind es noch {left}."
        day = when.day
    if day is None:
        return None
    days = (day - now.date()).days
    if days <= 0:
        return "Das ist heute."
    amount = "ist es noch 1 Tag" if days == 1 else f"sind es noch {days} Tage"
    lead = "zum " if re.match(r"\d", shown.strip()) else ""
    return f"Bis {lead}{re.sub(r'^(?:zum|dem|den) ', '', shown.strip())} {amount}."


# --- Rechnen ---

_ASK = r"(?:was (?:ist|sind|ergibt|macht|gibt)|wie ?viel (?:ist|sind|macht|ergibt|gibt)|rechne(?: mir)?(?: mal)?|berechne|was kommt raus bei)"
_CALC = re.compile(rf"^(?:{_ASK} )?(?P<x>.+?)(?: aus)?$")
_SPOKEN = [
    (re.compile(r"\bhoch\b"), " ^ "),
    (re.compile(r"\b(?:mal|multipliziert mit)\b|×"), " * "),
    (re.compile(r"\b(?:geteilt durch|dividiert durch|durch)\b|÷"), " / "),
    (re.compile(r"\b(?:plus|und)\b"), " + "),
    (re.compile(r"\bminus\b"), " - "),
    (re.compile(r"(?<=\d)\s*x\s*(?=\d)"), " * "),
]
_PERCENT = re.compile(rf"^(?P<a>{NUM}) (?:prozent|%) (?:von|aus) (?P<b>{NUM})(?P<euro> euro)?$")
_ROOT = re.compile(rf"^(?:die )?(?:quadrat)?wurzel (?:aus|von) (?P<a>{NUM})$")
_TOKEN = re.compile(rf"\s*(?:(?P<n>{NUM})|(?P<op>[-+*/^()]))")
_THOUSANDS = re.compile(r"(?<=\d)\.(?=\d{3}(?!\d))")


class _Math(ValueError):
    pass


def _tokens(text: str) -> list[float | str]:
    out: list[float | str] = []
    pos = 0
    while pos < len(text.rstrip()):
        found = _TOKEN.match(text, pos)
        if not found:
            raise _Math
        out.append(number(found["n"]) if found["n"] else found["op"])
        pos = found.end()
    return out


def evaluate(text: str) -> float:
    """Punkt vor Strich, Klammern, Potenz. Kein eval: nur Zahlen und Rechenzeichen."""
    tokens = _tokens(text)
    pos = 0

    def peek() -> float | str | None:
        return tokens[pos] if pos < len(tokens) else None

    def atom() -> float:
        nonlocal pos
        token = peek()
        pos += 1
        if token == "-":
            return -atom()
        if token == "(":
            value = sums()
            if peek() != ")":
                raise _Math
            pos += 1
            return value
        if not isinstance(token, float):
            raise _Math
        return token

    def power() -> float:
        nonlocal pos
        base = atom()
        if peek() == "^":
            pos += 1
            exponent = power()
            if abs(exponent) > 1000 or abs(base) > 1e6:
                raise _Math
            return float(base**exponent)
        return base

    def products() -> float:
        nonlocal pos
        value = power()
        while peek() in ("*", "/"):
            op = tokens[pos]
            pos += 1
            other = power()
            value = value * other if op == "*" else value / other
        return value

    def sums() -> float:
        nonlocal pos
        value = products()
        while peek() in ("+", "-"):
            op = tokens[pos]
            pos += 1
            other = products()
            value = value + other if op == "+" else value - other
        return value

    result = sums()
    if pos != len(tokens) or isinstance(result, complex) or not math.isfinite(result):
        raise _Math
    return result


def _result(value: float) -> str:
    if abs(value) >= 1e15 or (value and abs(value) < 1e-4):
        return f"{value:.4g}".replace(".", ",")
    rounded = round(value, 4)
    whole = f"{abs(int(rounded)):,}".replace(",", ".") if abs(rounded) >= 10000 else None
    if whole and rounded == int(rounded):
        return f"{'-' if rounded < 0 else ''}{whole}"
    return german(rounded, 4)


def calculate(plain: str) -> str | None:
    text = _THOUSANDS.sub("", plain)
    lead = re.match(rf"^{_ASK} ", text)
    body = text[lead.end() :] if lead else text
    if found := _PERCENT.match(body):
        value = _result(number(found["a"]) * number(found["b"]) / 100)
        return f"Das sind {value}{' Euro' if found['euro'] else ''}."
    if found := _ROOT.match(body):
        return f"Die Wurzel ist {_result(math.sqrt(number(found['a'])))}."
    found_calc = _CALC.match(body)
    if not found_calc:
        return None
    body = found_calc["x"]
    spoken = body
    for pattern, sign in _SPOKEN:
        spoken = pattern.sub(sign, spoken)
    if not lead and re.search(r"\d[-/]\d", spoken):
        return None  # eher ein Datum oder eine Telefonnummer
    if not re.search(r"[*/^+-]", spoken) or not (lead or re.match(rf"^[-(\s]*{NUM}", spoken)):
        return None
    try:
        return f"Das ist {_result(evaluate(spoken))}."
    except ZeroDivisionError:
        return "Durch null kann man nicht teilen."
    except (_Math, OverflowError, KeyError):
        return None


# --- Umrechnen: Name -> (Art, Faktor zur Grundeinheit, Mehrzahl) ---

_U: dict[str, tuple[str, float, str]] = {}


def _unit(kind: str, factor: float, shown: str, *names: str) -> None:
    for name in names:
        _U[name] = (kind, factor, shown)


_unit("l", 0.001, "Millimeter", "millimeter", "millimetern", "mm")
_unit("l", 0.01, "Zentimeter", "zentimeter", "zentimetern", "cm")
_unit("l", 1, "Meter", "meter", "metern", "m")
_unit("l", 1000, "Kilometer", "kilometer", "kilometern", "km")
_unit("l", 0.0254, "Zoll", "zoll", "inch", "inches")
_unit("l", 0.3048, "Fuß", "fus", "fuss", "feet")
_unit("l", 0.9144, "Yards", "yard", "yards")
_unit("l", 1609.344, "Meilen", "meile", "meilen")
_unit("l", 1852, "Seemeilen", "seemeile", "seemeilen")
_unit("g", 0.001, "Milligramm", "milligramm", "mg")
_unit("g", 1, "Gramm", "gramm", "g")
_unit("g", 1000, "Kilogramm", "kilogramm", "kilo", "kilos", "kg")
_unit("g", 500, "Pfund", "pfund")
_unit("g", 1e6, "Tonnen", "tonne", "tonnen")
_unit("g", 28.349523125, "Unzen", "unze", "unzen")
_unit("v", 1, "Milliliter", "milliliter", "millilitern", "ml")
_unit("v", 10, "Zentiliter", "zentiliter", "cl")
_unit("v", 1000, "Liter", "liter", "litern", "l")
_unit("v", 15, "Esslöffel", "essloffel", "el")
_unit("v", 5, "Teelöffel", "teeloffel", "tl")
_unit("v", 240, "Tassen", "cup", "cups", "tasse", "tassen")
_unit("v", 3785.411784, "Gallonen", "gallone", "gallonen")
_unit("a", 1, "Quadratmeter", "quadratmeter", "quadratmetern")
_unit("a", 10000, "Hektar", "hektar")
_unit("a", 1e6, "Quadratkilometer", "quadratkilometer")
_unit("s", 1, "Kilometer pro Stunde", "kilometer pro stunde", "km/h", "stundenkilometer", "kmh")
_unit("s", 3.6, "Meter pro Sekunde", "meter pro sekunde", "m/s")
_unit("s", 1.609344, "Meilen pro Stunde", "meilen pro stunde", "mph")
_unit("s", 1.852, "Knoten", "knoten")
_unit("t", 1, "Sekunden", "sekunde", "sekunden")
_unit("t", 60, "Minuten", "minute", "minuten")
_unit("t", 3600, "Stunden", "stunde", "stunden")
_unit("t", 86400, "Tage", "tag", "tage", "tagen")
_unit("t", 604800, "Wochen", "woche", "wochen")
_unit("temp", 0, "Grad Celsius", "grad celsius", "celsius", "°c")
_unit("temp", 1, "Grad Fahrenheit", "grad fahrenheit", "fahrenheit", "°f")
_unit("temp", 2, "Kelvin", "kelvin")
_UN = "|".join(re.escape(u) for u in sorted(_U, key=len, reverse=True))
_CONVERT = (
    re.compile(
        rf"^(?:{_ASK} |rechne |wandle )?(?P<n>{NUM}) ?(?P<a>{_UN}) (?:in|zu|nach) (?P<b>{_UN})"
        r"(?: um| umrechnen)?$"
    ),
    re.compile(
        rf"^wie ?viele? (?P<b>{_UN}) (?:sind|ist|hat|haben|entsprechen|entspricht) (?P<n>{NUM}) ?"
        rf"(?P<a>{_UN})$"
    ),
)


_SINGULAR = {
    "Tage": "Tag", "Stunden": "Stunde", "Minuten": "Minute", "Sekunden": "Sekunde",
    "Wochen": "Woche", "Meilen": "Meile", "Tonnen": "Tonne", "Unzen": "Unze",
}  # fmt: skip


def convert(plain: str) -> str | None:
    for pattern in _CONVERT:
        found = pattern.match(plain)
        if not found:
            continue
        value = number(found["n"].replace(".", "") if _THOUSANDS.search(found["n"]) else found["n"])
        kind_a, fa, shown_a = _U[found["a"]]
        kind_b, fb, shown_b = _U[found["b"]]
        if kind_a != kind_b:
            return f"{shown_a} lassen sich nicht in {shown_b} umrechnen."
        if kind_a == "temp":
            celsius = [value, (value - 32) / 1.8, value - 273.15][int(fa)]
            result = [celsius, celsius * 1.8 + 32, celsius + 273.15][int(fb)]
            digits = 1
        else:
            result = value * fa / fb
            digits = 2 if result >= 1 else 4
        rounded = round(result, digits)
        exact = math.isclose(rounded, result, rel_tol=1e-9)
        if value == 1:
            shown_a = _SINGULAR.get(shown_a, shown_a)
        return (
            f"{_result(value)} {shown_a} sind {'' if exact else 'ungefähr '}"
            f"{_result(rounded)} {shown_b}."
        )
    return None


# --- Zufall ---

_COIN = re.compile(
    r"^(?:wirf|werfe?|wurfe?l?)\s+(?:mal\s+)?(?:eine\s+)?munze$|^(?:munze werfen|munzwurf|kopf oder zahl)$"
)
_DICE = re.compile(
    rf"^(?:(?:wirf|werfe?|rolle?)\s+(?:mal\s+)?(?P<n>{NUM}|die|den)\s+wurfel|"
    rf"wurfeln?e?(?:\s+(?:mal|bitte|fur mich|(?P<m>{NUM})\s?mal))*)$"
)
_RANDOM = re.compile(
    rf"^(?:(?:nenn|nenne|sag|sage|gib|wahle?|zieh)\s+(?:mir\s+)?)?(?:eine\s+)?(?:zufallszahl|zufallige "
    rf"zahl|zahl)\s+(?:zwischen|von)\s+(?P<a>{NUM})\s+(?:und|bis)\s+(?P<b>{NUM})$"
)


def chance(plain: str) -> str | None:
    if _COIN.match(plain):
        return _rng.choice(("Kopf.", "Zahl."))
    if found := _DICE.match(plain):
        word = found["n"] or found["m"] or "ein"
        n = 1 if word in ("die", "den") else int(number(word))
        if not 1 <= n <= 20:
            return "Mehr als 20 Würfel habe ich nicht."
        rolls = [_rng.randint(1, 6) for _ in range(n)]
        if n == 1:
            return f"Eine {rolls[0]}."
        return f"{', '.join(map(str, rolls))}. Zusammen {sum(rolls)}."
    if found := _RANDOM.match(plain):
        low, high = sorted((int(number(found["a"])), int(number(found["b"]))))
        return f"{_rng.randint(low, high)}."
    return None


def answer(text: str, now: datetime) -> str | None:
    """Antwort auf eine kurze Auskunft, sonst None. `text` ohne Anrede und Satzzeichen."""
    plain = " ".join(flat(text).split())
    if len(plain) > 120 or len(plain) != len(text):
        return None
    if reply := about_time(plain, text, now):
        return reply
    if not re.search(r"\d", plain) and not set(re.split(r"[\s-]+", plain)) & NUMBERS.keys():
        return chance(plain)
    return convert(plain) or chance(plain) or calculate(plain)
