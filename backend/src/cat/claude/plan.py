"""Protokoll zwischen Cat und Claude im Aufseher-Modus (siehe claude/supervisor.py).

Kommt Cat mit dem lokalen Modell nicht weiter, bekommt Claude die Anfrage samt Gerätekatalog und
den Werkzeugen von Cat. Claude antwortet entweder mit normalem Text (das ist dann die Antwort
an den Nutzer, wie bisher) oder mit genau einem JSON-Objekt:

    {"actions": [{"tool": "set_state", "args": {"device": "Markise Nord", "command": "down"}}],
     "ask_local": "Schalte das Licht im Flur an",      # lokales Modell im Hintergrund anweisen
     "teach": [{"phrase": "Weihnachtslichter", "devices": ["Lichterkette", "Eckdose"]}],
     "say": "Text an den Nutzer"}

Cat führt die Aktionen mit seinen eigenen Werkzeugen aus (Allowlist, Risikostufen und
Bestätigungen gelten unverändert, Claude kann nichts umgehen) und schickt die Ergebnisse zurück,
bis Claude `say` setzt oder nichts mehr tun will. Dieses Modul ist reine Textverarbeitung.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

# Werkzeuge, die Claude über Cat ausführen lassen darf (ohne ask_claude und Plugin-Vorschläge).
SUPERVISOR_TOOLS = (
    "list_devices",
    "get_state",
    "set_state",
    "list_automations",
    "memory_search",
    "memory_write",
    "get_weather",
    "run_python",
    "list_files",
    "read_file",
    "assistant",
    "echo",
)
MAX_ACTIONS = 6  # je Runde
MAX_TEACH = 4
RESULT_CHARS = 700  # je Werkzeugergebnis, das an Claude zurückgeht

SUPERVISOR_PROTOCOL = """\

Du bist hier der Aufseher von Cat: Das kleine lokale Modell ist nicht weitergekommen. Du kannst \
Cat Werkzeuge ausführen lassen und so die Anfrage selbst erledigen.

ANTWORTFORMEN (genau eine):
1. Normaler Text: Das ist die endgültige Antwort an den Nutzer (so wie bisher).
2. Genau ein JSON-Objekt ohne Markdown-Zaun und ohne Text davor oder danach, mit diesen Feldern \
(alle optional):
   - "actions": Liste von {"tool": <Name>, "args": {...}}, höchstens 6. Cat führt sie der Reihe \
nach aus und schickt dir die Ergebnisse.
   - "ask_local": eine klare, vollständige Anweisung in einem Satz an das lokale Modell von Cat \
(es führt sie im Hintergrund aus und meldet zurück). Nutze das nur, wenn du keine genaue \
Werkzeugangabe machen kannst.
   - "teach": Liste von {"phrase": <Wort des Nutzers>, "devices": [<Gerätenamen aus dem \
Katalog>]}, höchstens 4. Cat merkt sich das Wort, damit es künftig ohne dich funktioniert. \
Nur, wenn der Nutzer das Wort wirklich so meint.
   - "say": Text für den Nutzer. Lass ihn weg, wenn Cat die Aktion selbst bestätigt ("Okay, ... \
fährt runter"). Sobald "say" gesetzt ist, endet die Runde nach Ausführung der Aktionen. Ohne \
"say" und ohne neue Aktionen bestätigt Cat selbst.

