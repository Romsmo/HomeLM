"""HTTP-Schnittstelle für Python-Skripte: anlegen, ändern, ausprobieren, löschen."""

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from cat.api_learned import _same_origin, _state
from cat.auth import require_auth
from cat.scripts.model import MAX_CODE, Script, ScriptError, params_of
from cat.state import AppState

router = APIRouter(dependencies=[Depends(require_auth)])


class ScriptEdit(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)
    code: str = Field(min_length=1, max_length=MAX_CODE)


class ScriptTrial(BaseModel):
    code: str = Field(min_length=1, max_length=MAX_CODE)
    args: dict[str, str] = Field(default_factory=dict, max_length=20)


def _row(state: AppState, script: Script) -> dict[str, Any]:
    return {
        "id": script.id,
        "name": script.name,
        "description": script.description,
        "code": script.code,
        "origin": script.origin,
        "params": [asdict(p) for p in script.params],
        "updated": script.updated,
        "used_by": state.quick.users_of(script),
    }


def _find(state: AppState, script_id: str) -> Script:
    script = state.scripts.get(script_id)
    if script is None:
        raise HTTPException(404, "Dieses Skript gibt es nicht (mehr).")
    return script


async def _save(state: AppState, script: Script) -> dict[str, Any]:
    script.name = " ".join(script.name.split())
    try:
        state.scripts.check(script)
        broken = state.quick.broken_by(script)
        if broken:
            raise ScriptError(
                f"Mit diesen Übergabewerten funktioniert „{broken[0]}“ nicht mehr. Passe erst den "
                "Aufruf dort an, oder gib dem neuen Übergabewert eine Vorgabe."
            )
        state.scripts.put(script)
    except ScriptError as exc:
        raise HTTPException(409, str(exc)) from exc
    await state.audit.record("script_save", {"name": script.name}, "gespeichert", source="ui")
    return _row(state, script)


@router.get("/api/scripts")
async def list_scripts(request: Request) -> dict[str, Any]:
    state = _state(request)
    sandbox = state.scripts.sandbox
    return {
        "scripts": [_row(state, s) for s in state.scripts.all()],
        "sandbox": sandbox is not None and sandbox.is_alive(),
    }


@router.post("/api/scripts")
async def create_script(body: ScriptEdit, request: Request) -> dict[str, Any]:
    _same_origin(request)
    return await _save(_state(request), Script(**body.model_dump()))


@router.put("/api/scripts/{script_id}")
async def update_script(script_id: str, body: ScriptEdit, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    return await _save(state, _find(state, script_id).model_copy(update=body.model_dump()))


@router.delete("/api/scripts/{script_id}")
async def delete_script(script_id: str, request: Request) -> dict[str, bool]:
    _same_origin(request)
    state = _state(request)
    script = _find(state, script_id)
    if users := state.quick.users_of(script):
        raise HTTPException(409, f"„{script.name}“ wird noch von „{users[0]}“ benutzt.")
    state.scripts.delete(script_id)
    await state.audit.record("script_delete", {"name": script.name}, "gelöscht", source="ui")
    return {"ok": True}


@router.post("/api/scripts/params")
async def read_params(body: ScriptTrial, request: Request) -> dict[str, Any]:
    """Übergabewerte aus noch nicht gespeichertem Code lesen (ohne ihn auszuführen)."""
    _same_origin(request)
    try:
        return {"params": [asdict(p) for p in params_of(body.code)], "error": None}
    except ScriptError as exc:
        return {"params": [], "error": str(exc)}


@router.post("/api/scripts/run")
async def run_script(body: ScriptTrial, request: Request) -> dict[str, Any]:
    """Probelauf in der Sandbox, auch für noch nicht gespeicherten Code."""
    _same_origin(request)
    state = _state(request)
    try:
        result = await state.scripts.run(body.code, body.args)
    except ScriptError as exc:
        return {"ok": False, "text": str(exc), "fields": {}, "printed": "", "duration_ms": 0}
    return {"ok": True, **asdict(result)}
