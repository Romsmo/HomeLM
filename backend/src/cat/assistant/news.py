"""Nachrichten: Schlagzeilen aus einem RSS-Feed (Standard: tagesschau.de). Ab Werk aus."""

import logging
import re
import time
from xml.etree import ElementTree

import httpx

from cat.assistant.words import flat

log = logging.getLogger("cat.assistant")

MAX_BYTES = 2_000_000
CACHE_S = 600.0
SPOKEN = 5
_ASKS = re.compile(
    r"^(?:(?:was gibt es|was gibts|was gibt's)(?: heute)? (?:neues|an nachrichten)(?: (?:heute|in der "
    r"welt|auf der welt))?|(?:lies|lese|sag|zeig|gib|spiel|spiele|erzahl)\b(?: (?:mir|uns|mal|bitte|die|"
    r"aktuellen|neuesten|heutigen))* (?:nachrichten|schlagzeilen|news)(?: (?:vor|ab|von heute))?|"
    r"(?:die )?(?:aktuellen |neuesten )?(?:nachrichten|schlagzeilen|news)(?: (?:vorlesen|bitte|von heute))?|"
    r"was (?:sind|waren) die (?:aktuellen |neuesten |heutigen )?(?:nachrichten|schlagzeilen)"
    r"(?: (?:heute|von heute))?|was ist (?:heute )?(?:in der welt|auf der welt) (?:los|passiert))$"
)


def asks_news(text: str) -> bool:
    return bool(_ASKS.match(" ".join(flat(text).split())))


def parse_feed(raw: bytes) -> list[str]:
    root = ElementTree.fromstring(raw)
    titles = [" ".join((t.text or "").split()) for t in root.iterfind("./channel/item/title")]
    return [t for t in dict.fromkeys(titles) if t]


class News:
    def __init__(self, url: str, client: httpx.AsyncClient) -> None:
        self._url = url
        self._client = client
        self._cache: tuple[float, list[str]] | None = None

    async def headlines(self) -> list[str]:
        """Wirft httpx.HTTPError oder ElementTree.ParseError."""
        if self._cache and time.monotonic() - self._cache[0] < CACHE_S:
            return self._cache[1]
        async with self._client.stream("GET", self._url, follow_redirects=True) as resp:
            resp.raise_for_status()
            raw = b""
            async for chunk in resp.aiter_bytes():
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise httpx.HTTPError("Feed ist zu groß")
        titles = parse_feed(raw)
        self._cache = (time.monotonic(), titles)
        return titles

    async def answer(self) -> str:
        try:
            titles = await self.headlines()
        except (httpx.HTTPError, ElementTree.ParseError) as exc:
            log.warning("Nachrichten nicht abrufbar: %s", exc)
            return "Die Nachrichten sind gerade nicht erreichbar."
        if not titles:
            return "Es gibt gerade keine Schlagzeilen."
        rows = [t if t.endswith((".", "!", "?")) else f"{t}." for t in titles[:SPOKEN]]
        return f"Die Schlagzeilen: {' '.join(rows)}"
