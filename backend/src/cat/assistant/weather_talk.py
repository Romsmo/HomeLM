"""Wetterfragen ohne Modell beantworten, aus den Daten des Wetter-Plugins (Open-Meteo)."""

import re
from datetime import date, datetime, timedelta
from typing import Any

from cat.assistant import timeparse as tp
from cat.assistant.words import flat, join
from cat.plugins.weather.wmo import wmo_label

_ASKS = re.compile(
    r"^(?:wie (?:ist|wird|sieht)\b.*\bwetter|(?:was (?:macht|sagt)|zeig|sag|nenn|gib)\b.*\bwetter|"
    r"wetter\b|wetterbericht|wettervorhersage|(?:regnet|schneit|gewittert) es\b|"
    r"(?:gibt|kommt) es\b.*\b(?:regen|schnee|gewitter)|kommt\b.*\b(?:regen|schnee|gewitter)|"
    r"(?:wird|soll|kann) es\b.*\b(?:regnen|schneien|gewittern|warm|kalt|heis|frieren|sonnig)|"
    r"(?:brauche|brauch|benotige) (?:ich|man|wir)\b.*\b(?:schirm|regenschirm|regenjacke|jacke)|"
    r"wie (?:warm|kalt|heis) wird es\b|wie (?:windig|sturmisch|feucht) (?:ist|wird) es\b|"
    r"(?:wie (?:stark|schnell) ist|weht|geht) (?:der |ein )?(?:starker )?wind\b|wie (?:hoch )?ist die luftfeuchtigkeit\b|"
    r"(?:bleibt|ist) es\b.*\btrocken\b|(?:gibt|haben wir|kommt)\b.*\bfrost\b|friert es\b|"
    r"wann (?:regnet|schneit) es\b|wann (?:hort|kommt)\b.*\b(?:regen|regnen|schnee|schneien)\b|"
    r"ist (?:heute |morgen )?(?:regen|schnee) (?:angesagt|gemeldet|vorhergesagt)\b|"
    r"wann (?:geht|ist)\b.*\b(?:sonne|sonnenaufgang|sonnenuntergang))"
)
# Diese Wörter dürfen neben Wetter und Zeitangabe stehen. Alles andere ("in Hamburg", "auf dem
# Mars", "damit die Markise ...") beantwortet das Modell.
_KNOWN = frozenset(
    """wie ist wird sieht das wetter was macht zeig sag nenn gib mir uns wetterbericht
    wettervorhersage regnet schneit gewittert es gibt kommt regen schnee gewitter soll kann regnen
    schneien gewittern warm kalt heis frieren sonnig brauche brauch benotige ich man wir einen eine
    ein schirm regenschirm regenjacke jacke wann geht sonne die der auf unter sonnenaufgang
    sonnenuntergang noch denn draussen drausen bei hier zu hause daheim aus mal bitte vorhersage
    fur den am in so gerade jetzt werden viel wochenende sagt frost friert hort das
    nachste nachsten endlich angesagt gemeldet vorhergesagt haben wieder mal windig sturmisch
    feucht stark schnell weht wind starker hoch luftfeuchtigkeit bleibt trocken woche tage nachste
    kommende kommenden diese dieser""".split()
)
_ACCUSATIVE = {
    "Leichter": "leichten", "Starker": "starken", "Gefrierender": "gefrierenden",
    "gefrierender": "gefrierenden", "Leichte": "leichte", "Heftige": "heftige",
    "Schweres": "schweres",
}  # fmt: skip
_WET = frozenset((51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99))
_SNOW = frozenset((71, 73, 75, 77, 85, 86))


def asks_weather(text: str, now: datetime) -> tp.When | None:
    """Die Zeitangabe einer Wetterfrage, None wenn der Satz etwas anderes will."""
    plain = " ".join(flat(text).split())
    if not _ASKS.match(plain):
        return None
    when = tp.parse_when(plain, now)
    rest = re.findall(r"[a-z]+", tp.cut(plain, when.spans))
    return when if set(rest) <= _KNOWN else None


_PLACE = re.compile(
    r"\s+(?:in|im|für|am|auf)\s+(?:der\s+|dem\s+|den\s+)?"
    r"(?P<place>[A-ZÄÖÜ][\wäöüß-]+(?:\s+(?:am\s+(?:Main|See|Rhein)|an\s+der\s+[A-ZÄÖÜ]\w+|[A-ZÄÖÜ][\wäöüß-]+))*)"
)
_NO_PLACE = re.compile(
    r"^(?:januar|februar|marz|april|mai|juni|juli|august|september|oktober|november|dezember|"
    r"stromen|stunden?|minuten?|tagen?|wochen?|monat|jahr|moment|haus|garten|hof|terrasse|balkon|"
    r"fruhling|sommer|herbst|winter|\w+tag|\w*abend|\w*morgen|\w*nacht|\w*mittag|wochenende)\b"
)


