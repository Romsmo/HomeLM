"""Webseite und Schnittstelle des Players.

- über Caddy (https): die Webseite, nur mit Passwort
- im Docker-Netz und auf dem Server selbst: Cat und openHAB mit je einem Token
"""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aiohttp import web

from musicplayer import openhab
from musicplayer.access import COOKIE, SESSION_S, Access, AccessError, same
from musicplayer.browser import BrowserError
from musicplayer.jukebox import Jukebox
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
# Mehr braucht Cat nicht. Anmeldung und Einstellungen gehören dem Nutzer.
FOR_CAT = {"status", "wish", "play-url", "control", "volume", "duck", "output"}
OPEN = {"session", "setup", "sign-in"}
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: https://*.mzstatic.com; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


@dataclass(frozen=True)
class Site:
    access: Access
    url: str  # https-Adresse der Webseite


PLAYER: web.AppKey[Player] = web.AppKey("player", Player)
JUKEBOX: web.AppKey[Jukebox] = web.AppKey("jukebox", Jukebox)
SITE: web.AppKey[Site] = web.AppKey("site", Site)
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def _bearer(request: web.Request) -> str:
    return request.headers.get("Authorization", "").removeprefix("Bearer ")


def _same_origin(request: web.Request) -> bool:
    origin = urlsplit(request.headers.get("Origin", "")).netloc
    return request.method == "GET" or origin == request.host


def _secure(request: web.Request) -> bool:
    """Caddy davor nimmt https an und sagt es weiter. Passwörter gehen nie offen durchs Netz."""
    return request.headers.get("X-Forwarded-Proto") == "https"


def _allowed(request: web.Request) -> bool:
    access, (_, area, *rest) = request.app[SITE].access, request.path.split("/")
    if area in ("health", "stream"):  # der Ton prüft seine Zufallsadresse selbst
        return True
    if area == "openhab":
        return same(_bearer(request), access.openhab_token)
    if area == "api":
        name = rest[0] if rest else ""
        if name in FOR_CAT and same(_bearer(request), access.cat_token):
            return True
        if not _secure(request) or not _same_origin(request):
            return False
        return name in OPEN or access.signed_in(request.cookies.get(COOKIE, ""))
    return _secure(request)  # die Seite selbst enthält nichts Geheimes


@web.middleware
async def guard(request: web.Request, handler: Handler) -> web.StreamResponse:
    site = request.app[SITE]
    if request.path == "/" and not _secure(request):
        raise web.HTTPFound(site.url)
    if not _allowed(request):
        return web.json_response({"error": "Bitte melde dich an."}, status=401)
    try:
        response = await handler(request)
    except (PlayerError, BrowserError, AccessError) as exc:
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


# --- Zugang ---


async def session(request: web.Request) -> web.Response:
    access = request.app[SITE].access
    inside = access.signed_in(request.cookies.get(COOKIE, ""))
    return web.json_response({"ready": access.ready, "signed_in": inside})


def _welcome(access: Access) -> web.Response:
    response = web.json_response({})
    response.set_cookie(
        COOKIE, access.session(), max_age=SESSION_S, httponly=True, secure=True, samesite="Strict"
    )
    return response


async def setup(request: web.Request) -> web.Response:
    access, data = request.app[SITE].access, await _body(request)
    await asyncio.to_thread(access.setup, str(data["password"]), str(data["code"]))
    log.info("Passwort festgelegt")
    return _welcome(access)


async def sign_in(request: web.Request) -> web.Response:
    access = request.app[SITE].access
    await asyncio.to_thread(access.check, str((await _body(request))["password"])[:500])
    return _welcome(access)


async def leave(_: web.Request) -> web.Response:
    response = web.json_response({})
    response.del_cookie(COOKIE)
    return response


# --- Musik ---


async def status(request: web.Request) -> web.Response:
    return web.json_response(request.app[JUKEBOX].status())


