"""Der Familienkalender über openHAB: Cat kennt weder Adresse noch Passwort der Nextcloud.

Eine Regel in openHAB (`openhab/familienkalender.rules`) hat den Zugang. Cat schickt ihr eine
Anfrage als Befehl an ein Item und liest die Antwort aus einem zweiten. Für `caldav.Calendar`
sieht das aus wie ein normaler HTTP-Transport.
"""

import asyncio
import base64
import gzip
import logging
import secrets
import time
from collections.abc import Awaitable, Callable

import httpx

from cat.assistant.caldav import CalendarError

log = logging.getLogger("cat.assistant")

URL = "http://openhab/familienkalender/"  # nur ein Name, wird nie aufgerufen
ASK, REPLY = "Familienkalender_Anfrage", "Familienkalender_Antwort"
ITEMS = frozenset({ASK, REPLY})
WAIT_S = 45.0  # die Regel sucht notfalls erst den Kalender: zwei Abrufe zu je 15 s
POLL_S = 0.15

_PROBLEMS = {
    0: "openHAB erreicht den Kalender gerade nicht.",
    1: "In openHAB fehlt noch der Zugang zum Kalender.",
    2: "openHAB findet den Familienkalender in der Nextcloud nicht.",
    3: "openHAB hat die Kalenderanfrage abgelehnt.",
}


class OpenHabTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        token: str = "",
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._items = f"{base_url.rstrip('/')}/rest/items"
        self._auth = httpx.BasicAuth(token, "") if token else None
        self._sleep = sleep
        self._lock = asyncio.Lock()  # es gibt nur ein Antwort-Item

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        name = request.url.raw_path.decode().rsplit("/", 1)[-1]
        etag = request.headers.get("If-Match", request.headers.get("If-None-Match", ""))
        body = base64.b64encode(await request.aread()).decode()
        async with self._lock:
            key = secrets.token_hex(6)
            await self._send(f"{key}|{request.method}|{name}|{etag}|{body}")
            try:
                status, tag, content = await self._reply(key)
            finally:
                # Termine nicht länger als nötig in openHAB stehen lassen.
                try:
                    await self._send(f"{key}|ENDE")
                except CalendarError:
                    log.warning("Kalender: Die Antwort in openHAB ließ sich nicht leeren")
        if status in _PROBLEMS:
            raise CalendarError(_PROBLEMS[status])
        return httpx.Response(status, headers={"ETag": tag} if tag else {}, content=content)

    async def _call(self, method: str, path: str, content: str | None = None) -> httpx.Response:
        try:
            resp = await self._client.request(
                method,
                f"{self._items}/{path}",
                content=content,
                headers={"Content-Type": "text/plain; charset=utf-8", "Accept": "text/plain"}
                if content is not None
                else {"Accept": "text/plain"},
                **({"auth": self._auth} if self._auth else {}),
            )
        except httpx.HTTPError as exc:
            raise CalendarError("openHAB ist gerade nicht erreichbar.") from exc
        if resp.status_code == 404:
            raise CalendarError("In openHAB ist der Familienkalender noch nicht eingerichtet.")
        if resp.status_code >= 400:
            raise CalendarError("openHAB hat die Kalenderanfrage abgelehnt.")
        return resp

    async def _send(self, command: str) -> None:
        await self._call("POST", ASK, command)

    async def _reply(self, key: str) -> tuple[int, str, bytes]:
        until = time.monotonic() + WAIT_S
        while time.monotonic() < until:
            await self._sleep(POLL_S)
            parts = (await self._call("GET", f"{REPLY}/state")).text.split("|")
            if len(parts) == 4 and parts[0] == key:
                try:
                    return int(parts[1]), parts[2], gzip.decompress(base64.b64decode(parts[3]))
                except (ValueError, OSError, EOFError) as exc:
                    raise CalendarError("openHAB hat unverständlich geantwortet.") from exc
        raise CalendarError("openHAB antwortet beim Kalender nicht.")