def elsewhere(text: str, now: datetime) -> tuple[str, tp.When] | None:
    """ "Wie wird das Wetter morgen in Hamburg?" -> ("Hamburg", morgen). Das holt
    `web/`, sonst sagt Cat, dass es nur das Wetter am Haus kennt."""
    found = next((f for f in _PLACE.finditer(text) if not _NO_PLACE.match(flat(f["place"]))), None)
    if found is None:
        return None
    when = asks_weather(text[: found.start()] + text[found.end() :], now)
    return (found["place"], when) if when else None


def _degrees(value: Any) -> str:
    return f"{round(value)}" if isinstance(value, int | float) else "unbekannt"


def _clock(stamp: Any) -> str:
    try:
        return tp.say_time(datetime.fromisoformat(str(stamp)))
    except ValueError:
        return "unbekannt"


def _rain(day: dict[str, Any]) -> str:
    chance = day.get("rain")
    what = "Schnee" if day.get("code") in _SNOW else "Regen"
    if not isinstance(chance, int | float):
        return (
            f"{what} ist angesagt"
            if day.get("code") in _WET | _SNOW
            else "Regen ist nicht angesagt"
        )
    if chance < 20:
        return "Regen ist kaum zu erwarten"
    return f"die Wahrscheinlichkeit für {what} liegt bei {round(chance)} Prozent"


def _sky(code: Any) -> str:
    """ "wird es bedeckt", "gibt es leichten Regen"."""
    label = wmo_label(code)
    if not isinstance(code, int) or code < 45 or label == "Unbekannt":
        return f"wird es {label.lower()}"
    words = label.split()
    return f"gibt es {' '.join([_ACCUSATIVE.get(w, w) for w in words])}"


def _summary(name: str, day: dict[str, Any]) -> str:
    code, chance = day.get("code"), day.get("rain")
    if code in _WET and isinstance(chance, int | float) and chance < 20:
        code = 3  # "leichter Regen" und "Regen ist kaum zu erwarten" widersprechen sich
    sky = _sky(code)
    return (
        f"{name} {sky} bei {_degrees(day.get('tmin'))} bis "
        f"{_degrees(day.get('tmax'))} Grad, {_rain(day)}."
    )


def _outlook(days: list[dict[str, Any]], now: datetime, next_week: bool) -> str:
    """ "Wie wird das Wetter die nächsten Tage?" in zwei Sätzen statt sieben."""
    first = now.date() + timedelta(days=7 - now.weekday() if next_week else 0)
    rows = [d for d in days if str(d.get("date")) >= first.isoformat()]
    rows = [d for d in rows if isinstance(d.get("tmax"), int | float)]
    if not rows:
        return "So weit reicht meine Wettervorhersage nicht, ich kenne nur die nächsten 7 Tage."
    low = min(d["tmin"] for d in rows if isinstance(d.get("tmin"), int | float))
    high = max(d["tmax"] for d in rows)
    until = date.fromisoformat(str(rows[-1]["date"]))
    wet = [
        tp.say_day(date.fromisoformat(str(d["date"])), now.date()).removeprefix("am ")
        for d in rows
        if isinstance(d.get("rain"), int | float) and d["rain"] >= RAINS
    ]
    rain = f"Mit Regen musst du {_when(wet)} rechnen." if wet else "Es bleibt meist trocken."
    return (
        f"Bis {tp.DAY_NAMES[until.weekday()]} werden es {_degrees(low)} bis {_degrees(high)} Grad. "
        f"{rain}"
    )


def _when(days: list[str]) -> str:
    return "jeden Tag" if len(days) >= 6 else join(days)


RAINS = 50.0  # Prozent: Ab hier spricht Cat von Regen


def _rain_time(plain: str, when: tp.When, data: dict[str, Any], now: datetime) -> str:
    """ "Wann regnet es?", "Wann hört es auf zu regnen?" aus den Stundenwerten."""
    rows: list[tuple[datetime, float]] = []
    for stamp, chance in data.get("hours") or []:
        try:
            moment = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        moment = moment.replace(tzinfo=now.tzinfo)
        if moment + timedelta(hours=1) > now and when.day in (None, moment.date()):
            rows.append((moment, chance))
    if not rows:
        return "Stundengenau kenne ich das Wetter gerade nicht."
    wet = rows[0][1] >= RAINS
    if re.search(r"\bhort\b", plain):
        if not wet:
            return "Gerade ist kein Regen gemeldet."
        dry = next((m for m, c in rows if c < RAINS), None)
        if dry is None:
            return "So bald nicht, der Regen bleibt."
        return f"Voraussichtlich {tp.say_moment(dry, now)}."
    if wet:
        return f"Schon jetzt, die Wahrscheinlichkeit liegt bei {round(rows[0][1])} Prozent."
    first = next(((m, c) for m, c in rows if c >= RAINS), None)
    if first is None:
        span = tp.say_day(when.day, now.date()) if when.day else "in den nächsten Tagen"
        return f"{span[0].upper()}{span[1:]} ist kein Regen angesagt."
    return (
        f"Voraussichtlich {tp.say_moment(first[0], now)}, die Wahrscheinlichkeit liegt "
        f"dann bei {round(first[1])} Prozent."
    )


