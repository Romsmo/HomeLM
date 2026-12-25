"""Pollenflug am Haus (Open-Meteo, Daten des europäischen Dienstes CAMS), nur in der Saison."""

import re
from datetime import date
from typing import Any

from cat.assistant import timeparse as tp
from cat.assistant.words import join
from cat.web.fetch import Fetcher

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
_KINDS = {
    "alder_pollen": "Erle", "birch_pollen": "Birke", "grass_pollen": "Gräser",
    "mugwort_pollen": "Beifuß", "ragweed_pollen": "Ambrosia",
}  # fmt: skip
_ASKS = re.compile(
    r"^(?:wie (?:ist|wird|stark ist|hoch ist) (?:der |die )?pollen\w*|pollen(?:flug|bericht|belastung|vorhersage)?\b|"
    r"(?:fliegen|gibt es)(?: \w+)? pollen\b|welche pollen fliegen\b)"
)


def asks_pollen(plain: str) -> bool:
    return bool(_ASKS.match(plain)) and len(plain.split()) <= 8


def _level(grains: float) -> str:
    return "stark" if grains > 50 else "mäßig" if grains > 10 else "schwach"


async def answer(fetch: Fetcher, spot: tuple[float, float], day: date, today: date) -> str:
    """Wirft WebError."""
    params = {
        "latitude": spot[0], "longitude": spot[1], "hourly": ",".join(_KINDS),
        "timezone": "auto", "forecast_days": 4,
    }  # fmt: skip
    data = await fetch.json(URL, params, ttl_s=3600)
    hourly: dict[str, Any] = data.get("hourly") or {}
    times = hourly.get("time") or []
    name = tp.say_day(day, today)
    known = False
    rows: list[tuple[float, str]] = []
    for key, label in _KINDS.items():
        values = [
            float(v)
            for t, v in zip(times, hourly.get(key) or [], strict=False)
            if str(t).startswith(day.isoformat()) and isinstance(v, int | float)
        ]
        known = known or bool(values)
        if values and max(values) >= 1:
            rows.append((max(values), label))
    if not known:
        return "Für den Tag habe ich keine Pollenwerte. Es gibt sie nur in der Saison."
    if not rows:
        return f"{name[0].upper()}{name[1:]} fliegen kaum Pollen."
    rows.sort(reverse=True)
    return f"{name[0].upper()}{name[1:]} fliegen: {join([f'{label} {_level(v)}' for v, label in rows])}."
