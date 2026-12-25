"""Einen Plan prüfen und übersetzen: aus Namen werden Geräte-ids, aus Worten feste Befehle.

Nichts, was hier durchfällt, wird je gespeichert oder ausgeführt. Die Fehlertexte gehen an Claude
zurück, damit es den Plan verbessert.
"""

import re

from cat.devices.commands import DeviceError, is_controllable, normalize_command
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService
from cat.intents.text import FILLERS, fold, has_control_cue, tokenize
from cat.scripts.model import ScriptError
from cat.scripts.service import ScriptLibrary
from cat.skills.model import (
    MAX_DEPTH,
    MAX_STEPS,
    SLOT,
    AssistantStep,
    DeviceTrigger,
    GetStep,
    IfStep,
    Plan,
    PythonStep,
    RepeatStep,
    SayStep,
    SceneStep,
    ScriptStep,
    SetStep,
    Skill,
    Step,
    TimeTrigger,
    Trigger,
    WeatherStep,
    WriteStep,
    slots_of,
    walk,
)
from cat.skills.values import CLOCK_VARS, WEATHER_VARS, refs

_DEVICE_SLOT = re.compile(r"^\{(geraet\d?)\}$")
_RESERVED = frozenset(
    "ja nein stopp stop halt abbrechen weiter danke hallo hilfe leiser lauter pause "
    "mach mache schalte stelle starte start licht".split()
)


class SkillError(Exception):
    """Deutsche Meldung, die der Nutzer oder Claude sehen darf."""


def phrase_problem(phrase: str, devices: DeviceService) -> str | None:
    """Warum dieser Satz keinen Skill starten darf, sonst None. Er soll weder aus Versehen fallen
    noch einen normalen Gerätebefehl verdecken."""
    plain = SLOT.sub(" ", phrase)
    if re.search(r"[{}]", plain):
        return f"„{phrase}“ enthält einen unbekannten Platzhalter (nur {{zahl}} und {{text}})."
    words = [t for t in tokenize(plain) if t not in FILLERS]
    if not words or sum(map(len, words)) < 4 or set(words) <= _RESERVED:
        return f"„{phrase}“ ist zu kurz oder zu alltäglich als Startsatz."
    if len(SLOT.findall(phrase)) > 1:
        return f"„{phrase}“ hat mehr als einen Platzhalter."
    if devices.resolve_exact(plain) is not None:
        return f"„{phrase}“ heißt schon ein Gerät."
    if has_control_cue(plain) and devices.mentions_device(plain):
        return f"„{phrase}“ klingt wie ein Gerätebefehl."
    return None


def compile_steps(
    steps: list[Step],
    devices: DeviceService,
    scripts: ScriptLibrary | None,
    known: set[str],
    errors: list[str],
) -> list[Step]:
    """Prüft und übersetzt Schritte. `known`: Platzhalter, die es schon gibt, wird ergänzt.
    Ein Platzhalter wie {geraet} darf in `known` stehen und zählt dann auch als Gerät."""
    all_steps = list(walk(steps))
    if len(all_steps) > MAX_STEPS:
        errors.append(f"Zu viele Schritte ({len(all_steps)}, erlaubt {MAX_STEPS}).")
    if any(depth > MAX_DEPTH for _, depth in all_steps):
        errors.append(f"Zu tief verschachtelt (erlaubt {MAX_DEPTH} Ebenen).")
    if errors:
        return steps
    return _steps(steps, devices, scripts, known, errors)


def compile_plan(plan: Plan, devices: DeviceService, scripts: ScriptLibrary | None = None) -> Skill:
    """Geprüfter Skill aus einem Plan. Wirft SkillError mit allen Fehlern auf einmal."""
    errors: list[str] = []
    known = {*CLOCK_VARS, *slots_of(plan.phrases)}
    steps = compile_steps(plan.steps, devices, scripts, known, errors)
    if errors:
        raise SkillError(" ".join(dict.fromkeys(errors)))
    triggers = [t for t in (_trigger(t, devices, errors) for t in plan.triggers) if t]
    if triggers:
        by_id = {s.id: s for s in devices.specs}
        for step, _ in walk(steps):
            if not isinstance(step, SetStep):
                continue
            for device_id in step.device:
                if by_id[device_id].effective_risk == "high":
                    errors.append(
                        f"„{by_id[device_id].name}“ braucht jedes Mal eine Bestätigung und darf "
                        "deshalb nicht von selbst geschaltet werden."
                    )
        if slots_of(plan.phrases):
            errors.append("Ein Skill mit Auslöser kann keinen Platzhalter im Startsatz haben.")
    if errors:
        raise SkillError(" ".join(dict.fromkeys(errors)))
    return Skill(
        name=" ".join(plan.name.split()),
        phrases=[" ".join(p.split()).strip(" .!?") for p in plan.phrases if p.strip()],
        triggers=triggers,
        steps=steps,
    )


def _steps(
    steps: list[Step],
    devices: DeviceService,
    scripts: ScriptLibrary | None,
    known: set[str],
    errors: list[str],
) -> list[Step]:
    return [_step(s, devices, scripts, known, errors) for s in steps]


