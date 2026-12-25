"""Kleine JSON-Abfragen an feste, schlüsselfreie Dienste. Antworten sind Daten, nie Anweisungen."""

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

log = logging.getLogger("cat.web")

TIMEOUT_S = 6.0
MAX_BYTES = 6_000_000  # eine ganze Bundesliga-Saison mit Toren
MAX_CACHE = 200
MAX_PATIENCE_S = 2.0  # so lange wartet Cat höchstens, wenn ein Dienst bremst (HTTP 429)
HEADERS = {"User-Agent": "cat-assistant"}  # Wikimedia lehnt Anfragen ohne ab


class WebError(Exception):
    """Dienst nicht erreichbar oder unbrauchbare Antwort."""


class Braking(WebError):
    """Der Dienst ist da, will aber gerade nicht so oft gefragt werden."""


class Fetcher:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._cache: dict[str, tuple[float, Any]] = {}

    async def json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        ttl_s: float = 0,
        worth_keeping: Callable[[Any], bool] = bool,
    ) -> Any:
        """Holt JSON und behält es `ttl_s` Sekunden. Wirft WebError."""
        full = str(httpx.URL(url, params=params) if params else httpx.URL(url))
        kept = self._cache.get(full)
        if kept and kept[0] > time.monotonic():
            return kept[1]
        try:
            raw, wait = await self._get(full)
            if raw is None and wait <= MAX_PATIENCE_S:
                await asyncio.sleep(wait)
                raw, wait = await self._get(full)
            if raw is None:
                log.warning("%s bremst, wieder in %.0f s", httpx.URL(url).host, wait)
                raise Braking(f"{httpx.URL(url).host} braucht eine kurze Pause")
            data = json.loads(raw)
        except (httpx.HTTPError, ValueError) as exc:
            # Ohne Parameter: Die Frage des Nutzers gehört nicht ins Log.
            log.warning("%s nicht abrufbar: %s", httpx.URL(url).host, type(exc).__name__)
            raise WebError(f"{httpx.URL(url).host} ist nicht erreichbar") from exc
        if ttl_s and worth_keeping(data):
            if len(self._cache) >= MAX_CACHE:
                self._cache.clear()
            self._cache[full] = (time.monotonic() + ttl_s, data)
        return data

    async def _get(self, full: str) -> tuple[bytes | None, float]:
        """Der Inhalt, oder (None, Wartezeit), wenn der Dienst gerade bremst."""
        async with self._client.stream("GET", full, timeout=TIMEOUT_S, headers=HEADERS) as resp:
            if resp.status_code == 429:
                after = resp.headers.get("retry-after", "1")
                return None, float(after) if after.isdigit() else 1.0
            resp.raise_for_status()
            raw = b""
            async for chunk in resp.aiter_bytes():
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise WebError("Antwort ist zu groß")
            return raw, 0.0
