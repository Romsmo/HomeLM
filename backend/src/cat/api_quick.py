"""HTTP-Schnittstelle für Quick-Responses und den Chat mit Claude dazu (docs/quick.md)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from cat.api_learned import _same_origin, _state
from cat.auth import require_auth
from cat.intents import smalltalk
from cat.quick.coach import Message, Proposal
from cat.quick.model import Draft, Entry, Reply
from cat.quick.patterns import Match
from cat.scripts.model import ScriptError
from cat.skills.check import SkillError
from cat.skills.speech import match_start
from cat.state import AppState

router = APIRouter(dependencies=[Depends(require_auth)])


class Enabled(BaseModel):
    enabled: bool


class Sentence(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class ChatText(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class BuiltinEdit(BaseModel):
    off: list[str] = Field(default_factory=list, max_length=20)
    creative: bool = True
    replies: dict[str, list[Reply]] = Field(default_factory=dict, max_length=20)


class Variant(BaseModel):
    where: str = Field(max_length=40)
    text: str = Field(max_length=300)


def _row(state: AppState, entry: Entry) -> dict[str, Any]:
    data = entry.model_dump(by_alias=True, exclude={"banned"})
    data["does"] = state.quick.describe(entry.steps)
    data["needs_value"] = any("{" in p for p in entry.phrases)
    return data


def _find(state: AppState, entry_id: str) -> Entry:
    entry = state.quick.store.get(entry_id)
    if entry is None:
        raise HTTPException(404, "Diesen Eintrag gibt es nicht (mehr).")
    return entry


@router.get("/api/quick")
async def overview(request: Request) -> dict[str, Any]:
    state = _state(request)
    return {
        "enabled": state.quick.enabled,
        "entries": [_row(state, e) for e in state.quick.store.all()],
        "builtin": state.quick.builtin_view(),
    }


@router.post("/api/quick")
async def create(body: Draft, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        return _row(state, await state.quick.save(body))
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put("/api/quick/builtin")
async def save_builtin(body: BuiltinEdit, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        await state.quick.save_builtin(body.off, body.creative, body.replies)
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc
    return state.quick.builtin_view()


@router.post("/api/quick/variants/delete")
async def drop_variant(body: Variant, request: Request) -> dict[str, bool]:
    _same_origin(request)
    if not _state(request).quick.drop_variant(body.where, body.text):
        raise HTTPException(404, "Diese Formulierung gibt es nicht (mehr).")
    return {"ok": True}


@router.post("/api/quick/test")
async def test_sentence(body: Sentence, request: Request) -> dict[str, str]:
    """Wer würde diesen Satz beantworten? Führt nichts aus."""
    _same_origin(request)
    state = _state(request)
    text = body.text.strip()
    active = [s for s in state.skills.store.all() if s.status == "active"]
    if state.skills.enabled and (skill := match_start(text, active)):
        return {"stage": "quick", "by": f"Skill „{skill[0].name}“", "detail": ""}
    if state.quick.enabled and (found := state.quick.find(text)):
        entry, got = found
        values = ", ".join(f"{k} = {v}" for k, v in got.values.items())
        return {"stage": "quick", "by": f"Eigener Eintrag „{entry.name}“", "detail": values}
    if state.settings.assistant and await state.assistant.check(text) is None:
        return {"stage": "quick", "by": "Eingebaute Alltagsfunktion", "detail": ""}
    if plan := state.quick.preview_house(text):
        return {"stage": "quick", "by": plan[0], "detail": plan[1]}
    if state.learner.enabled and state.learner.match(text) is not None:
        return {"stage": "quick", "by": "Gelernter Kurzbefehl", "detail": ""}
    if state.quick.on("smalltalk") and smalltalk.answer(text) is not None:
        return {"stage": "quick", "by": "Danke, Hallo und Ähnliches", "detail": ""}
    return {
        "stage": "ki",
        "by": "Die KI",
        "detail": "Keine Quick-Response passt genau. Das lokale Modell antwortet, bei schweren "
        "Fragen Claude.",
    }


@router.put("/api/quick/{entry_id}")
async def update(entry_id: str, body: Draft, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        return _row(state, await state.quick.save(body, _find(state, entry_id)))
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.patch("/api/quick/{entry_id}")
async def enable(entry_id: str, body: Enabled, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    entry = _find(state, entry_id)
    entry.enabled = body.enabled
    state.quick.store.put(entry)
    return _row(state, entry)


@router.delete("/api/quick/{entry_id}")
async def delete(entry_id: str, request: Request) -> dict[str, bool]:
    _same_origin(request)
    state = _state(request)
    await state.quick.delete(_find(state, entry_id))
    return {"ok": True}


@router.post("/api/quick/{entry_id}/run")
async def run(entry_id: str, request: Request) -> dict[str, str]:
    """Führt den Eintrag wirklich aus, wie nach dem gesprochenen Satz."""
    _same_origin(request)
    state = _state(request)
    entry = _find(state, entry_id)
    if any("{" in p for p in entry.phrases):
        raise HTTPException(409, "Dieser Eintrag braucht eine Angabe. Sag den Satz im Chat.")
    return {"message": await state.quick.run(entry, Match(), None)}


# --- Chat mit Claude ------------------------------------------------------------------------------


def _proposal(state: AppState, proposal: Proposal) -> dict[str, Any]:
    return {
        "status": proposal.status,
        "entries": [
            {
                "name": e.name,
                "phrases": e.phrases,
                "replies": e.replies,
                "does": state.coach.describe(e, proposal),
                "trial": proposal.trials.get(e.name, ""),
            }
            for e in proposal.entries
        ],
        "scripts": [
            {
                "name": s.name,
                "description": s.description,
                "code": s.code,
                "trial": proposal.trials.get(s.name, ""),
            }
            for s in proposal.scripts
        ],
        "delete": [e.name for e in proposal.delete],
    }


def _message(state: AppState, message: Message) -> dict[str, Any]:
    return {
        "id": message.id,
        "role": message.role,
        "text": message.text,
        "proposal": _proposal(state, message.proposal) if message.proposal else None,
    }


def _chat(state: AppState) -> dict[str, Any]:
    coach = state.coach
    budget = coach.claude[1] if coach.claude else None
    return {
        "busy": coach.busy,
        "blocked": coach.unavailable(),
        "used": budget.used_today if budget else 0,
        "limit": budget.limit if budget else 0,
        "messages": [_message(state, m) for m in coach.messages],
    }


@router.get("/api/quick-chat")
async def chat(request: Request) -> dict[str, Any]:
    return _chat(_state(request))


@router.post("/api/quick-chat")
async def chat_send(body: ChatText, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        state.coach.send(body.text)
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _chat(state)


@router.delete("/api/quick-chat")
async def chat_clear(request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    await state.coach.clear()
    return _chat(state)


@router.post("/api/quick-chat/{message_id}/{verdict}")
async def chat_decide(message_id: str, verdict: str, request: Request) -> dict[str, Any]:
    _same_origin(request)
    state = _state(request)
    try:
        if verdict == "accept":
            await state.coach.accept(message_id)
        elif verdict == "reject":
            state.coach.reject(message_id)
        else:
            raise HTTPException(404, "Das gibt es nicht.")
    except (SkillError, ScriptError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return _chat(state)
