"""HTTP-Schnittstelle für Musik: Steuerung, Einrichtung, Anmeldung bei Apple, openHAB, Echo."""

import asyncio
import hmac
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from cat.api_learned import _same_origin
from cat.auth import require_auth
from cat.music import openhab
from cat.music.client import MusicError, shared_token
from cat.music.service import MusicService
from cat.music.store import ECHO, parse_config
from cat.music.words import Wish, parse_wish
from cat.state import AppState

router = APIRouter(prefix="/api/music", dependencies=[Depends(require_auth), Depends(_same_origin)])
# Ohne Sitzungs-Cookie: Der Echo weist sich mit der Zufallsadresse aus, openHAB mit einem Token.
device_router = APIRouter(prefix="/api/music")

Action = Literal[
    "play", "pause", "stop", "next", "previous", "restart", "shuffle_on", "shuffle_off",
    "repeat_one", "repeat_all", "repeat_off",
]  # fmt: skip


class Control(BaseModel):
    action: Action


class Volume(BaseModel):
    volume: float = Field(ge=0, le=100)


class PlayWish(BaseModel):
    text: str = Field(min_length=1, max_length=200)


class Output(BaseModel):
    output: str


class LoginInput(BaseModel):
    type: Literal["click", "scroll", "text", "key", "reload"]
    x: float = Field(0, ge=0, le=1)
    y: float = Field(0, ge=0, le=1)
    dy: float = Field(0, ge=-2000, le=2000)
    text: str = Field("", max_length=500, repr=False)
    key: str = Field("", max_length=20, repr=False)


def _state(request: Request) -> AppState:
    state: AppState = request.app.state.cat
    return state


def _music(request: Request) -> MusicService:
    music = _state(request).music
    if not music.enabled:
        raise HTTPException(503, "Musik ist nicht eingerichtet (CAT_MUSIC_URL)")
    return music


def _failed(exc: MusicError) -> HTTPException:
    return HTTPException(503, str(exc))


async def _audit(request: Request, tool: str, params: dict[str, Any], source: str = "ui") -> None:
    await _state(request).audit.record(f"music.{tool}", params, "ok", source=source)


def _wish(music: MusicService, text: str) -> Wish:
    """Im Suchfeld fehlt das "Spiel" meist."""
    clean = " ".join(text.split())
    return (
        parse_wish(clean, music.places()) or parse_wish(f"Spiel {clean}", music.places())
        or Wish(clean)
    )  # fmt: skip


# --- Oberfläche ---


@router.get("")
async def overview(request: Request) -> dict[str, Any]:
    state = _state(request)
    music = state.music
    return {
        "enabled": music.enabled,
        "reachable": music.reachable,
        "status": {**music.status, "playing": music.playing, "volume": music.volume},
        "place": music.target.name if music.target else "",
        "error": music.store.error,
        "config": asdict(music.store.config),
        "echo_rooms": state.assistant.speakers.rooms(),
        "secure": _secure(request),
    }


@router.put("/config")
async def save_config(body: dict[str, Any], request: Request) -> dict[str, Any]:
    music = _music(request)
    try:
        config = parse_config(body)
    except (ValueError, AttributeError, TypeError) as exc:
        text = str(exc) if type(exc) is ValueError else "Bitte prüfe deine Eingaben."
        raise HTTPException(422, text) from exc
    await asyncio.to_thread(music.store.save, config)
    await _audit(request, "config", {"default": config.default, "amps": len(config.amps)})
    return asdict(config)


@router.post("/play")
async def play(body: PlayWish, request: Request) -> dict[str, str]:
    music = _music(request)
    wish = _wish(music, body.text)
    try:
        message = await music.play(wish, None)
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, "play", {"text": body.text})
    return {"message": message}


@router.post("/control")
async def control(body: Control, request: Request) -> dict[str, bool]:
    try:
        await _music(request).control(body.action)
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, "control", {"action": body.action})
    return {"ok": True}


@router.post("/volume")
async def volume(body: Volume, request: Request) -> dict[str, float]:
    try:
        level = await _music(request).set_volume(body.volume)
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, "volume", {"volume": level})
    return {"volume": level}


@router.post("/output")
async def output(body: Output, request: Request) -> dict[str, bool]:
    try:
        await _music(request).move(body.output)
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, "output", {"output": body.output})
    return {"ok": True}


