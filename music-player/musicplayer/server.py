"""Webseite und Schnittstelle des Players, nur im Heimnetz und ohne Anmeldung.

Von außen ist der Port nicht erreichbar (compose.musik.yaml). `guard` hält zusätzlich fremde
Webseiten ab, die ein Browser im Heimnetz geöffnet hat.
"""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from aiohttp import web

from musicplayer import openhab
from musicplayer.browser import BrowserError
from musicplayer.jukebox import MINE, Jukebox
from musicplayer.player import Player, PlayerError
from musicplayer.store import MusicConfig, parse_config
from musicplayer.wish import Wish, from_text

log = logging.getLogger("musicplayer")

# Cat ist im selben Docker-Netz, openHAB läuft im Netz des Servers (compose.musik.yaml).
FOR_CAT_URL = "http://musik-player:8098"
FOR_OPENHAB_URL = "http://127.0.0.1:8098"
WEB = Path(__file__).parent / "web"
KINDS = {"songs", "albums", "playlists", "stations", "artists"}
ACTIONS = {
    "play", "pause", "stop", "next", "previous", "restart", "shuffle_on", "shuffle_off",
    "repeat_one", "repeat_all", "repeat_off",
}  # fmt: skip
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: https://*.mzstatic.com; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


PLAYER: web.AppKey[Player] = web.AppKey("player", Player)
JUKEBOX: web.AppKey[Jukebox] = web.AppKey("jukebox", Jukebox)
HOSTS: web.AppKey[frozenset[str]] = web.AppKey("hosts", frozenset)
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def _from_home(request: web.Request) -> bool:
    """Zweite Sperre, falls der Port doch einmal im Router landet."""
    return ip_address(request.remote or "0.0.0.0").is_private


def _own_page(request: web.Request) -> bool:
    """Der Name muss unserer sein (sonst DNS-Rebinding), Befehle nur von der eigenen Seite.

    Cat und openHAB schicken keinen Origin, Browser bei jedem POST und PUT.
    """
    origin = request.headers.get("Origin")
    own = origin is None or urlsplit(origin).netloc == request.host
    return request.host in request.app[HOSTS] and (own or request.method == "GET")


@web.middleware
async def guard(request: web.Request, handler: Handler) -> web.StreamResponse:
    if not _from_home(request) or not _own_page(request):
        return web.json_response({"error": "Von hier aus geht das nicht."}, status=403)
    try:
        response = await handler(request)
    except (PlayerError, BrowserError) as exc:
        return web.json_response({"error": str(exc)}, status=409)
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "Das habe ich nicht verstanden."}, status=422)
    if not response.prepared:
        response.headers.update(HEADERS)
    return response


async def _body(request: web.Request) -> dict[str, Any]:
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError
    return data