def device_slot(name: str) -> str | None:
    """ "{geraet}" -> "geraet": Das Gerät nennt der Nutzer erst im Satz."""
    found = _DEVICE_SLOT.match(name.strip())
    return found.group(1) if found else None


def _step(
    step: Step,
    devices: DeviceService,
    scripts: ScriptLibrary | None,
    known: set[str],
    errors: list[str],
) -> Step:
    match step:
        case SetStep():
            _need(step.command, known, errors)
            names = [step.device] if isinstance(step.device, str) else step.device
            specs: list[DeviceSpec] = []
            slots = [n for n in names if device_slot(n) in known]
            for name in names:
                if name in slots:
                    continue
                try:
                    by_id = devices.spec(name)
                    found = [by_id] if by_id else devices.resolve_many(name, control=True)
                except DeviceError as exc:
                    errors.append(str(exc))
                    continue
                specs += [s for s in found if s not in specs]
            command = step.command
            for spec in specs:
                if not is_controllable(spec.type):
                    errors.append(f"„{spec.name}“ lässt sich nur lesen.")
                elif not refs(step.command):
                    try:
                        command = normalize_command(spec, step.command)
                    except DeviceError as exc:
                        errors.append(str(exc))
            if not names:
                errors.append("Ein Schritt „set“ nennt kein Gerät.")
            ids = [*(s.id for s in specs), *slots]
            return step.model_copy(update={"device": ids, "command": command})
        case GetStep():
            known.add(step.into)
            if device_slot(step.device) in known:
                return step
            try:
                return step.model_copy(update={"device": devices.resolve(step.device).id})
            except DeviceError as exc:
                errors.append(str(exc))
        case SayStep():
            _need(step.text, known, errors)
        case AssistantStep():
            _need(step.command, known, errors)
        case WriteStep():
            _need(step.prompt, known, errors)
            known.add(step.into)
        case PythonStep():
            try:
                compile(step.code, "skill", "exec")  # nur Syntax, ausgeführt wird in der Sandbox
            except (SyntaxError, ValueError) as exc:
                errors.append(f"Der Python-Code ist fehlerhaft: {exc}.")
            known.add(step.into)
        case ScriptStep():
            step = _script(step, scripts, known, errors)
            # Ein zurückgegebenes dict füllt {ergebnis_...}: welche, zeigt erst der Lauf.
            known.update({step.into, f"{step.into}_*"})
        case WeatherStep():
            known.update(WEATHER_VARS)
        case SceneStep():
            exact = [s for s in devices.scenes.scenes if fold(s.name) == fold(step.name)]
            if len(exact) != 1:
                exact = devices.scenes.match(f"Szenario {step.name}")
            if len(exact) != 1:
                errors.append(f"Das Szenario „{step.name}“ gibt es nicht (oder nicht eindeutig).")
            else:
                return step.model_copy(update={"name": exact[0].name})
        case IfStep():
            _need(step.left, known, errors)
            _need(step.right, known, errors)
            then_known, else_known = set(known), set(known)
            branches = {
                "then": _steps(step.then, devices, scripts, then_known, errors),
                "otherwise": _steps(step.otherwise, devices, scripts, else_known, errors),
            }
            known |= then_known & else_known  # nur was in beiden Zweigen entsteht, gibt es danach
            return step.model_copy(update=branches)
        case RepeatStep():
            inner = _steps(step.steps, devices, scripts, known, errors)
            return step.model_copy(update={"steps": inner})
    return step


def _script(
    step: ScriptStep, scripts: ScriptLibrary | None, known: set[str], errors: list[str]
) -> ScriptStep:
    script = scripts.find(step.script) if scripts is not None else None
    if script is None:
        errors.append(f"Das Skript „{step.script}“ gibt es nicht.")
        return step
    try:
        params = {p.name: p for p in script.params}
    except ScriptError as exc:
        errors.append(str(exc))
        return step
    for name, value in step.args.items():
        _need(value, known, errors)
        if params and name not in params:
            errors.append(f"Das Skript „{script.name}“ kennt den Übergabewert „{name}“ nicht.")
    for param in params.values():
        if param.required and not step.args.get(param.name, "").strip():
            errors.append(f"Dem Skript „{script.name}“ fehlt der Übergabewert „{param.name}“.")
    return step.model_copy(update={"script": script.id})


def _need(text: str, known: set[str], errors: list[str]) -> None:
    open_ended = tuple(k[:-1] for k in known if k.endswith("*"))
    missing = {r for r in refs(text) - known if not (open_ended and r.startswith(open_ended))}
    if missing:
        names = ", ".join(f"{{{m}}}" for m in sorted(missing))
        errors.append(f"Der Platzhalter {names} hat an dieser Stelle noch keinen Wert.")


def _trigger(trigger: Trigger, devices: DeviceService, errors: list[str]) -> Trigger | None:
    if isinstance(trigger, TimeTrigger):
        return trigger
    assert isinstance(trigger, DeviceTrigger)
    try:
        return trigger.model_copy(update={"device": devices.resolve(trigger.device).id})
    except DeviceError as exc:
        errors.append(str(exc))
        return None