# --- Anmeldung bei Apple: Bild des Browsers auf dem Server, Klicks und Tasten zurück ---


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.url.hostname in ("localhost", "127.0.0.1")


def _login(request: Request) -> MusicService:
    """Das Apple-Passwort geht nie unverschlüsselt durchs Heimnetz."""
    if not _secure(request):
        raise HTTPException(403, "Die Anmeldung geht nur über eine sichere Verbindung (https).")
    return _music(request)


@router.post("/login/open")
async def login_open(request: Request) -> dict[str, Any]:
    try:
        status = await _login(request).client.post("/login/open")
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, "login_open", {})
    return {"signed_in": status.get("signed_in")}


@router.get("/login/picture")
async def login_picture(request: Request) -> Response:
    try:
        picture = await _login(request).client.request("GET", "/login/picture")
    except MusicError as exc:
        raise _failed(exc) from exc
    return Response(picture.content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/login/input")
async def login_input(body: LoginInput, request: Request) -> dict[str, bool]:
    """Bewusst ohne Audit-Eintrag: Hier kommen Passwort und Code durch."""
    try:
        await _login(request).client.post("/login/input", body.model_dump())
    except MusicError as exc:
        raise _failed(exc) from exc
    return {"ok": True}


@router.post("/login/close")
async def login_close(request: Request) -> dict[str, bool]:
    try:
        await _music(request).client.post("/login/close")
    except MusicError as exc:
        raise _failed(exc) from exc
    return {"ok": True}


@router.post("/sign-out")
async def sign_out(request: Request) -> dict[str, bool]:
    try:
        await _music(request).client.post("/sign-out")
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, "sign_out", {})
    return {"ok": True}


# --- Echo Dot ---


@device_router.get("/stream/{token}.mp3")
async def stream(token: str, request: Request) -> StreamingResponse:
    chunks = _music(request).stream(token)
    if chunks is None:
        raise HTTPException(404, "Nicht (mehr) vorhanden")
    return StreamingResponse(chunks, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


# --- openHAB ---


@router.get("/openhab-files")
async def openhab_files(request: Request) -> dict[str, str]:
    """Die beiden Dateien für openHAB, fertig ausgefüllt."""
    settings, music = _state(request).settings, _music(request)
    token = await asyncio.to_thread(shared_token, settings.music_openhab_token_file)
    base = settings.audio_url or str(request.base_url).rstrip("/")
    return {"things": openhab.things(base, token), "items": openhab.items(music.store.config)}


async def _openhab(request: Request) -> MusicService:
    path = _state(request).settings.music_openhab_token_file
    token = await asyncio.to_thread(shared_token, path)
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not token or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "Kein Zugriff")
    return _music(request)


@device_router.get(openhab.BASE.removeprefix("/api/music") + "/{field}")
async def openhab_state(field: str, request: Request) -> PlainTextResponse:
    music = await _openhab(request)
    place = music.target.name if music.target else ""
    text = openhab.value(field, music.status, music.playing, music.volume, place)
    if text is None:
        raise HTTPException(404, "Diesen Wert gibt es nicht")
    return PlainTextResponse(text)


@device_router.post(openhab.BASE.removeprefix("/api/music") + "/{field}")
async def openhab_command(field: str, request: Request, value: str = "") -> PlainTextResponse:
    music = await _openhab(request)
    value = (value or (await request.body())[:300].decode("utf-8", "replace")).strip()[:200]
    try:
        if field == "player" and value.upper() in openhab.PLAYER:
            await music.control(openhab.PLAYER[value.upper()])
        elif field == "volume":
            now = music.volume or 0
            named = {"ON": now, "OFF": 0.0, "INCREASE": now + 4, "DECREASE": now - 4}
            level = named[value.upper()] if value.upper() in named else float(value)
            await music.set_volume(level)
        elif field == "output" and value:
            await music.move(ECHO if value.lower() == ECHO else value)
        elif field == "wish" and value:
            await music.play(_wish(music, value), None)
        else:
            raise HTTPException(422, "Diesen Befehl kenne ich nicht")
    except ValueError as exc:
        raise HTTPException(422, "Diesen Wert verstehe ich nicht") from exc
    except MusicError as exc:
        raise _failed(exc) from exc
    await _audit(request, f"openhab_{field}", {"value": value}, source="openhab")
    return PlainTextResponse("OK")
