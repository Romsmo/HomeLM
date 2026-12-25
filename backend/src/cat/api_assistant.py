"""HTTP-Schnittstelle für Timer, Wecker, Erinnerungen und Listen (Widgets der Oberfläche)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from cat.api_learned import _same_origin, _state
from cat.auth import require_auth

router = APIRouter(
    prefix="/api/assistant", dependencies=[Depends(require_auth), Depends(_same_origin)]
)


class ListItem(BaseModel):
    list: str = Field(max_length=200)
    item: str = Field(max_length=200)


@router.delete("/clock/{entry_id}")
async def remove_entry(entry_id: str, request: Request) -> dict[str, bool]:
    state = _state(request)
    clock = state.assistant.clock
    found = [e for e in clock.entries if e.id == entry_id]
    if not found:
        raise HTTPException(404, "Das gibt es nicht (mehr).")
    name = clock.name(found[0])
    await clock.remove(found)
    await state.audit.record("assistant.remove", {"name": name}, "gelöscht", source="ui")
    return {"ok": True}


@router.post("/silence")
async def silence(request: Request) -> dict[str, bool]:
    """Beendet das Klingeln, auch am Echo."""
    state = _state(request)
    rang = await state.assistant.clock.silence()
    await state.audit.record("assistant.ring_stop", {}, "gestoppt" if rang else "-", source="ui")
    return {"ok": True}


@router.post("/lists/remove")
async def remove_item(item: ListItem, request: Request) -> dict[str, bool]:
    state = _state(request)
    if not await state.assistant.lists.drop(item.list, item.item):
        raise HTTPException(404, "Das steht nicht (mehr) auf der Liste.")
    await state.assistant.publish()
    await state.audit.record("assistant.list", item.model_dump(), "gestrichen", source="ui")
    return {"ok": True}


@router.post("/lists/add")
async def add_item(item: ListItem, request: Request) -> dict[str, str]:
    state = _state(request)
    text = " ".join(item.item.split())
    if not text or not item.list.strip():
        raise HTTPException(422, "Der Eintrag ist leer.")
    reply = await state.assistant.lists.add(" ".join(item.list.split()), [text])
    await state.assistant.publish()
    await state.audit.record("assistant.list", item.model_dump(), reply, source="ui")
    return {"message": reply}
