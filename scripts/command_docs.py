"""Schreibt docs/befehle.md aus dem Befehlskatalog (backend/src/cat/reflex/catalogue.yaml).

Aufruf: cd backend && uv run python ../scripts/command_docs.py
"""

import re
from pathlib import Path

from cat.reflex.help import catalogue

TARGET = Path(__file__).resolve().parent.parent / "docs" / "befehle.md"
WORDS = {
    "lampe": "das Flurlicht", "dimmer": "die Stehlampe", "farblampe": "die Leselampe",
    "rollo": "das Rollo Büro", "heizung": "die Heizung im Bad", "tuer": "die Haustür",
    "schalter": "die Kaffeemaschine", "im_raum": "in der Küche", "im_heizraum": "im Bad",
}  # fmt: skip
SOURCES = {"a": "Alexa", "h": "Home Assistant", "c": "Cat"}
STAGES = {0: "geht nicht, Cat sagt es sofort", 1: "sofort", 2: "Modell oder Claude"}
HEAD = """# Alle Sprachbefehle

Diese Datei schreibt `scripts/command_docs.py` aus `backend/src/cat/reflex/catalogue.yaml`. Bitte nicht von Hand ändern.

{functions} Funktionen mit {sentences} Beispielsätzen. Verstanden werden viel mehr Formulierungen als die gezeigten, die Tests (`backend/tests/test_reflex.py`) sprechen aber genau diese Sätze durch.

**Woher:** Amazon veröffentlicht keine vollständige Liste. Die Funktionen sind aus öffentlichen Übersichten der deutschen Alexa-Befehle und aus der Satzsammlung von Home Assistant zusammengetragen, die Sätze selbst formuliert (Quellen: `docs/reflex.md`).

**Stufe:** "sofort" heißt ohne KI, "Modell oder Claude" heißt, dass Cat dafür nachdenken muss.
"""


def fill(sentence: str) -> str:
    text = re.sub(r"\{(\w+)\}", lambda m: WORDS[m.group(1)], sentence)
    text = text.replace("von die ", "von der ").replace("von das ", "vom ")
    return text[:1].upper() + text[1:]


def render() -> str:
    groups = catalogue()
    rows = [row for group in groups.values() for row in group]
    lines = [
        HEAD.format(functions=len(rows), sentences=sum(len(r["say"]) for r in rows)),
    ]
    for name, group in groups.items():
        lines += [f"## {name}", "", "| Funktion | Beispiele | Stufe | Herkunft |"]
        lines.append("|---|---|---|---|")
        for row in group:
            says = "<br>".join(fill(s) for s in row["say"])
            if before := row.get("davor"):
                says += f"<br>*nach „{fill(before)}“*"
            stage = STAGES[row.get("stufe", 1)]
            if need := row.get("braucht"):
                stage += f", braucht {need}"
            if hint := row.get("hinweis"):
                stage += f". {hint}"
            known = ", ".join(SOURCES[c] for c in row["quelle"])
            lines.append(f"| {row['titel']} | {says} | {stage} | {known} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    TARGET.write_text(render(), encoding="utf-8")
    print(f"{TARGET} geschrieben")
