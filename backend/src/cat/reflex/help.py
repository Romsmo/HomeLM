""" "Was kannst du?": antwortet aus dem Katalog, mit den Geräten, die es im Haus wirklich gibt."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from cat.assistant.words import flat, join
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService

_FILE = Path(__file__).with_name("catalogue.yaml")
_HELP = re.compile(
    r"^(?:hilfe|hilf mir|was (?:kannst|konntest) du(?: (?:alles|denn|so|eigentlich|fur mich tun|noch))*|"
    r"(?:welche|was fur) (?:befehle|funktionen|fahigkeiten|sprachbefehle)(?: (?:kennst|hast|verstehst) du| gibt es)(?: alles)?|"
    r"(?:was|womit) kann ich (?:dich fragen|dir sagen|alles sagen|zu dir sagen)|wie funktionierst du|"
    r"wobei kannst du (?:mir )?helfen|zeig(?:e)? mir (?:alle |deine )*befehle|befehle|alle befehle)$"
)
_ABOUT = re.compile(
    r"^(?:was kannst du (?:mit|bei|zu|zum thema|uber)|hilfe (?:zu|zum|bei|mit)|"
    r"(?:welche|was fur) befehle (?:gibt es|kennst du|hast du) (?:zu|zum|fur|bei|mit)|"
    r"wie (?:funktioniert|funktionieren|benutze ich|bediene ich)) (?:(?:den|dem|der|die|das|einen|einem) )?"
    r"(?P<x>[a-z -]+?)(?: (?:machen|alles|tun))*$"
)
_WORDS = {
    "lampe": "Licht", "lampen": "Licht", "lichter": "Licht", "farbe": "Licht",
    "rollos": "Rollläden und Markisen", "rollo": "Rollläden und Markisen",
    "markise": "Rollläden und Markisen", "markisen": "Rollläden und Markisen",
    "thermostat": "Heizung", "temperatur": "Heizung", "alarm": "Wecker", "weckern": "Wecker",
    "timern": "Timer", "einkaufsliste": "Listen", "liste": "Listen", "termine": "Kalender",
    "terminen": "Kalender", "ton": "Lautstärke und Ton", "musik": "Musik und Radio",
    "radio": "Musik und Radio", "witze": "Unterhaltung", "spiele": "Zufall und Spiele",
    "spielen": "Zufall und Spiele", "rechnen": "Rechnen und Umrechnen", "wetter": "Wetter",
    "nachrichten": "Nachrichten und Wissen", "gerate": "Licht", "geraten": "Licht",
    "erinnerung": "Erinnerungen", "durchsage": "Durchsagen",
}  # fmt: skip
OVERVIEW = (
    "Ich schalte Licht, Rollläden und Heizung, stelle Timer, Wecker und Erinnerungen, führe Listen, "
    "mache Durchsagen und kenne Wetter, Uhrzeit und Termine. Ich spiele Musik und Radio, rechne und "
    "erzähle Witze. Frag zum Beispiel: Was kannst du mit Timern?"
)


@lru_cache(maxsize=1)
def catalogue() -> dict[str, list[dict[str, Any]]]:
    return yaml.safe_load(_FILE.read_text(encoding="utf-8"))


def placeholders(devices: DeviceService) -> dict[str, str]:
    """Echte Geräte für {lampe}, {rollo} ... Was es im Haus nicht gibt, fehlt."""
    out: dict[str, str] = {}

    def put(key: str, spec: DeviceSpec | None) -> None:
        if spec is not None:
            out[key] = spec.name

    listed = devices.listed_specs
    light = next((s for s in listed if s.type == "light"), None)
    put("lampe", light)
    put("dimmer", next((s for s in listed if s.type == "dimmer"), None))
    put("farblampe", next((s for s in listed if s.color), None))
    shutters = [s for s in listed if s.type == "shutter"]
    put("rollo", next((s for s in shutters if "marki" not in s.name.lower()), None))
    heating = next((s for s in listed if s.type == "thermostat"), None)
    put("heizung", heating)
    put("schalter", next((s for s in listed if s.type == "switch"), None))
    if light:
        out["im_raum"] = f"im Raum {light.room}"
    if heating:
        out["im_heizraum"] = f"im Raum {heating.room}"
    return out


def fill(sentence: str, values: dict[str, str]) -> str | None:
    """Ein Beispielsatz mit echten Geräten, None wenn eines fehlt."""
    if set(re.findall(r"\{(\w+)\}", sentence)) - set(values):
        return None
    text = re.sub(r"\{(\w+)\}", lambda m: values[m.group(1)], sentence)
    return text[:1].upper() + text[1:]


def _group(word: str) -> str | None:
    word = word.strip()
    for name in catalogue():
        if flat(name) == word:
            return name
    return _WORDS.get(word)


def asks(plain: str) -> bool:
    return bool(_HELP.match(plain)) or about(plain) is not None


def about(plain: str) -> str | None:
    """Die Gruppe in "Was kannst du mit Timern?"."""
    found = _ABOUT.match(plain)
    return _group(found["x"]) if found else None


def examples(group: str, devices: DeviceService, limit: int = 3) -> list[str]:
    values = placeholders(devices)
    out: list[str] = []
    rows = [r for r in catalogue()[group] if r.get("stufe", 1) == 1]
    for row in rows:
        first = next((s for raw in row["say"] if (s := fill(raw, values))), None)
        if first:
            out.append(first.rstrip(".?!"))
    return out[:limit]


def answer(plain: str, devices: DeviceService) -> str | None:
    if group := about(plain):
        rows = [f"„{e}“" for e in examples(group, devices)]
        return f"Sag zum Beispiel {join(rows, 'oder')}." if rows else None
    return OVERVIEW if _HELP.match(plain) else None


def as_markdown(devices: DeviceService) -> str:
    """Alle Befehle für die große Fläche der Oberfläche."""
    values = placeholders(devices)
    lines: list[str] = []
    for group, rows in catalogue().items():
        shown = [
            f"- **{r['titel']}**: " + ", ".join(f"„{s}“" for s in ready[:3])
            for r in rows
            if r.get("stufe", 1) == 1
            and (ready := [s for raw in r["say"] if (s := fill(raw, values))])
        ]
        if shown:
            lines += [f"### {group}", *shown, ""]
    return "\n".join(lines)
