"""Misst, wie viel Ollama von Cats Prompt wiederverwendet (nur Text, nichts wird geschaltet).

docker compose exec -T backend nice -n 5 python - < scripts/prompt_cache_bench.py
"""

import asyncio
import tempfile
import time
from pathlib import Path

import httpx

from cat.agent.responder import build_responder
from cat.config import Settings
from cat.plugins.manager import PluginManager
from cat.plugins.registry import PluginServices, build_plugins
from cat.state import AppState

WRITER = "Du schreibst kurze, genaue Texte auf Deutsch und hältst dich an das verlangte Format."
TASK = "Schreib drei kurze Füllsätze, die ein Assistent sagt, während er nachsieht."


async def main() -> None:
    settings = Settings(data_dir=Path(tempfile.mkdtemp()))  # type: ignore[call-arg]
    state = AppState(settings)

    async def publish(_: object) -> None:
        return None

    plugins = PluginManager(
        build_plugins(settings, PluginServices(devices=state.devices)),  # type: ignore[arg-type]
        settings,
        publish,  # type: ignore[arg-type]
    )
    agent = build_responder(state, extra_tools=plugins.tools())._agent  # type: ignore[union-attr]
    system, tools = agent._system_prompt(), agent._registry.schemas(agent._hidden)
    async with httpx.AsyncClient(timeout=300) as http:

        async def ask(name: str, head: str, text: str, schemas: list) -> None:
            body = {
                "model": settings.local_model,
                "messages": [
                    {"role": "system", "content": head},
                    {"role": "user", "content": text},
                ],
                "tools": schemas,
                "stream": False,
                "think": False,
                "keep_alive": "24h",
                "options": {
                    "num_ctx": settings.local_num_ctx,
                    "num_thread": settings.local_threads,
                    "num_predict": 12,
                    "temperature": 0.3,
                },
            }
            started = time.perf_counter()
            out = (await http.post(f"{settings.ollama_url.rstrip('/')}/api/chat", json=body)).json()
            print(
                f"{name:44} gesamt {time.perf_counter() - started:5.1f} s, "
                f"lesen {out.get('prompt_eval_duration', 0) / 1e9:5.1f} s "
                f"({out.get('prompt_eval_count')} Token), "
                f"schreiben {out.get('eval_duration', 0) / 1e9:4.1f} s ({out.get('eval_count')})",
                flush=True,
            )

        print((await http.get(f"{settings.ollama_url.rstrip('/')}/api/version")).text)
        await ask("Erste Anfrage nach der Ruhe", system, "Hi", tools)
        await ask("Frage, Anfang bekannt", system, "Ist das Licht in der Küche an?", tools)
        await ask("Andere Frage, Anfang bekannt", system, "Erzähl mir etwas über Katzen.", tools)
        await ask("Schreibaufgabe mit eigenem Anfang", WRITER, TASK, [])
        await ask("Frage danach", system, "Ist das Licht im Flur an?", tools)
        await ask("Schreibaufgabe mit Cats Anfang", system, f"{WRITER}\n{TASK}", tools)
        await ask("Frage danach", system, "Ist das Licht im Bad an?", tools)


asyncio.run(main())
