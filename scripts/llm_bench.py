"""Vergleicht Modelle und Laufzeiten für Stufe 2 mit Cats echtem Prompt (schaltet nichts).

Spricht mit jeder Adresse, die /v1/chat/completions anbietet (Ollama und llama-server):

    python llm_bench.py http://ollama:11434 qwen3:4b-instruct-2507-q4_K_M
"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

import httpx

from cat.agent.responder import build_responder
from cat.agent.router import SPOKEN_HINT, room_hint
from cat.config import Settings
from cat.state import AppState

QUESTIONS = (
    "Was ist die Hauptstadt von Australien?",
    "Warum ist der Himmel blau?",
    "Wer hat das Telefon erfunden?",
    "Was kann ich heute Abend mit Kartoffeln und Eiern kochen?",
    "Mir ist langweilig.",
    "Was heißt Schmetterling auf Italienisch?",
    "Kannst du das Licht im Büro ausmachen, das blendet total?",
    "Ist das Rollo bei Marius eigentlich noch offen?",
    "Welche Automationen gibt es für das Treppenhaus?",
    "Das ist mir hier viel zu laut.",
    "Merk dir bitte, dass Lena keine Nüsse verträgt.",
    "Schreib mir ein Python Programm, das Primzahlen findet.",
)


async def ask(http: httpx.AsyncClient, body: dict) -> str:
    started = time.perf_counter()
    first = 0.0
    text, calls, count = "", "", 0
    async with http.stream("POST", "/v1/chat/completions", json=body) as response:
        if response.status_code != 200:
            return f"HTTP {response.status_code}: {(await response.aread())[:300]!r}"
        async for line in response.aiter_lines():
            if not line.startswith("data: ") or line.endswith("[DONE]"):
                continue
            chunk = json.loads(line[6:])
            for choice in chunk.get("choices", []):
                delta = choice.get("delta", {})
                piece = delta.get("content") or ""
                for call in delta.get("tool_calls") or []:
                    function = call.get("function", {})
                    calls += (function.get("name") or "") + (function.get("arguments") or "")
                if piece or calls:
                    first = first or time.perf_counter() - started
                    count += 1
                text += piece
    total = time.perf_counter() - started
    speed = (count - 1) / (total - first) if count > 3 and total > first else 0
    shown = " ".join((text + (f" [Werkzeug {calls}]" if calls else "")).split())
    return (
        f"erstes Wort {first:5.2f} s, fertig {total:5.2f} s, {speed:4.1f} Token/s | {shown[:220]}"
    )


async def main(url: str, model: str) -> None:
    settings = Settings(data_dir=Path(tempfile.mkdtemp()), local_model=model)  # type: ignore[call-arg]
    state = AppState(settings)
    system, tools = build_responder(state).prefix()  # type: ignore[union-attr]
    lead = f"{SPOKEN_HINT}\n\n{room_hint('Wohnzimmer')}"
    base = {
        "model": model,
        "stream": True,
        "temperature": 0.3,
        "max_tokens": 120,
        "tools": tools,
        "cache_prompt": True,
        "chat_template_kwargs": {"enable_thinking": False},
        "reasoning_effort": "none",
    }
    async with httpx.AsyncClient(base_url=url, timeout=300) as http:
        for question in ("Hallo", *QUESTIONS):
            content = f"[{lead}]\n\n{question}"
            messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
            result = await ask(http, {**base, "messages": messages})
            print(f"{question}\n    {result}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:3]))