async def health(_: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


# --- Musik ---


async def status(request: web.Request) -> web.Response:
    return web.json_response(request.app[JUKEBOX].status())


async def search(request: web.Request) -> web.Response:
    term = request.query["term"].strip()[:120]
    if not term:
        raise ValueError
    return web.json_response({"rows": await request.app[JUKEBOX].search(term)})


async def playlists(request: web.Request) -> web.Response:
    return web.json_response({"rows": await request.app[JUKEBOX].search(MINE)})


async def wish(request: web.Request) -> web.Response:
    data = await _body(request)
    wanted = Wish.parse(data)
    return web.json_response(await request.app[JUKEBOX].wish(wanted, data.get("output")))


def _choice(kind: str, item: str) -> tuple[str, str]:
    if kind not in KINDS or not item or not all(c.isalnum() or c in "._-" for c in item):
        raise ValueError
    return kind, item


async def play(request: web.Request) -> web.Response:
    data = await _body(request)
    kind, item = _choice(str(data["kind"]), str(data["id"]))
    return web.json_response(await request.app[JUKEBOX].item(kind, item, data.get("output")))


async def play_url(request: web.Request) -> web.Response:
    data = await _body(request)
    title = str(data.get("title", ""))[:80]
    row = await request.app[JUKEBOX].url(str(data["url"]), title, data.get("output"))
    return web.json_response(row)


async def control(request: web.Request) -> web.Response:
    action = str((await _body(request))["action"])
    if action not in ACTIONS:
        raise ValueError
    return web.json_response(await request.app[JUKEBOX].control(action))


async def volume(request: web.Request) -> web.Response:
    level = await request.app[PLAYER].set_volume(float((await _body(request))["volume"]))
    return web.json_response({"volume": level})


async def duck(request: web.Request) -> web.Response:
    await request.app[PLAYER].duck(bool((await _body(request))["on"]))
    return web.json_response({})


async def output(request: web.Request) -> web.Response:
    return web.json_response(await request.app[JUKEBOX].move(str((await _body(request))["output"])))


async def stream(request: web.Request) -> web.StreamResponse:
    player = request.app[PLAYER]
    if not request.app[JUKEBOX].may_hear(request.match_info["token"]) or not player.pulse.running:
        raise web.HTTPNotFound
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


# --- Einstellungen ---


async def config(request: web.Request) -> web.Response:
    return web.json_response(request.app[JUKEBOX].config())


async def save_config(request: web.Request) -> web.Response:
    try:
        wanted = parse_config(await _body(request))
    except ValueError as exc:
        raise PlayerError(str(exc)) from exc
    await request.app[JUKEBOX].save(wanted)
    return web.json_response(request.app[JUKEBOX].config())


def remote_files(config: MusicConfig) -> dict[str, str]:
    """Was Cat und openHAB brauchen."""
    return {
        "cat": f"CAT_MUSIC_URL={FOR_CAT_URL}\n",
        "things": openhab.things(FOR_OPENHAB_URL),
        "items": openhab.items(config),
        "widget": (openhab.UI / "widget.yaml").read_text(encoding="utf-8"),
        "page": (openhab.UI / "page.yaml").read_text(encoding="utf-8"),
    }


async def connections(request: web.Request) -> web.Response:
    return web.json_response(remote_files(request.app[JUKEBOX].store.config))


# --- Anmeldung bei Apple: Bild des Browsers auf dem Server, Klicks und Tasten zurück ---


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


# --- openHAB ---


async def openhab_state(request: web.Request) -> web.Response:
    jukebox = request.app[JUKEBOX]
    text = openhab.value(request.match_info["field"], jukebox.status(), jukebox.listing)
    if text is None:
        raise web.HTTPNotFound
    return web.Response(text=text)


async def openhab_command(request: web.Request) -> web.Response:
    jukebox = request.app[JUKEBOX]
    # openHAB schreibt "&" unverschlüsselt in die Adresse: Alles nach value= gehört zum Befehl.
    text = unquote(request.rel_url.raw_query_string.partition("value=")[2])[:200].strip()
    match request.match_info["field"]:
        case "player" if text.upper() in openhab.PLAYER:
            await jukebox.control(openhab.PLAYER[text.upper()])
        case "volume":
            now = jukebox.player.status()["volume"] or 0.0
            named = {"ON": now, "OFF": 0.0, "INCREASE": now + 4, "DECREASE": now - 4}
            level = named[text.upper()] if text.upper() in named else float(text)
            await jukebox.player.set_volume(level)
        case "output" if text:
            await jukebox.move(text)
        case "wish" if text:
            jukebox.later(jukebox.wish(from_text(text)))
        case "search" if text:
            jukebox.search_later(text)
        case "pick":
            jukebox.later(jukebox.item(*_choice(*text.split(":", 1))))
        case _:
            raise ValueError
    return web.Response(text="OK")


async def page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


def build_app(player: Player, jukebox: Jukebox, hosts: frozenset[str]) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
    app[PLAYER], app[JUKEBOX], app[HOSTS] = player, jukebox, hosts

    async def life(_: web.Application):  # type: ignore[no-untyped-def]
        await player.start()
        yield
        await player.stop()

    app.cleanup_ctx.append(life)
    gets = {
        "/": page, "/health": health, "/stream/{token}.mp3": stream,
        "/api/status": status, "/api/search": search, "/api/playlists": playlists,
        "/api/config": config, "/api/connections": connections, "/api/login/picture": login_picture,
        "/openhab/{field}": openhab_state,
    }  # fmt: skip
    posts = {
        "wish": wish, "play": play,
        "play-url": play_url, "control": control, "volume": volume, "duck": duck,
        "output": output, "login/open": login_open, "login/close": login_close,
        "login/input": login_input, "sign-out": sign_out,
    }  # fmt: skip
    app.add_routes([web.get(path, handler) for path, handler in gets.items()])
    app.add_routes([web.post(f"/api/{path}", handler) for path, handler in posts.items()])
    app.add_routes([web.put("/api/config", save_config), web.static("/web", WEB)])
    app.router.add_post("/openhab/{field}", openhab_command)
    return app


def create(data: Path, player: Player, address: str = "") -> web.Application:
    """`address`: Adresse und Port, unter denen die Seite im Heimnetz zu finden ist."""
    hosts = frozenset({urlsplit(FOR_CAT_URL).netloc, urlsplit(FOR_OPENHAB_URL).netloc, address})
    return build_app(player, Jukebox(player, data / "config.json"), hosts - {""})


def data_dir() -> Path:
    return Path(os.environ.get("MUSIC_DATA", "/data"))


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper())
    logging.getLogger("pyatv").setLevel(logging.WARNING)
    data, runtime = data_dir(), Path("/tmp/musicplayer")
    ports = int(os.environ.get("CONTROL_PORT", "6001")), int(os.environ.get("TIMING_PORT", "6002"))

    app = create(data, Player(data, runtime, ports), os.environ.get("MUSIK_ADRESSE", ""))
    web.run_app(app, port=int(os.environ.get("PORT", "8098")), access_log=None, print=None)
