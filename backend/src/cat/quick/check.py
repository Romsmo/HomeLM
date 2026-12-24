"""Prüft eine Quick-Response, bevor sie gespeichert wird (docs/quick.md)."""

import re

from cat.devices.service import DeviceService
from cat.intents.text import FILLERS, tokenize
from cat.quick.model import Draft
from cat.quick.patterns import Pattern, PatternError, compile_pattern, example, required_slots
from cat.scripts.service import ScriptLibrary
from cat.skills.check import SkillError, compile_steps
from cat.skills.values import CLOCK_VARS, refs

_ANSWERS = frozenset("ja nein doch okay ok stopp stop halt abbrechen weiter leiser lauter".split())


def read_phrases(phrases: list[str]) -> list[Pattern]:
    """Satzmuster lesen. Wirft SkillError mit einer Erklärung."""
    out = []
    for phrase in phrases:
        try:
            pattern = compile_pattern(phrase)
        except PatternError as exc:
            raise SkillError(str(exc)) from exc
        words = [w for w in tokenize(example(pattern.nodes)) if w not in FILLERS]
        if pattern.weight < 3:
            raise SkillError(
                f"„{phrase}“ ist zu allgemein. Es braucht mindestens ein festes, eigenes Wort."
            )
        if set(words) <= _ANSWERS:
            raise SkillError(f"„{phrase}“ braucht Cat für Antworten auf Rückfragen.")
        out.append(pattern)
    return out


def _title(phrase: str) -> str:
    """Lesbarer Name aus dem ersten Satz: "Wirf [einen] (Würfel|Dobble)" wird "Wirf Würfel"."""
    text = re.sub(r"\[[^\[\]]*\]", " ", phrase)
    text = re.sub(r"\(([^()|]*)[^()]*\)", r"\1", text)
    text = " ".join(re.sub(r"[()\[\]|]", " ", text).split()).strip(" .!?")
    return (text[:1].upper() + text[1:])[:60] or phrase[:60]


def compile_draft(draft: Draft, devices: DeviceService, scripts: ScriptLibrary | None) -> Draft:
    """Übersetzter Entwurf (Geräte und Skripte als id). Wirft SkillError mit allen Fehlern."""
    patterns = read_phrases(draft.phrases)
    if not draft.replies and not draft.steps:
        raise SkillError("Es fehlt eine Antwort oder eine Aktion.")
    errors: list[str] = []
    # Nur was jeder Satz sicher liefert, darf vorkommen: Sonst bliebe mal ein Wert leer.
    given = set.intersection(*(required_slots(p.nodes) for p in patterns))
    known = {*CLOCK_VARS, *given}
    steps = compile_steps(draft.steps, devices, scripts, known, errors)
    open_ended = tuple(k[:-1] for k in known if k.endswith("*"))
    for reply in draft.replies:
        for name in sorted(refs(reply) - known):
            if not (open_ended and name.startswith(open_ended)):
                errors.append(f"In der Antwort „{reply}“ hat {{{name}}} keinen Wert.")
    if errors:
        raise SkillError(" ".join(dict.fromkeys(errors)))
    name = " ".join(draft.name.split()) or _title(draft.phrases[0])
    return draft.model_copy(update={"steps": steps, "name": name})