async def search(request: web.Request) -> web.Response:
    term = request.query["term"].strip()[:120]
    if not term:
        raise ValueError
    return web.json_response(await request.app[PLAYER].search(term))


async def wish(request: web.Request) -> web.Response:
    data = await _body(request)
    wanted = Wish.parse(data)
    return web.json_response(await request.app[JUKEBOX].wish(wanted, data.get("output")))


async def play(request: web.Request) -> web.Response:
    data = await _body(request)
    kind, item = str(data["kind"]), str(data["id"])
    if kind not in KINDS or not item or not all(c.isalnum() or c in "._-" for c in item):
        raise ValueError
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


def remote_files(access: Access, config: MusicConfig) -> dict[str, str]:
    """Was Cat und openHAB brauchen."""
    return {
        "cat": f"CAT_MUSIC_URL={FOR_CAT_URL}\nCAT_MUSIC_TOKEN={access.cat_token}\n",
        "things": openhab.things(FOR_OPENHAB_URL, access.openhab_token),
        "items": openhab.items(config),
    }


async def connections(request: web.Request) -> web.Response:
    return web.json_response(
        remote_files(request.app[SITE].access, request.app[JUKEBOX].store.config)
    )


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
    text = openhab.value(request.match_info["field"], request.app[JUKEBOX].status())
    if text is None:
        raise web.HTTPNotFound
    return web.Response(text=text)


async def openhab_command(request: web.Request) -> web.Response:
    jukebox = request.app[JUKEBOX]
    text = (request.query.get("value") or (await request.text()))[:200].strip()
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
            await jukebox.wish(from_text(text))
        case _:
            raise ValueError
    return web.Response(text="OK")


async def page(_: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


def build_app(player: Player, jukebox: Jukebox, site: Site) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
    app[PLAYER], app[JUKEBOX], app[SITE] = player, jukebox, site

    async def life(_: web.Application):  # type: ignore[no-untyped-def]
        await player.start()
        yield
        await player.stop()

    app.cleanup_ctx.append(life)
    gets = {
        "/": page, "/health": health, "/stream/{token}.mp3": stream, "/api/session": session,
        "/api/status": status, "/api/search": search, "/api/config": config,
        "/api/connections": connections, "/api/login/picture": login_picture,
        "/openhab/{field}": openhab_state,
    }  # fmt: skip
    posts = {
        "setup": setup, "sign-in": sign_in, "leave": leave, "wish": wish, "play": play,
        "play-url": play_url, "control": control, "volume": volume, "duck": duck,
        "output": output, "login/open": login_open, "login/close": login_close,
        "login/input": login_input, "sign-out": sign_out,
    }  # fmt: skip
    app.add_routes([web.get(path, handler) for path, handler in gets.items()])
    app.add_routes([web.post(f"/api/{path}", handler) for path, handler in posts.items()])
    app.add_routes([web.put("/api/config", save_config), web.static("/web", WEB)])
    app.router.add_post("/openhab/{field}", openhab_command)
    return app


def create(data: Path, player: Player, url: str) -> web.Application:
    site = Site(Access(data), url)
    if not site.access.ready:
        log.warning("Einrichtungscode für die Webseite: %s", site.access.setup_code)
    return build_app(player, Jukebox(player, data / "config.json"), site)


def data_dir() -> Path:
    return Path(os.environ.get("MUSIC_DATA", "/data"))


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper())
    logging.getLogger("pyatv").setLevel(logging.WARNING)
    data, runtime = data_dir(), Path("/tmp/musicplayer")
    ports = int(os.environ.get("CONTROL_PORT", "6001")), int(os.environ.get("TIMING_PORT", "6002"))

    app = create(data, Player(data, runtime, ports), os.environ.get("MUSIK_URL", "/health"))
    web.run_app(app, port=int(os.environ.get("PORT", "8098")), access_log=None, print=None)
