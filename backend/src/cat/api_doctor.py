"""HTTP-Schnittstelle der Fehlerhilfe: Chat mit Claude, um Fehler zu beheben (docs/doctor.md)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from cat.api_learned import _same_origin, _state
from cat.auth import require_auth
from cat.doctor.service import DoctorError
from cat.state import AppState

router = APIRouter(prefix="/api/doctor", dependencies=[Depends(require_auth)])


class ChatText(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def _chat(state: AppState) -> dict[str, Any]:
    doctor = state.doctor
    budget = doctor.claude[1] if doctor.claude else None
    return {
        "busy": doctor.busy,
        "activity": doctor.activity,
        "blocked": doctor.unavailable(),
        "used": budget.used_today if budget else 0,
        "limit": budget.limit if budget else 0,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "text": m.text,
                "looked": m.looked,
                "report": m.report,
                "proposal": {
                    "status": m.proposal.status,
                    "steps": m.proposal.does,
                    "results": [{"ok": ok, "text": text} for ok, text in m.proposal.results],
                }
                if m.proposal
                else None,
            }
            for m in doctor.messages
        ],
    }


@router.get("")
async def chat(request: Request) -> dict[str, Any]:
    return _chat(_state(request))


@router.post("")
async def send(body: ChatText, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    if not body.text.strip():
        raise HTTPException(422, "Die Nachricht ist leer.")
    try:
        state.doctor.send(body.text)
    except DoctorError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _chat(state)


@router.delete("")
async def clear(request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    await state.doctor.clear()
    return _chat(state)


@router.post("/{message_id}/accept")
async def accept(message_id: str, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        await state.doctor.accept(message_id)
    except DoctorError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _chat(state)


@router.post("/{message_id}/reject")
async def reject(message_id: str, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        state.doctor.reject(message_id)
    except DoctorError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _chat(state)
