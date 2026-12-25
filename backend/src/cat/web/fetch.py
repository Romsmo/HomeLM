"""Kleine JSON-Abfragen an feste, schlüsselfreie Dienste. Antworten sind Daten, nie Anweisungen."""

import json
import logging
import time
from typing import Any

import httpx

log = logging.getLogger("cat.web")

TIMEOUT_S = 6.0
MAX_BYTES = 6_000_000  # eine ganze Bundesliga-Saison mit Toren
MAX_CACHE = 200


class WebError(Exception):
    """Dienst nicht erreichbar oder unbrauchbare Antwort."""


class Fetcher:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._cache: dict[str, tuple[float, Any]] = {}

    async def json(self, url: str, params: dict[str, Any] | None = None, ttl_s: float = 0) -> Any:
        """Holt JSON und behält es `ttl_s` Sekunden. Wirft WebError."""
        full = str(httpx.URL(url, params=params) if params else httpx.URL(url))
        kept = self._cache.get(full)
        if kept and kept[0] > time.monotonic():
            return kept[1]
        try:
            async with self._client.stream("GET", full, timeout=TIMEOUT_S) as resp:
                resp.raise_for_status()
                raw = b""
                async for chunk in resp.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_BYTES:
                        raise WebError("Antwort ist zu groß")
            data = json.loads(raw)
        except (httpx.HTTPError, ValueError) as exc:
            # Ohne Parameter: Die Frage des Nutzers gehört nicht ins Log.
            log.warning("%s nicht abrufbar: %s", httpx.URL(url).host, type(exc).__name__)
            raise WebError(f"{httpx.URL(url).host} ist nicht erreichbar") from exc
        if ttl_s:
            if len(self._cache) >= MAX_CACHE:
                self._cache.clear()
            self._cache[full] = (time.monotonic() + ttl_s, data)
        return data
