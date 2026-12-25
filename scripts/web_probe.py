"""Prüft die Dienste aus docs/web.md mit dem echten Internet, ohne Cats Daten anzufassen.

    cd /srv/homelm
    docker compose exec -T backend python - < scripts/web_probe.py           # freie Dienste
    docker compose exec -T backend python - haiku sonnet < scripts/web_probe.py  # dazu Websuche

Jede Websuche verbraucht etwas vom Claude-Abo (nicht vom Tageszähler). Es fragt nur nach öffentlichen
Orten, vom Haus meldet es nur, ob ein Ort hinterlegt ist.
"""

import asyncio
import sys
import tempfile
import time
from collections.abc import Awaitable
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from cat.audit import AuditLog
from cat.claude.bridge import ClaudeBridge
from cat.claude.budget import ClaudeBudget
from cat.config import Settings
from cat.web import knowledge, places, pollen
from cat.web.fetch import Fetcher
from cat.web.football import Football
from cat.web.places import Home
from cat.web.search import WebSearch

BERLIN = (52.52, 13.41)
SEARCHES = (
    ("Wie steht der DAX?", ""),
    ("Wer ist gerade Bundeskanzler?", ""),
    ("Was kommt heute Abend im Ersten im Fernsehen?", ""),
    ("Wann hat der nächste Baumarkt geöffnet?", "Berlin"),
)


async def show(label: str, work: Awaitable[object]) -> None:
    started = time.perf_counter()
    try:
        out = str(await work)
    except Exception as exc:  # jeder Fehler gehört in den Bericht
        out = f"FEHLER {type(exc).__name__}: {exc}"
    print(f"[{time.perf_counter() - started:5.2f} s] {label}: {out[:400]}", flush=True)


async def main() -> None:
    settings = Settings()
    home = Home(settings)
    print(f"Internet an: {settings.web}, Nachrichten: {settings.news}, Radio: {settings.radio}")
    print(
        f"Ort: Name {'da' if home.name else 'FEHLT'}, Koordinaten {'da' if home.spot else 'FEHLEN'}"
    )
    now = datetime.now(ZoneInfo(settings.timezone))
    async with httpx.AsyncClient(timeout=8, follow_redirects=True) as client:
        fetch = Fetcher(client)
        for name in ("Hamburg", "Sankt Augustin", "Kleinkleckersdorf"):
            await show(f"Ort {name}", places.find_place(fetch, name))
        for day in (now.date(), now.date() + timedelta(days=1)):
            await show("Pollen", pollen.answer(fetch, BERLIN, day, now.date()))
        for term in ("Albert Einstein", "Photosynthese", "Python", "Taylor Swift", "Weihnachten"):
            await show(f"Lexikon {term}", knowledge.lookup(fetch, term))
        facts = knowledge.Facts(fetch)
        for kind, name in (
            ("age", "Angela Merkel"),
            ("height", "Eiffelturm"),
            ("height", "Mount Everest"),
            ("length", "Rhein"),
            ("people", "Berlin"),
            ("size", "Deutschland"),
            ("capital", "Frankreich"),
        ):
            await show(f"{kind} {name}", facts.answer(kind, name, now.date()))
        games = Football(fetch)
        for kind, team in (
            ("result", "Bayern"),
            ("next", "BVB"),
            ("rank", "Schalke"),
            ("table", "bl1"),
            ("round", "bl1"),
        ):
            await show(f"Bundesliga {kind} {team}", games.answer(kind, team, now))
        await show("Nachrichten", _status(client, settings.news_url))
        await show(
            "Radio",
            _status(client, f"{settings.radio_search_url}/json/stations/byname/wdr?limit=1"),
        )
    if len(sys.argv) < 2:
        return
    folder = Path(tempfile.mkdtemp())
    bridge = ClaudeBridge(settings.claude_url)
    when = f"{now:%d.%m.%Y, %H:%M} Uhr"
    for model in sys.argv[1:]:
        search = WebSearch(AuditLog(folder / "audit.jsonl"), model)
        search.claude = (bridge, ClaudeBudget(folder / "usage.json", 50))
        for question, place in SEARCHES:
            await show(f"{model}: {question}", search.ask(question, when, place))


async def _status(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url)
    return f"HTTP {response.status_code}, {len(response.content)} Zeichen"


asyncio.run(main())
