"""Spricht mit dem Container `music` (music-player/), in dem Apples Web-Player läuft."""

import asyncio
import os
import secrets
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx

# Beim ersten Lied startet erst der Browser, das dauert.
SLOW = httpx.Timeout(100.0, connect=3.0)
FAST = httpx.Timeout(6.0, connect=2.0)


class MusicError(RuntimeError):
    """Text für den Nutzer."""


def shared_token(path: Path) -> str:
    """Token im gemeinsamen Datenordner. Wer zuerst startet, legt es an (wie im Player)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    return path.read_text(encoding="utf-8").strip()


class PlayerClient:
    def __init__(
        self, url: str, token_file: Path, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._token_file = token_file
        self._http = httpx.AsyncClient(base_url=url, timeout=SLOW, transport=transport)

    async def close(self) -> None:
        await self._http.aclose()

    async def _identify(self) -> None:
        if "X-Cat-Token" not in self._http.headers:
            token = await asyncio.to_thread(shared_token, self._token_file)
            self._http.headers["X-Cat-Token"] = token

    async def request(
        self, method: str, path: str, *, limit: httpx.Timeout = SLOW, **kwargs: Any
    ) -> httpx.Response:
        try:
            await self._identify()
            resp = await self._http.request(method, path, timeout=limit, **kwargs)
        except httpx.TimeoutException as exc:
            raise MusicError("Der Musik-Player antwortet nicht.") from exc
        except (httpx.HTTPError, OSError) as exc:
            raise MusicError("Der Musik-Player läuft gerade nicht.") from exc
        if resp.status_code == 409:
            raise MusicError(str(resp.json().get("error", "Das hat nicht geklappt.")))
        if resp.status_code != 200:
            raise MusicError("Der Musik-Player hat die Anfrage abgelehnt.")
        return resp

    async def get(self, path: str, **params: str) -> dict[str, Any]:
        limit = FAST if path == "/status" else SLOW
        return dict((await self.request("GET", path, params=params, limit=limit)).json())

    async def post(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        limit = FAST if path in ("/duck", "/volume") else SLOW
        return dict((await self.request("POST", path, json=body or {}, limit=limit)).json())

    async def stream(self) -> AsyncIterator[bytes]:
        await self._identify()
        endless = httpx.Timeout(20.0, connect=3.0)
        async with self._http.stream("GET", "/stream.mp3", timeout=endless) as resp:
            if resp.status_code != 200:
                return
            async for chunk in resp.aiter_bytes():
                yield chunk
