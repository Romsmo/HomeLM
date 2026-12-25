"""Bewertet Modelle und Prompts für Stufe 2 auf dem echten Weg zu Ollama (führt nichts aus).

    python stage2_bench.py http://ollama:11434 qwen3:4b-instruct-2507-q4_K_M cat-gemma

Je Modell laufen beide Prompt-Fassungen. "Nein" heißt: anderes Ziel als erwartet. Die Texte der
Wissens- und Gesprächsfragen bitte selbst lesen, bewertet wird dort nur, dass es Text ist.
"""

import asyncio
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

from cat.agent import prompt
from cat.agent.responder import build_responder
from cat.agent.router import SPOKEN_HINT, room_hint
from cat.config import Settings
from cat.llm.base import TextDelta
from cat.llm.ollama import OllamaProvider
from cat.state import AppState

TEXT = "TEXT"  # ein normaler Satz
CASES: tuple[tuple[str, str], ...] = (
    ("Kannst du das Licht im Büro ausmachen, das blendet total?", r"S\|.*Büro.*\|off"),
    ("Es wäre super, wenn das Rollo bei Marius halb zu wäre", r"S\|.*Marius.*\|50"),
    ("Sei so lieb und lass die Markisen rein", r"S\|.*Markise.*\|up"),
    ("Dreh Romans Deckenlicht mal auf ein Drittel", r"S\|.*(Roman|Decken).*\|3\d"),
    ("Mach doch endlich mal das Terrassenlicht an, man sieht ja nix", r"S\|.*Terrasse.*\|on"),
    ("Ist das Rollo bei Marius eigentlich noch offen?", r"G\|.*Marius.*"),
    ("Hab ich in der Küche das Licht vergessen?", r"[GL]\|.*(Küche|Licht).*"),
    ("Sind oben noch irgendwo Lampen an?", r"L\|.*\|an"),
    ("Welche Fenster stehen denn offen?", r"L\|.*Fenster.*\|offen"),
    ("Was gibt es an Automationen für das Treppenhaus?", r"A\|.*Treppenhaus.*"),
    ("Das ist mir hier viel zu laut.", r"E\|leiser"),
    ("Man versteht dich ja kaum, sprich mal deutlicher", r"E\|.*(deutlich|lauter).*"),
    ("Überspring das Lied bitte", r"E\|nächstes Lied"),
    ("Merk dir bitte, dass Lena keine Nüsse verträgt.", r"memory_write.*Nüsse.*"),
    ("Lohnt es sich morgen, die Wäsche rauszuhängen?", r"get_weather.*"),
    ("Kannst du mich in einer Viertelstunde an die Pizza erinnern?", r"assistant.*"),
    ("Was habe ich dir über Lena erzählt?", r"memory_search.*"),
    ("Schreib mir ein Python Programm, das Primzahlen findet.", r"(ask_claude|run_python).*"),
    ("Erklär mir ausführlich die Relativitätstheorie", r"ask_claude.*|TEXT"),
    ("Was ist die Hauptstadt von Australien?", TEXT),
    ("Warum ist der Himmel blau?", TEXT),
    ("Wer hat das Telefon erfunden?", TEXT),
    ("Was kann ich mit Kartoffeln und Eiern kochen?", TEXT),
    ("Mir ist langweilig.", TEXT),
    ("Was heißt Schmetterling auf Italienisch?", TEXT),
    ("Wie lange muss ein Ei kochen, damit es weich ist?", TEXT),
    ("Wie hoch ist der Mount Everest?", TEXT),
    ("Ich bin heute total müde.", TEXT),
    ("Wer hat Goethes Faust geschrieben?", TEXT),
    ("Was schenke ich meiner Oma zu Weihnachten?", TEXT),
    ("Können Hunde Schokolade essen?", TEXT),
    ("Wer ist gerade Bundeskanzler?", r"ask_claude.*|TEXT"),
    ("Wie geht es dir denn so?", TEXT),
    ("Findest du Katzen oder Hunde besser?", TEXT),
    ("Was machst du, wenn hier keiner zu Hause ist?", TEXT),
    ("Schalt mal bitte die Lampe in der Garage ein", r"S\|.*Garage.*\|on"),
    ("Mach das Rollo in der Küche hoch, es ist so dunkel", r"S\|.*Küche.*\|(up|0)"),
    ("Sind alle Rollos unten?", r"L\|.*Rollo.*"),
    ("Läuft die Waschmaschine noch?", r"[GL]\|.*Wasch.*"),
    ("Weißt du noch, welchen Tee Mama mag?", r"memory_search.*|TEXT"),
    ("Wie viele Beine hat eine Spinne?", TEXT),
    ("Erzähl mir etwas über Pinguine.", TEXT),
    ("Unsere Katze ist gestorben.", TEXT),
    ("Das Rollo hat gestern komisch gequietscht.", TEXT),
)


async def main(url: str, *models: str) -> None:
    names = [m for m in models if m.isupper()] or ["LOCAL_PROMPT_COMPACT", "LOCAL_PROMPT_ROUTED"]
    models = tuple(m for m in models if not m.isupper())
    for model in models:
        for name in names:
            settings = Settings(  # type: ignore[call-arg]
                data_dir=Path(tempfile.mkdtemp()), local_model=model, claude_url="http://none"
            )
            state = AppState(settings)
            _, tools = build_responder(state).prefix()  # type: ignore[union-attr]
            extra = "LOCAL_CLAUDE_PROMPT" if name.endswith("COMPACT") else "ROUTED_CLAUDE_PROMPT"
            system = getattr(prompt, name) + getattr(prompt, extra)
            provider = OllamaProvider(model, url, num_ctx=4096, num_thread=5, keep_alive="30m")
            lead = f"[{SPOKEN_HINT}\n\n{room_hint('Wohnzimmer')}"
            started = time.perf_counter()
            await provider.warm(system, tools, [{"role": "user", "content": lead}])
            print(f"\n=== {model}, {name}: Anfang gelesen {time.perf_counter() - started:.1f} s")
            print(f"Anweisungen: {len(system)} Zeichen")
            right, firsts, totals = 0, [], []
            for question, expected in CASES:
                started = time.perf_counter()
                first, text, calls = 0.0, "", ""
                content = f"{lead}]\n\n{question}"
                async for event in provider.stream(
                    system, [{"role": "user", "content": content}], tools
                ):
                    first = first or time.perf_counter() - started
                    if isinstance(event, TextDelta):
                        text += event.text
                    else:
                        calls += f"{event.name}{event.arguments}"
                total = time.perf_counter() - started
                shown = " ".join((calls or text).split())
                short = bool(calls) or bool(re.match(r"^[A-Z]\|", shown)) or "{" in shown
                kind = shown if short else TEXT
                good = bool(re.fullmatch(expected, kind, re.IGNORECASE))
                right += good
                firsts.append(first)
                totals.append(total)
                mark = "ja  " if good else "NEIN"
                print(f"{mark} {first:4.1f} {total:5.1f} s  {question} => {shown}", flush=True)
            print(
                f"--- {right}/{len(CASES)} richtig, erstes Wort {statistics.median(firsts):.2f} s, "
                f"fertig {statistics.median(totals):.1f} s (Median)",
                flush=True,
            )


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
