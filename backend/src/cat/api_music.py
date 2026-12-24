"""Fernbedienung für den Musik-Player (docs/music.md): Musikkarte und Ton für den Echo."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from cat.api_learned import _same_origin
from cat.auth import require_auth
from cat.music.client import MusicError
from cat.music.service import MusicService
from cat.music.words import Kind
from cat.state import AppState

router = APIRouter(prefix="/api/music", dependencies=[Depends(require_auth), Depends(_same_origin)])

# Ohne Sitzungs-Cookie: Der Echo weist sich mit der Zufallsadresse aus, die der Player vergibt.
device_router = APIRouter(prefix="/api/music")


class Control(BaseModel):
    action: Literal["play", "pause", "next", "previous"]


class Item(BaseModel):
    """Ein Treffer aus der Suche."""

    kind: Kind
    id: str = Field(pattern=r"^[\w.-]{1,100}$")
    title: str = Field(default="", max_length=300)


class Volume(BaseModel):
    volume: float = Field(ge=0, le=100)


def _music(request: Request) -> MusicService:
    state: AppState = request.app.state.cat
    if not state.music.enabled:
        raise HTTPException(503, "Kein Musik-Player eingerichtet (CAT_MUSIC_URL)")
    return state.music


async def _audit(request: Request, tool: str, params: dict[str, Any]) -> None:
    state: AppState = request.app.state.cat
    await state.audit.record(f"music.{tool}", params, "ok", source="ui")


@router.post("/control")
async def control(body: Control, request: Request) -> dict[str, bool]:
    try:
        await _music(request).control(body.action)
    except MusicError as exc:
        raise HTTPException(503, str(exc)) from exc
    await _audit(request, "control", {"action": body.action})
    return {"ok": True}


@router.post("/volume")
async def volume(body: Volume, request: Request) -> dict[str, float]:
    try:
        level = await _music(request).set_volume(body.volume)
    except MusicError as exc:
        raise HTTPException(503, str(exc)) from exc
    await _audit(request, "volume", {"volume": level})
    return {"volume": level}


@router.get("/search")
async def search(
    term: Annotated[str, Query(min_length=1, max_length=120)], request: Request
) -> list[dict[str, Any]]:
    try:
        return await _music(request).client.search(term)
    except MusicError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/playlists")
async def playlists(request: Request) -> list[dict[str, Any]]:
    try:
        return await _music(request).client.playlists()
    except MusicError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/play")
async def play(body: Item, request: Request) -> dict[str, bool]:
    try:
        await _music(request).play_item(body.kind, body.id, body.title, None)
    except MusicError as exc:
        raise HTTPException(503, str(exc)) from exc
    await _audit(request, "play", body.model_dump())
    return {"ok": True}


@device_router.get("/stream/{name}.mp3")
async def stream(
    name: Annotated[str, Path(pattern=r"^[\w-]{1,80}$")], request: Request
) -> StreamingResponse:
    music = _music(request)
    if not music.serves(name):
        raise HTTPException(404, "Nicht (mehr) vorhanden")
    headers = {"Cache-Control": "no-store"}
    return StreamingResponse(music.client.stream(name), media_type="audio/mpeg", headers=headers)