def answer(text: str, when: tp.When, data: dict[str, Any], now: datetime) -> str:
    plain = flat(text)
    days: list[dict[str, Any]] = data.get("days") or []
    by_date = {d["date"]: d for d in days}
    if "luftfeucht" in plain or "feucht ist" in plain:
        if not isinstance(data.get("humidity"), int | float):
            return "Die Luftfeuchtigkeit draußen kenne ich gerade nicht."
        return f"Die Luftfeuchtigkeit draußen liegt bei {_degrees(data.get('humidity'))} Prozent."
    if re.search(r"\bwind|sturm", plain) and when.day in (None, now.date()):
        if not isinstance(data.get("wind"), int | float):
            return "Wie stark der Wind weht, weiß ich gerade nicht."
        return f"Gerade weht der Wind mit {_degrees(data.get('wind'))} Kilometern pro Stunde."
    if when.day is None and re.search(r"\bwoche\b|\btage\b", plain):
        return _outlook(days, now, "nachste woche" in plain or "kommende woche" in plain)
    weekend = "wochenende" in plain
    wanted: date = when.day or now.date()
    if weekend:
        wanted = now.date() + timedelta(days=max(0, 5 - now.weekday()))
    day = by_date.get(wanted.isoformat())
    if day is None:
        return "So weit reicht meine Wettervorhersage nicht, ich kenne nur die nächsten 7 Tage."
    name = tp.say_day(wanted, now.date())
    name = name[0].upper() + name[1:]
    if weekend and (sunday := by_date.get((wanted + timedelta(days=1)).isoformat())):
        if wanted.weekday() == 5:
            return f"{_summary('Am Samstag', day)} {_summary('Am Sonntag', sunday)}"
    if "sonne" in plain:
        down = "unter" in plain
        if not down and wanted == now.date() and now.isoformat()[:16] > str(day.get("sunrise")):
            down = "aufgang" not in plain and "auf" not in plain.split()
        word = "unter" if down else "auf"
        return (
            f"{name} geht die Sonne um {_clock(day.get('sunset' if down else 'sunrise'))} {word}."
        )
    if plain.startswith("wann") and re.search(r"regen|regne|schnee|schnei", plain):
        return _rain_time(plain, when, data, now)
    if re.search(r"frost|friert|frieren", plain):
        low = day.get("tmin")
        cold = isinstance(low, int | float) and low <= 0
        verdict = "Ja, es gibt Frost" if cold else "Nein, kein Frost"
        return f"{verdict}, {name.lower() if wanted <= now.date() + timedelta(days=2) else 'dann'} sind es mindestens {_degrees(low)} Grad."
    if "jacke" in plain and "regenjacke" not in plain and isinstance(day.get("tmax"), int | float):
        need = day["tmax"] < 18
        verdict = "Ja, zieh lieber eine an" if need else "Nein, eher nicht"
        return f"{verdict}, {name.lower() if name.count(' ') == 0 else 'dann'} werden es höchstens {_degrees(day['tmax'])} Grad."
    if re.search(r"schnei|schnee", plain) and day.get("code") not in _SNOW:
        return f"{name} ist kein Schnee angesagt, {_rain(day)}."
    if re.search(r"regen|regne|schnei|schnee|gewitter|schirm", plain):
        wet = day.get("rain") if isinstance(day.get("rain"), int | float) else None
        likely = wet >= 40 if wet is not None else day.get("code") in _WET | _SNOW
        detail = _rain(day)
        if "schirm" in plain or "jacke" in plain:
            verdict = "Ja, nimm lieber einen mit" if likely else "Nein, eher nicht"
        else:
            verdict = f"{name} wahrscheinlich ja" if likely else f"{name} eher nicht"
        return f"{verdict}, {detail}."
    if re.search(r"warm|kalt|heis|frieren|jacke", plain):
        return f"{name} werden es {_degrees(day.get('tmin'))} bis {_degrees(day.get('tmax'))} Grad."
    if wanted == now.date() and when.empty | (when.day == wanted):
        label = str(data.get("label", "")).lower()
        return (
            f"Gerade sind es {_degrees(data.get('temperature'))} Grad, {label}. "
            f"{_summary('Heute', day)}"
        )
    return _summary(name, day)
