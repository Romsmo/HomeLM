"""HTTP-Schnittstelle des Players. Nur Cat spricht mit ihr (Compose-Netz, gemeinsames Token)."""

import asyncio
import hmac
import logging
import os
import secrets
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiohttp import web

from catmusic.browser import BrowserError
from catmusic.player import Output, Player, PlayerError

log = logging.getLogger("catmusic")

KINDS = {"songs", "albums", "playlists", "stations", "artists", "personal", "library"}
ACTIONS = {
    "play", "pause", "stop", "next", "previous", "restart", "shuffle_on", "shuffle_off",
    "repeat_one", "repeat_all", "repeat_off",
}  # fmt: skip
PLAYER: web.AppKey[Player] = web.AppKey("player", Player)
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def shared_token(path: Path) -> str:
    """Das Token liegt im gemeinsamen Datenordner. Wer zuerst startet, legt es an."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    return path.read_text(encoding="utf-8").strip()


def guard(token: str) -> Any:
    @web.middleware
    async def check(request: web.Request, handler: Handler) -> web.StreamResponse:
        given = request.headers.get("X-Cat-Token", "")
        if request.path != "/health" and not (token and hmac.compare_digest(given, token)):
            return web.json_response({"error": "Kein Zugriff"}, status=401)
        try:
            return await handler(request)
        except (PlayerError, BrowserError) as exc:
            return web.json_response({"error": str(exc)}, status=409)
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "Ungültige Anfrage"}, status=422)

    return check


async def _body(request: web.Request) -> dict[str, Any]:
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError
    return data


async def health(_: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def status(request: web.Request) -> web.Response:
    return web.json_response(request.app[PLAYER].status())


async def search(request: web.Request) -> web.Response:
    term = request.query["term"].strip()[:120]
    if not term:
        raise ValueError
    return web.json_response(await request.app[PLAYER].search(term))


async def playlists(request: web.Request) -> web.Response:
    return web.json_response(await request.app[PLAYER].playlists())


async def play(request: web.Request) -> web.Response:
    data = await _body(request)
    kind, item = str(data["kind"]), str(data.get("id", ""))
    if kind not in KINDS or not all(c.isalnum() or c in "._-" for c in item):
        raise ValueError
    output = Output.parse(data["output"])
    player = request.app[PLAYER]
    return web.json_response(await player.play(kind, item, bool(data.get("shuffle")), output))


async def play_url(request: web.Request) -> web.Response:
    data = await _body(request)
    output = Output.parse(data["output"])
    title = str(data.get("title", ""))[:80]
    return web.json_response(await request.app[PLAYER].play_url(str(data["url"]), title, output))


async def control(request: web.Request) -> web.Response:
    action = str((await _body(request))["action"])
    if action not in ACTIONS:
        raise ValueError
    return web.json_response(await request.app[PLAYER].control(action))


async def volume(request: web.Request) -> web.Response:
    level = await request.app[PLAYER].set_volume(float((await _body(request))["volume"]))
    return web.json_response({"volume": level})


async def duck(request: web.Request) -> web.Response:
    await request.app[PLAYER].duck(bool((await _body(request))["on"]))
    return web.json_response({})


async def output(request: web.Request) -> web.Response:
    wanted = Output.parse(await _body(request))
    return web.json_response(await request.app[PLAYER].set_output(wanted))


async def stream(request: web.Request) -> web.StreamResponse:
    player = request.app[PLAYER]
    if not player.pulse.running:
        raise PlayerError("Gerade läuft keine Musik.")
    response = web.StreamResponse(
        headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store"}
    )
    await response.prepare(request)
    chunks = player.tap.mp3()
    try:
        async for chunk in chunks:
            await response.write(chunk)
    except (ConnectionResetError, asyncio.CancelledError):
        pass  # Der Hörer hat aufgelegt
    finally:
        await chunks.aclose()  # type: ignore[attr-defined]
    return response


async def login_open(request: web.Request) -> web.Response:
    return web.json_response(await request.app[PLAYER].login_open())


async def login_close(request: web.Request) -> web.Response:
    request.app[PLAYER].login_close()
    return web.json_response({})


async def login_picture(request: web.Request) -> web.Response:
    player = request.app[PLAYER]
    player.login_touch()
    return web.Response(
        body=await player.browser.picture(),
        content_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


async def login_input(request: web.Request) -> web.Response:
    """Klick, Rad, Taste oder Text. Der Inhalt wird nie geloggt."""
    player = request.app[PLAYER]
    player.login_touch()
    data = await _body(request)
    match data["type"]:
        case "click":
            await player.browser.click(float(data["x"]), float(data["y"]))
        case "scroll":
            await player.browser.scroll(float(data["x"]), float(data["y"]), float(data["dy"]))
        case "text":
            await player.browser.type(str(data["text"])[:500])
        case "key":
            await player.browser.key(str(data["key"]))
        case "reload":
            await player.browser.reload()
        case _:
            raise ValueError
    return web.json_response({})


async def sign_out(request: web.Request) -> web.Response:
    return web.json_response(await request.app[PLAYER].sign_out())


def build_app(player: Player, token: str) -> web.Application:
    app = web.Application(middlewares=[guard(token)], client_max_size=64 * 1024)
    app[PLAYER] = player

    async def life(_: web.Application):  # type: ignore[no-untyped-def]
        await player.start()
        yield
        await player.stop()

    app.cleanup_ctx.append(life)
    app.add_routes(
        [
            web.get("/health", health),
            web.get("/status", status),
            web.get("/search", search),
            web.get("/playlists", playlists),
            web.get("/stream.mp3", stream),
            web.get("/login/picture", login_picture),
            web.post("/play", play),
            web.post("/play-url", play_url),
            web.post("/control", control),
            web.post("/volume", volume),
            web.post("/duck", duck),
            web.post("/output", output),
            web.post("/login/open", login_open),
            web.post("/login/close", login_close),
            web.post("/login/input", login_input),
            web.post("/sign-out", sign_out),
        ]
    )
    return app


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper())
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("pyatv").setLevel(logging.WARNING)
    data = Path(os.environ.get("MUSIC_DATA", "/data"))
    ports = int(os.environ.get("CONTROL_PORT", "6001")), int(os.environ.get("TIMING_PORT", "6002"))
    player = Player(data, Path("/tmp/catmusic"), ports)
    web.run_app(
        build_app(player, shared_token(data / "api.token")),
        port=int(os.environ.get("PORT", "8098")),
        access_log=None,
        print=None,
    )
