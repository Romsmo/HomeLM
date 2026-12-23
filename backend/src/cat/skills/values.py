"""Platzhalter, Werte und Vergleiche in Skills."""

import re
from datetime import datetime

from cat.intents.text import fold

_REF = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_NUMBER = re.compile(r"^-?\d+(?:[.,]\d+)?$")
_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
# Zustände aus openHAB und Wörter des Nutzers auf eine gemeinsame Form bringen.
_STATES = {
    "on": "an", "ein": "an", "eingeschaltet": "an", "off": "aus", "ausgeschaltet": "aus",
    "open": "offen", "auf": "offen", "geoeffnet": "offen",
    "closed": "zu", "geschlossen": "zu", "close": "zu",
    "locked": "verriegelt", "unlocked": "entriegelt",
}  # fmt: skip

CLOCK_VARS = ("uhrzeit", "stunde", "minute", "datum", "wochentag")
WEATHER_VARS = (
    "wetter_temperatur", "wetter_gefuehlt", "wetter_lage", "wetter_regen", "wetter_wind",
    "wetter_heute_max", "wetter_heute_min", "wetter_heute_lage",
    "wetter_morgen_max", "wetter_morgen_min", "wetter_morgen_lage",
)  # fmt: skip


def clock_vars(now: datetime) -> dict[str, str]:
    return {
        "uhrzeit": now.strftime("%H:%M"),
        "stunde": str(now.hour),
        "minute": str(now.minute),
        "datum": now.strftime("%d.%m.%Y"),
        "wochentag": _DAYS[now.weekday()],
    }


def weather_vars(data: dict[str, object]) -> dict[str, str]:
    """Aus den Daten des Wetter-Widgets (plugins/weather)."""
    out = {
        "wetter_temperatur": data.get("temperature"),
        "wetter_gefuehlt": data.get("apparent"),
        "wetter_lage": data.get("label"),
        "wetter_regen": data.get("precipitation"),
        "wetter_wind": data.get("wind"),
    }
    daily = data.get("daily")
    days = daily if isinstance(daily, list) else []
    for name, index in (("heute", 0), ("morgen", 1)):
        day = days[index] if len(days) > index and isinstance(days[index], dict) else {}
        out[f"wetter_{name}_max"] = day.get("tmax")
        out[f"wetter_{name}_min"] = day.get("tmin")
        out[f"wetter_{name}_lage"] = day.get("label")
    return {k: "" if v is None else str(v) for k, v in out.items()}


def refs(text: str) -> set[str]:
    return set(_REF.findall(text))


def fill(text: str, values: dict[str, str], spoken: bool = False) -> str:
    """Setzt Platzhalter ein. `spoken`: Zahlen mit Komma, wie man sie auf Deutsch liest."""

    def value(match: re.Match[str]) -> str:
        found = values.get(match.group(1), "")
        return found.replace(".", ",") if spoken and _NUMBER.match(found) else found

    return _REF.sub(value, text)


def _word(value: str) -> str:
    folded = fold(value).strip()
    return _STATES.get(folded, folded)


def _number(value: str) -> float | None:
    text = value.strip().rstrip("%°C ").strip()
    if clock := _CLOCK.match(text):
        return int(clock.group(1)) * 60 + int(clock.group(2))
    return float(text.replace(",", ".")) if _NUMBER.match(text) else None


def compare(left: str, op: str, right: str) -> bool:
    """Zahlen und Uhrzeiten nach Wert, sonst als Wort. Rollläden melden Prozent (0 offen, 100 zu):
    der Vergleich mit "offen" oder "zu" geht trotzdem. Unvergleichbares ist nie wahr."""
    a, b = _number(left), _number(right)
    if a is not None and b is None and _word(right) in ("offen", "zu"):
        left = "offen" if a <= 0 else "zu" if a >= 100 else "teilweise"
        a = None
    elif a is not None and b is None and _word(right) in ("an", "aus"):
        left = "an" if a > 0 else "aus"  # Dimmer
        a = None
    if a is not None and b is not None:
        return {
            "==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b,
        }[op]  # fmt: skip
    if not left.strip():
        return False  # kein Wert gemeldet
    if op == "==":
        return _word(left) == _word(right)
    if op == "!=":
        return _word(left) != _word(right)
    return False
