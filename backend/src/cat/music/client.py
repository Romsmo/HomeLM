"""Spricht mit dem Musik-Player, einer eigenen Anwendung (music-player/, docs/music.md)."""

from collections.abc import AsyncIterator
from typing import Any

import httpx

# Beim ersten Lied startet dort erst der Browser, das dauert.
SLOW = httpx.Timeout(100.0, connect=3.0)
FAST = httpx.Timeout(6.0, connect=2.0)

Row = dict[str, Any]  # kind, id, title, artist, library, ...


class MusicError(RuntimeError):
    """Text für den Nutzer."""


class PlayerClient:
    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(base_url=url.rstrip("/"), transport=transport)

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(
        self, method: str, path: str, body: Any = None, query: dict[str, str] | None = None
    ) -> dict[str, Any]:
        limit = FAST if path in ("status", "duck", "volume") else SLOW
        try:
            resp = await self._http.request(
                method, f"/api/{path}", json=body, params=query, timeout=limit
            )
            data = resp.json()
        except httpx.TimeoutException as exc:
            raise MusicError("Der Musik-Player antwortet nicht.") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise MusicError("Der Musik-Player läuft gerade nicht.") from exc
        if resp.status_code == 409:
            raise MusicError(str(data.get("error", "Das hat nicht geklappt.")))
        if resp.status_code != 200 or not isinstance(data, dict):
            raise MusicError("Der Musik-Player hat die Anfrage abgelehnt.")
        return data

    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "status")

    async def search(self, term: str) -> list[Row]:
        """Titel, Alben, Playlists und mehr, auch aus der eigenen Mediathek."""
        return list((await self._request("GET", "search", query={"term": term}))["rows"])

    async def playlists(self) -> list[Row]:
        """Alle eigenen Playlists."""
        return list((await self._request("GET", "playlists"))["rows"])

    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", path, body)

    async def stream(self, name: str) -> AsyncIterator[bytes]:
        """Ton für den Echo, der den Player selbst nicht erreicht. Der Player prüft den Namen."""
        endless = httpx.Timeout(20.0, connect=3.0)
        async with self._http.stream("GET", f"/stream/{name}.mp3", timeout=endless) as resp:
            if resp.status_code != 200:
                return
            async for chunk in resp.aiter_bytes():
                yield chunk
