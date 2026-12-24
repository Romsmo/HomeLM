"""Welche Stufe einen Satz beantworten würde (Verwaltung und Fehlerhilfe). Führt nichts aus."""

from typing import TYPE_CHECKING

from cat.intents import smalltalk
from cat.skills.speech import match_start

if TYPE_CHECKING:
    from cat.state import AppState


async def who_answers(state: "AppState", text: str) -> dict[str, str]:
    text = text.strip()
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
