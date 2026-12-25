"""Wo das Haus steht und wie weit es woandershin ist. Orte sucht Open-Meteo (ohne Schlüssel).

Der Wohnort kommt aus der `.env` (`CAT_WEATHER_LAT`, `_LON`, `_NAME`) oder wird angesagt ("Ich
wohne in ...") und steht dann in `data/config/home.json`. An den Ortsdienst geht nur der Name des
gesuchten Ortes, nie der Wohnort.
"""

import json
import logging
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from cat.assistant.words import flat
from cat.config import Settings
from cat.files_atomic import write_atomic
from cat.web.fetch import Fetcher

log = logging.getLogger("cat.web")

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
DAY_S = 86400.0


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    region: str = ""
    country: str = ""

    @property
    def full(self) -> str:
        where = self.region if self.country in ("", "Deutschland") else self.country
        return f"{self.name} in {where}" if where and where != self.name else self.name


class Home:
    """Der Wohnort. Angesagtes gilt vor der `.env` und gleich auch für das Wetter."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._path: Path = settings.data_dir / "config" / "home.json"
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self._apply(Place(**raw))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError) as exc:
            log.warning("home.json ist unlesbar: %s", type(exc).__name__)

    def _apply(self, place: Place) -> None:
        s = self._settings
        s.weather_lat, s.weather_lon = float(place.lat), float(place.lon)
        s.weather_name = str(place.name)

    @property
    def name(self) -> str:
        return self._settings.weather_name.strip()

    @property
    def spot(self) -> tuple[float, float] | None:
        s = self._settings
        return (
            None
            if s.weather_lat is None or s.weather_lon is None
            else (s.weather_lat, s.weather_lon)
        )

    def save(self, place: Place) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self._path, json.dumps(asdict(place), ensure_ascii=False))
        self._apply(place)


def _spelling(name: str) -> str:
    """ "Sankt Augustin" und "St. Augustin" sind derselbe Ort."""
    return re.sub(r"[^a-z]", "", re.sub(r"\bsankt\b", "st", flat(name)))


async def find_place(fetch: Fetcher, name: str) -> Place | None:
    """Der bekannteste Ort dieses Namens. Wirft WebError."""
    data = await fetch.json(GEO_URL, {"name": name, "count": 5, "language": "de"}, ttl_s=DAY_S)
    rows = data.get("results") if isinstance(data, dict) else None
    wanted = _spelling(name)
    found: list[tuple[float, Place]] = []
    for row in rows if isinstance(rows, list) else []:
        try:
            place = Place(
                str(row["name"]),
                float(row["latitude"]),
                float(row["longitude"]),
                str(row.get("admin1") or ""),
                str(row.get("country") or ""),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if _spelling(place.name).startswith(wanted):
            found.append((float(row.get("population") or 0), place))
    return max(found, key=lambda r: r[0])[1] if found else None


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def _round(km: float) -> int:
    step = 1 if km < 20 else 5 if km < 100 else 10
    return max(1, round(km / step) * step)


def say_distance(start: str, goal: str, km: float, by_car: bool) -> str:
    """Luftlinie, bis 1500 km dazu eine ausdrücklich geschätzte Strecke mit dem Auto."""
    lead = f"Von {start} nach {goal}" if start else f"Nach {goal}"
    if km < 1:
        return f"{goal} ist gleich hier."
    air = f"{lead} sind es rund {_round(km)} Kilometer Luftlinie"
    if km > 1500:
        return f"{air}."
    road = km * 1.3
    hours = road / (45 if road < 40 else 70 if road < 120 else 90)
    minutes = max(5, round(hours * 60 / 5) * 5)
    if minutes < 90:
        length = f"{minutes} Minuten"
    else:
        halves = round(minutes / 30) / 2
        length = f"{halves:g} Stunden".replace(".", ",")
    if by_car:
        return f"Grob geschätzt {length} mit dem Auto, ohne Stau. {air}."
    return f"{air}, mit dem Auto geschätzt {_round(road)}."
