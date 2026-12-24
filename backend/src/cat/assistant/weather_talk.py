"""Wetterfragen ohne Modell beantworten, aus den Daten des Wetter-Plugins (Open-Meteo)."""

import re
from datetime import date, datetime, timedelta
from typing import Any

from cat.assistant import timeparse as tp
from cat.assistant.words import flat
from cat.plugins.weather.wmo import wmo_label

_ASKS = re.compile(
    r"^(?:wie (?:ist|wird|sieht)\b.*\bwetter|(?:was macht|zeig|sag|nenn|gib)\b.*\bwetter|"
    r"wetter\b|wetterbericht|wettervorhersage|(?:regnet|schneit|gewittert) es\b|"
    r"(?:gibt|kommt) es\b.*\b(?:regen|schnee|gewitter)|kommt\b.*\b(?:regen|schnee|gewitter)|"
    r"(?:wird|soll|kann) es\b.*\b(?:regnen|schneien|gewittern|warm|kalt|heis|frieren|sonnig)|"
    r"(?:brauche|brauch|benotige) (?:ich|man|wir)\b.*\b(?:schirm|regenschirm|regenjacke|jacke)|"
    r"wie (?:warm|kalt|heis) wird es\b|wann (?:geht|ist)\b.*\b(?:sonne|sonnenaufgang|sonnenuntergang))"
)
# Diese Wörter dürfen neben Wetter und Zeitangabe stehen. Alles andere ("in Hamburg", "auf dem
# Mars", "damit die Markise ...") beantwortet das Modell.
_KNOWN = frozenset(
    """wie ist wird sieht das wetter was macht zeig sag nenn gib mir uns wetterbericht
    wettervorhersage regnet schneit gewittert es gibt kommt regen schnee gewitter soll kann regnen
    schneien gewittern warm kalt heis frieren sonnig brauche brauch benotige ich man wir einen eine
    ein schirm regenschirm regenjacke jacke wann geht sonne die der auf unter sonnenaufgang
    sonnenuntergang noch denn draussen drausen bei hier zu hause daheim aus mal bitte vorhersage
    fur den am in so gerade jetzt werden viel wochenende""".split()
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
    """ "Wie wird das Wetter morgen in Hamburg?" -> ("Hamburg", morgen). Cat kennt nur das Wetter
    am Haus und sagt das gleich, statt das Modell raten zu lassen."""
    found = _PLACE.search(text)
    if found is None or _NO_PLACE.match(flat(found["place"])):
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
    sky = _sky(day.get("code"))
    return (
        f"{name} {sky} bei {_degrees(day.get('tmin'))} bis "
        f"{_degrees(day.get('tmax'))} Grad, {_rain(day)}."
    )


def answer(text: str, when: tp.When, data: dict[str, Any], now: datetime) -> str:
    plain = flat(text)
    days: list[dict[str, Any]] = data.get("days") or []
    by_date = {d["date"]: d for d in days}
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
