"""HTTP-Schnittstelle für ESPHome-Satelliten: verwalten, einstellen, Antworten abholen."""

from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, SecretStr

from cat.auth import require_auth
from cat.esphome.entities import DeviceOffline, EntityError
from cat.esphome.hub import EsphomeHub
from cat.esphome.link import DeviceLink
from cat.esphome.store import DEFAULT_PORT, EsphomeDevice, StoreError
from cat.state import AppState


def _same_origin(request: Request) -> None:
    if request.method == "GET":
        return
    origin = request.headers.get("origin")
    if origin is not None and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Fremder Ursprung")


router = APIRouter(
    prefix="/api/esphome", dependencies=[Depends(require_auth), Depends(_same_origin)]
)
# Ohne Sitzungs-Cookie: Das Gerät kann sich nicht anmelden, siehe AudioShelf.
audio_router = APIRouter(prefix="/api/esphome")


class NewDevice(BaseModel):
    id: str
    name: str = ""
    room: str
    host: str
    port: int = DEFAULT_PORT
    key: SecretStr


class DeviceChanges(BaseModel):
    name: str | None = None
    room: str | None = None
    host: str | None = None
    port: int | None = None
    key: SecretStr | None = None


class WakeWords(BaseModel):
    active: list[str]


class EntityValue(BaseModel):
    value: Any = None


class Announcement(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def _hub(request: Request) -> EsphomeHub:
    hub: EsphomeHub | None = request.app.state.esphome
    if hub is None:
        raise HTTPException(503, "ESPHome-Satelliten sind ausgeschaltet (CAT_ESPHOME)")
    return hub


def _link(device_id: str, request: Request) -> DeviceLink:
    link = _hub(request).links.get(device_id)
    if link is None:
        raise HTTPException(404, "Diesen Satelliten gibt es nicht.")
    return link


async def _audit(request: Request, tool: str, params: dict[str, Any], result: str) -> None:
    state: AppState = request.app.state.cat
    await state.audit.record(tool, params, result, source="ui")


@audio_router.get("/audio/{token}.wav")
async def audio(token: str, request: Request) -> StreamingResponse:
    stream = _hub(request).shelf.take(token)
    if stream is None:
        raise HTTPException(404, "Nicht (mehr) vorhanden")
    return StreamingResponse(
        stream.wav(), media_type="audio/wav", headers={"Cache-Control": "no-store"}
    )


@router.get("")
async def list_devices(request: Request) -> dict[str, Any]:
    hub = _hub(request)
    return {"devices": [link.status() for link in hub.links.values()], "error": hub.error}


@router.post("", status_code=201)
async def create_device(body: NewDevice, request: Request) -> dict[str, Any]:
    device = EsphomeDevice(body.id, body.name, body.room, body.host, body.port)
    try:
        await _hub(request).create(device, body.key.get_secret_value())
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from exc
    await _audit(request, "esphome_create", body.model_dump(exclude={"key"}), "angelegt")
    return _link(body.id, request).status()


@router.patch("/{device_id}")
async def change_device(device_id: str, body: DeviceChanges, request: Request) -> dict[str, Any]:
    _link(device_id, request)
    changes = body.model_dump(exclude={"key"}, exclude_none=True)
    try:
        await _hub(request).change(
            device_id, changes, body.key.get_secret_value() if body.key else None
        )
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from exc
    params = {"id": device_id, **changes, "new_key": body.key is not None}
    await _audit(request, "esphome_change", params, "geändert")
    return _link(device_id, request).status()


@router.delete("/{device_id}")
async def remove_device(device_id: str, request: Request) -> dict[str, bool]:
    try:
        removed = await _hub(request).remove(device_id)
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not removed:
        raise HTTPException(404, "Diesen Satelliten gibt es nicht.")
    await _audit(request, "esphome_remove", {"id": device_id}, "entfernt")
    return {"ok": True}


@router.put("/{device_id}/wake-words")
async def set_wake_words(device_id: str, body: WakeWords, request: Request) -> dict[str, Any]:
    link = _link(device_id, request)
    try:
        await link.set_wake_words(body.active)
    except EntityError as exc:
        raise HTTPException(422, str(exc)) from exc
    except DeviceOffline as exc:
        raise HTTPException(503, str(exc)) from exc
    await _audit(request, "esphome_wake_words", {"id": device_id, "active": body.active}, "gesetzt")
    return link.status()


@router.get("/{device_id}/entities")
async def list_entities(device_id: str, request: Request) -> dict[str, Any]:
    try:
        return {"entities": _link(device_id, request).entities()}
    except DeviceOffline as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/{device_id}/entities/{key}")
async def set_entity(
    device_id: str, key: str, body: EntityValue, request: Request
) -> dict[str, bool]:
    try:
        name = _link(device_id, request).set_entity(key, body.value)
    except EntityError as exc:
        raise HTTPException(422, str(exc)) from exc
    except DeviceOffline as exc:
        raise HTTPException(503, str(exc)) from exc
    params = {"id": device_id, "entity": name, "value": body.value}
    await _audit(request, "esphome_set", params, "gesendet")
    return {"ok": True}


@router.post("/{device_id}/announce")
async def announce(device_id: str, body: Announcement, request: Request) -> dict[str, bool]:
    link = _link(device_id, request)
    try:
        played = await link.announce(body.text)
    except DeviceOffline as exc:
        raise HTTPException(503, str(exc)) from exc
    await _audit(request, "esphome_announce", {"id": device_id, "text": body.text}, str(played))
    return {"ok": played}
