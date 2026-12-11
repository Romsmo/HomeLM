"""Szenarien aus openHAB finden (ohne Konfiguration, wie die Geräteerkennung).

Das Haus des Nutzers speichert Lichtszenarien so: Pro Szenario gibt es ein String-Item mit dem
Namen ("Terrassenlicht Szenario 1 Name" = "Gemalter Himmel") und einen Schalter, der die Regel
"Recall Szenario 1" auslöst ("Trigger Wiederherstellen Szenario 1"). Cat liest diese Items und
startet ein Szenario, indem es den Auslöse-Schalter einschaltet (wie ein Fingertipp in der App).
Regeln selbst startet Cat nicht (dafür fehlt dem Token das Recht, und es wäre ein Eingriff in
openHAB); es ändert auch nichts an den Szenarien.

Erkennung (nur Namen und Etiketten, nichts Festes):
- Namens-Item: Typ String, Etikett "<Bereich> Szenario <N> Name", Zustand = Szenarioname.
- Auslöser: Schalter, dessen Name oder Etikett "Szenario/Scenario <N>" und ein Wort wie
  "Recall", "Wiederherstellen" oder "Abrufen" enthält, ohne "speichern". Gehört zum Namens-Item,
  wenn dessen Namenspräfix ("TL" aus "TL_Scenario_Name1") im Item-Namen des Auslösers vorkommt.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from cat.intents.text import fold, tokenize

_NAME_LABEL = re.compile(
    r"^(?P<area>.+?)\s+(?:szenario|scenario|szene)\s*(?P<n>\d+)\s+name\s*$", re.IGNORECASE
)
_SCENE_NUMBER = re.compile(r"(?:szenario|scenario|szene)[\s_]*(\d+)", re.IGNORECASE)
_RECALL = re.compile(r"recall|wiederherstell|abruf|aufruf", re.IGNORECASE)
_SAVE = re.compile(r"speicher|save", re.IGNORECASE)
_SCENE_WORDS = frozenset("szenario szenarien szenarios szene szenen stimmung stimmungen".split())
_AREA_FILLER = frozenset(
    "licht lichter lampen lampe beleuchtung auf bei der die das den dem im in am an ein aus "
    "mach mache schalte schalt bitte stell stelle setze setz".split()
)
MATCH_RATIO = 0.8


@dataclass(frozen=True)
class Scene:
    area: str  # "Terrassenlicht"
    number: int
    name: str  # "Gemalter Himmel"
    trigger: str  # Item, das die Regel zum Abrufen auslöst


def discover_scenes(items: list[dict[str, Any]]) -> list[Scene]:
    """Szenarien aus der openHAB-Item-Liste (siehe Moduldoku). Ohne Auslöser kein Szenario."""
    triggers: list[tuple[str, int, list[str]]] = []  # (Item, Nummer, Namens-Tokens)
    for item in items:
        if str(item.get("type", "")) != "Switch":
            continue
        text = f"{item.get('name', '')} {item.get('label') or ''}"
        if not _RECALL.search(text) or _SAVE.search(text):
            continue
        number = _SCENE_NUMBER.search(text)
        if number is None:
            continue
        triggers.append(
            (str(item["name"]), int(number.group(1)), tokenize(str(item["name"]).replace("_", " ")))
        )
    scenes: list[Scene] = []
    for item in items:
        if str(item.get("type", "")) != "String":
            continue
        match = _NAME_LABEL.match(str(item.get("label") or "").strip())
        name = str(item.get("state") or "").strip()
        if match is None or name.upper() in {"", "NULL", "UNDEF"}:
            continue
        number = int(match.group("n"))
        # Präfix des Namens-Items vor "Scenario": "TL_Scenario_Name1" -> ["tl"]
        tokens = tokenize(str(item["name"]).replace("_", " "))
        cut = next((i for i, t in enumerate(tokens) if t.startswith(("scen", "szen"))), len(tokens))
        prefix = tokens[:cut]
        for trigger, n, trigger_tokens in triggers:
            if n == number and all(p in trigger_tokens for p in prefix):
                scenes.append(Scene(match.group("area").strip(), number, name, trigger))
                break
    return sorted(scenes, key=lambda s: (s.area.lower(), s.number))


def _close(a: str, b: str) -> bool:
    return a == b or SequenceMatcher(None, a, b).ratio() >= MATCH_RATIO


def match_scenes(scenes: list[Scene], text: str) -> list[Scene]:
    """Szenarien, die der Text meint: der Name (auch mit Tippfehler: "Gemahlte Himmel") oder
    "Szenario 2". Ein einzelnes Wort wie "Standard" zählt nur mit Szenario-Wort oder Bereich,
    damit ein normaler Satz kein Licht schaltet. Bei Namen aus mehreren Bereichen entscheidet
    das Bereichswort ("Terrasse")."""
    tokens = tokenize(text)
    if not tokens:
        return []
    token_set = set(tokens)
    said_scene = bool(token_set & _SCENE_WORDS)
    found: list[Scene] = []
    numbered = re.search(r"(?:szenario|szene|scenario)\s*(?:nummer\s*)?(\d+)", fold(text))
    for scene in scenes:
        words = [t for t in tokenize(scene.name) if len(t) >= 3]
        by_name = bool(words) and all(any(_close(w, t) for t in tokens) for w in words)
        by_number = numbered is not None and int(numbered.group(1)) == scene.number
        if not (by_name or by_number):
            continue
        area_words = [w[:5] for w in tokenize(scene.area) if len(w) >= 4 and w not in _AREA_FILLER]
        in_area = any(w[:5] in area_words for w in tokens if len(w) >= 4)
        if by_name and not by_number and len(words) < 2 and not (said_scene or in_area):
            continue
        found.append(scene)
    if len(found) > 1:  # gleicher Name in mehreren Bereichen oder "Szenario 1" überall
        narrowed = [s for s in found if _area_said(s, tokens)]
        if narrowed:
            found = narrowed
    return found


def _area_said(scene: Scene, tokens: list[str]) -> bool:
    stems = {t[:5] for t in tokenize(scene.area) if len(t) >= 4 and t not in _AREA_FILLER}
    return any(t[:5] in stems for t in tokens if len(t) >= 4)


class SceneBook:
    """Die erkannten Szenarien (vom openHAB-Plugin gesetzt)."""

    def __init__(self) -> None:
        self.scenes: list[Scene] = []

    def set(self, scenes: list[Scene]) -> None:
        self.scenes = list(scenes)

    def match(self, text: str) -> list[Scene]:
        return match_scenes(self.scenes, text)

    def listing(self) -> str:
        """ "Auf Terrassenlicht gibt es: 1 Gemalter Himmel, 2 Inselwärme ..." (alle Bereiche)."""
        areas: dict[str, list[Scene]] = {}
        for scene in self.scenes:
            areas.setdefault(scene.area, []).append(scene)
        parts = [
            f"{area}: " + ", ".join(f"{s.number} {s.name}" for s in rows)
            for area, rows in areas.items()
        ]
        return "; ".join(parts)
