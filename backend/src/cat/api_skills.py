"""HTTP-Schnittstelle für Skills: ansehen, starten, pausieren, löschen (docs/skills.md).

Im Gespräch liest Cat vor, was es verstanden hat, und fragt nach. In der Verwaltung sieht der Nutzer
die Schritte selbst und speichert sie mit einem Klick.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from cat.api_learned import _same_origin, _state
from cat.auth import require_auth
from cat.skills.check import SkillError
from cat.skills.model import Plan, PythonStep, Skill, slots_of, walk
from cat.skills.service import SkillService

router = APIRouter(dependencies=[Depends(require_auth)])


class SkillEdit(BaseModel):
    enabled: bool


def _find(request: Request, skill_id: str) -> tuple[SkillService, Skill]:
    service = _state(request).skills
    skill = service.store.get(skill_id)
    if skill is None:
        raise HTTPException(404, "Diesen Skill gibt es nicht (mehr).")
    return service, skill


def _row(service: SkillService, skill: Skill) -> dict[str, Any]:
    describe = service.describer
    return {
        "id": skill.id,
        "name": skill.name,
        "phrases": skill.phrases,
        "starts": describe.starts(skill) if skill.steps else "",
        "steps": [describe.step(s) for s in skill.steps],
        "code": [s.code for s, _ in walk(skill.steps) if isinstance(s, PythonStep)],
        "wish": skill.wish,
        "origin": skill.origin,
        "status": skill.status,
        "running": service.is_running(skill.id),
        "edit": skill.model_dump(by_alias=True, include={"name", "phrases", "triggers", "steps"}),
        "needs_value": bool(slots_of(skill.phrases)),
        "runs": skill.runs,
        "last_run": skill.last_run,
        "last_error": skill.last_error,
    }


@router.get("/api/skills")
async def list_skills(request: Request) -> list[dict[str, Any]]:
    service = _state(request).skills
    return [_row(service, s) for s in service.store.all()]


@router.post("/api/skills")
async def create_skill(body: Plan, request: Request) -> dict[str, Any]:
    _same_origin(request)
    service = _state(request).skills
    try:
        return _row(service, await service.save_plan(body, None))
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.put("/api/skills/{skill_id}")
async def save_skill(skill_id: str, body: Plan, request: Request) -> dict[str, Any]:
    _same_origin(request)
    service, skill = _find(request, skill_id)
    try:
        return _row(service, await service.save_plan(body, skill))
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/skills/{skill_id}/run")
async def run_skill(skill_id: str, request: Request) -> dict[str, str]:
    _same_origin(request)
    service, skill = _find(request, skill_id)
    if slots_of(skill.phrases):
        raise HTTPException(409, "Dieser Skill braucht eine Angabe. Starte ihn im Gespräch.")
    return {"message": await service.run_now(skill, {}, None)}


@router.post("/api/skills/{skill_id}/stop")
async def stop_skill(skill_id: str, request: Request) -> dict[str, bool]:
    _same_origin(request)
    service, skill = _find(request, skill_id)
    return {"ok": await service.stop_run(skill.id)}


@router.patch("/api/skills/{skill_id}")
async def edit_skill(skill_id: str, body: SkillEdit, request: Request) -> dict[str, Any]:
    _same_origin(request)
    service, skill = _find(request, skill_id)
    try:
        await service.set_enabled(skill, body.enabled, source="ui")
    except SkillError as exc:
        raise HTTPException(409, str(exc)) from exc
    return _row(service, skill)


@router.delete("/api/skills/{skill_id}")
async def delete_skill(skill_id: str, request: Request) -> dict[str, bool]:
    _same_origin(request)
    service, skill = _find(request, skill_id)
    await service.delete(skill, source="ui")
    return {"ok": True}