REGELN:
- Handle nur, wenn der Nutzer etwas verlangt hat (ein Befehl oder eine Bitte). Bei Fragen, \
Feststellungen oder Rückblicken schaltest du nie, du liest oder antwortest.
- Erfinde keine Geräte. Nimm Namen aus dem Katalog oder suche mit list_devices (query). \
Technische Geräte stehen nicht im Katalog, sind aber über list_devices auffindbar.
- Meint der Nutzer mit einem Wort Geräte, die Cat nicht so nennt ("Lichterschmuck", \
"Sonnensegel"), erledige die Aufgabe und nimm zusätzlich "teach" auf: dann klappt dieselbe \
Anfrage künftig ohne dich. Lehre nur Wörter, bei denen du dir sicher bist.
- Ist es mehrdeutig, frage den Nutzer kurz zurück (normaler Text) statt zu raten. Türen, Schlösser \
und Garagen bestätigt der Nutzer selbst: Cat fragt dann nach, du musst nichts tun.
- Befehle für set_state: on, off, up, down, stop, oder eine Zahl 0 bis 100 (Dimmer: Prozent, \
Rollladen: Prozent zu). Mehrere Geräte = mehrere Aktionen.
- Szenarien (z. B. "Gemalter Himmel") startet der Nutzer mit einem Satz wie "Schalte das Szenario \
<Name> ein"; nutze dafür ask_local mit genau diesem Satz.
- Sprich knapp, auf Deutsch, duze den Nutzer.
"""


@dataclass(frozen=True)
class Action:
    tool: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Teach:
    phrase: str
    devices: list[str]


@dataclass
class Step:
    actions: list[Action] = field(default_factory=list)
    ask_local: str = ""
    teach: list[Teach] = field(default_factory=list)
    say: str = ""

    @property
    def acts(self) -> bool:
        return bool(self.actions or self.ask_local or self.teach)


FENCE = re.compile(r"^```(?:json)?\s*\n(.*?)\n```\s*$", re.DOTALL | re.IGNORECASE)
_KEYS = {"actions", "ask_local", "teach", "say"}


def balanced_object(text: str) -> str | None:
    """Das erste vollständige {...} im Text (Zeichenketten und Escapes beachtet)."""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def parse_step(text: str) -> Step | None:
    """Zerlegt Claudes Antwort. `None`: normaler Text, also die Antwort an den Nutzer.

    Nur Text, der (nach einem eventuellen Zaun) mit `{` beginnt und ein bekanntes Feld enthält,
    gilt als Plan. Ein Satz, der zufällig Klammern enthält, bleibt Antwort."""
    body = text.strip()
    fenced = FENCE.match(body)
    if fenced:
        body = fenced.group(1).strip()
    if not body.startswith("{"):
        return None
    raw = balanced_object(body)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not (_KEYS & data.keys()):
        return None
    step = Step()
    for item in data.get("actions") or []:
        if (
            isinstance(item, dict)
            and isinstance(item.get("tool"), str)
            and isinstance(item.get("args", {}), dict)
        ):
            step.actions.append(Action(item["tool"].strip(), dict(item.get("args") or {})))
    step.actions = step.actions[:MAX_ACTIONS]
    local = data.get("ask_local")
    if isinstance(local, str):
        step.ask_local = local.strip()[:400]
    for item in data.get("teach") or []:
        if not isinstance(item, dict):
            continue
        phrase, names = item.get("phrase"), item.get("devices")
        if isinstance(phrase, str) and isinstance(names, list):
            clean = [n.strip() for n in names if isinstance(n, str) and n.strip()]
            if phrase.strip() and clean:
                step.teach.append(Teach(phrase.strip()[:60], clean[:8]))
    step.teach = step.teach[:MAX_TEACH]
    say = data.get("say")
    if isinstance(say, str):
        step.say = say.strip()
    return step


def brief_args(args: dict[str, Any]) -> str:
    return json.dumps(args, ensure_ascii=False)[:200]


def render_round(index: int, step: Step, results: list[str]) -> str:
    """Eine abgeschlossene Runde für den nächsten Prompt: was Claude wollte, was herauskam."""
    lines = [f"Runde {index}: du hast Folgendes veranlasst."]
    for action in step.actions:
        lines.append(f"- {action.tool} {brief_args(action.args)}")
    if step.ask_local:
        lines.append(f"- ask_local: {step.ask_local}")
    for teach in step.teach:
        lines.append(f"- teach: {teach.phrase} -> {', '.join(teach.devices)}")
    lines.append("Ergebnisse von Cat:")
    lines.extend(f"- {r[:RESULT_CHARS]}" for r in results)
    return "\n".join(lines)


def catalog_text(
    rows: list[tuple[str, str, str, str]], scenes: str = "", terms: list[str] | None = None
) -> str:
    """Gerätekatalog für den Prompt. rows: (Name, Raum, Typ, Zustand)."""
    lines = ["Gerätekatalog (Name | Raum | Typ | Zustand), technische Geräte fehlen:"]
    lines.extend(f"{n} | {r} | {t} | {s or 'unbekannt'}" for n, r, t, s in rows)
    if scenes:
        lines.append(f"Szenarien: {scenes}")
    if terms:
        lines.append("Begriffe, die Cat schon kennt: " + ", ".join(terms[:40]))
    return "\n".join(lines)


def tools_text(schemas: list[dict[str, Any]]) -> str:
    """Werkzeuge von Cat, knapp: Name, Beschreibung, Parameter."""
    lines = ["Werkzeuge, die Cat für dich ausführt:"]
    for schema in schemas:
        fn = schema["function"]
        props = fn.get("parameters", {}).get("properties", {})
        params = ", ".join(
            f"{name}: {spec.get('type', 'string')}"
            + (f" ({'|'.join(map(str, spec['enum']))})" if spec.get("enum") else "")
            for name, spec in props.items()
        )
        lines.append(f"- {fn['name']}({params}): {str(fn.get('description', ''))[:160]}")
    return "\n".join(lines)
