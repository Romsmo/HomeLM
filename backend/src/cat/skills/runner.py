"""Führt die Schritte eines Skills aus, oder spielt sie zur Probe durch (`dry`)."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime

from cat.devices.commands import DeviceError, normalize_command
from cat.devices.service import DeviceService
from cat.intents.scenes import SceneService
from cat.sandbox.client import SandboxClient, SandboxError
from cat.scripts.model import ScriptError
from cat.scripts.service import ScriptLibrary
from cat.skills.check import SkillError, device_slot
from cat.skills.model import (
    AssistantStep,
    GetStep,
    IfStep,
    PythonStep,
    RepeatStep,
    SayStep,
    SceneStep,
    ScriptStep,
    SetStep,
    Step,
    WaitStep,
    WeatherStep,
    WriteStep,
)
from cat.skills.values import clock_vars, compare, fill, weather_vars

log = logging.getLogger("cat.skills")

MAX_ACTIONS = 200  # je Lauf, Wiederholungen eingerechnet
MAX_VALUE = 2000
PYTHON_LIMIT_S = 15

Say = Callable[[str], Awaitable[None]]
Pause = Callable[[float], Awaitable[None]]


@dataclass
class Run:
    """Ein Lauf: Werte, gesagte Texte und was unterwegs schiefging."""

    say: Say
    pause: Pause
    values: dict[str, str] = field(default_factory=dict)
    dry: bool = False
    problems: list[str] = field(default_factory=list)
    actions: int = 0
    room: str | None = None
    # Geräte aus dem Satz: Platzhalter -> ids (Quick-Response mit {geraet})
    devices: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Runner:
    devices: DeviceService
    scenes: SceneService
    sandbox: SandboxClient | None
    weather: Callable[[], dict[str, object] | None]
    write: Callable[[str], Awaitable[str]]
    # Alltagsfunktionen (Befehl, Raum), von AppState gesetzt. None = nicht verstanden.
    assistant: Callable[[str, str | None], Awaitable[str | None]] | None = None
    # Probe desselben Befehls ohne Wirkung: was dagegen spricht, sonst None.
    check_assistant: Callable[[str], Awaitable[str | None]] | None = None
    scripts: ScriptLibrary | None = None
    now: Callable[[], datetime] = lambda: datetime.now().astimezone()

    async def run(self, steps: list[Step], run: Run) -> None:
        for step in steps:
            run.actions += 1
            if run.actions > MAX_ACTIONS:
                raise SkillError("Der Skill macht zu viele Schritte, ich habe ihn beendet.")
            run.values.update(clock_vars(self.now()))
            await self._step(step, run)

    async def _step(self, step: Step, run: Run) -> None:
        match step:
            case SetStep():
                await self._set(step, run)
            case GetStep():
                await self._get(step, run)
            case SayStep():
                await run.say(fill(step.text, run.values, spoken=True))
            case WaitStep():
                if not run.dry:
                    await run.pause(step.seconds)
            case SceneStep():
                await self._scene(step, run)
            case WeatherStep():
                data = self.weather()
                if data is None:
                    raise SkillError("Die Wetterdaten fehlen gerade.")
                run.values.update(weather_vars(data))
            case AssistantStep():
                await self._assist(step, run)
            case PythonStep():
                run.values[step.into] = await self._python(step, run)
            case ScriptStep():
                await self._script(step, run)
            case WriteStep():
                if run.dry:
                    run.values[step.into] = "(Text)"
                else:
                    text = await self.write(fill(step.prompt, run.values))
                    run.values[step.into] = text[:MAX_VALUE]
            case IfStep():
                await self._branch(step, run)
            case RepeatStep():
                for _ in range(1 if run.dry else step.times):
                    await self.run(step.steps, run)

    async def _branch(self, step: IfStep, run: Run) -> None:
        hit = compare(fill(step.left, run.values), step.op, fill(step.right, run.values))
        taken, other = (step.then, step.otherwise) if hit else (step.otherwise, step.then)
        if run.dry:
            # Zur Probe auch den anderen Zweig durchspielen, sonst fiele ein Fehler darin erst auf,
            # wenn die Bedingung einmal zutrifft. Seine Texte zählen nicht.
            async def silent(_: str) -> None: ...

            shadow = Run(
                silent,
                run.pause,
                dict(run.values),
                True,
                run.problems,
                run.actions,
                run.room,
                run.devices,
            )
            await self.run(other, shadow)
        await self.run(taken, run)

    async def _set(self, step: SetStep, run: Run) -> None:
        command = fill(step.command, run.values)
        names = [step.device] if isinstance(step.device, str) else step.device
        ids = [i for n in names for i in self._ids(n, run)]
        for device_id in ids:
            spec = next((s for s in self.devices.specs if s.id == device_id), None)
            if spec is None:
                run.problems.append(f"Das Gerät {device_id} gibt es nicht mehr.")
                continue
            try:
                if run.dry:
                    # Der Wert eines Platzhalters ist bei der Probe nur ein Beispiel.
                    if command == step.command:
                        normalize_command(spec, command)
                    continue
                await self.devices.command(spec.id, command, source="skill")
            except DeviceError as exc:
                if spec.effective_risk == "high":
                    # Eine abgelehnte Tür beendet den Lauf: Der Rest baut womöglich darauf auf.
                    raise SkillError(str(exc)) from exc
                run.problems.append(str(exc))

    @staticmethod
    def _ids(name: str, run: Run) -> list[str]:
        slot = device_slot(name)
        return run.devices.get(slot, []) if slot else [name]

    async def _get(self, step: GetStep, run: Run) -> None:
        ids = self._ids(step.device, run)
        if run.dry and not ids:  # {geraet}: Welches, steht erst im Satz des Nutzers
            run.values[step.into] = "an"
            return
        spec = next((s for s in self.devices.specs if s.id in ids), None)
        if spec is None:
            raise SkillError(f"Das Gerät {step.device} gibt es nicht mehr.")
        # Nicht get_state(): "mach es wieder aus" soll nie ein nur abgelesenes Gerät meinen.
        info = await self.devices.refresh_one(spec)
        if info.state is None or not info.online:
            if run.dry:
                run.values[step.into] = ""
                return
            raise SkillError(f"{info.name} meldet gerade keinen Wert.")
        words = {"ON": "an", "OFF": "aus", "OPEN": "offen", "CLOSED": "zu"}
        run.values[step.into] = words.get(info.state.upper(), info.state)

    async def _scene(self, step: SceneStep, run: Run) -> None:
        scene = next((s for s in self.devices.scenes.scenes if s.name == step.name), None)
        if scene is None:
            run.problems.append(f"Das Szenario {step.name} gibt es nicht mehr.")
        elif not run.dry:
            try:
                await self.scenes.start(scene, source="skill")
            except DeviceError as exc:
                run.problems.append(str(exc))

    async def _assist(self, step: AssistantStep, run: Run) -> None:
        command = fill(step.command, run.values)
        if run.dry:
            # Mit Platzhalter ist der Wert bei der Probe nur ein Beispiel (wie bei _set).
            if command == step.command and self.check_assistant:
                if problem := await self.check_assistant(command):
                    raise SkillError(problem)
            return
        reply = await self.assistant(command, run.room) if self.assistant else None
        if reply is None:
            run.problems.append(f"„{command}“ habe ich nicht verstanden.")
        else:
            await run.say(reply)

    async def _script(self, step: ScriptStep, run: Run) -> None:
        script = self.scripts.get(step.script) if self.scripts else None
        if self.scripts is None or script is None:
            raise SkillError("Das Python-Skript gibt es nicht mehr.")
        args = {name: fill(value, run.values) for name, value in step.args.items()}
        try:
            result = await self.scripts.run(script.code, args)
        except ScriptError as exc:
            log.info("Skript %s: %s", script.name, exc)
            raise SkillError(f"Skript „{script.name}“: {exc}") from exc
        run.values[step.into] = result.text
        for name, value in result.fields.items():
            run.values[f"{step.into}_{name}"] = value

    async def _python(self, step: PythonStep, run: Run) -> str:
        if self.sandbox is None:
            raise SkillError("Die Code-Sandbox ist ausgeschaltet.")
        data = json.dumps(run.values, ensure_ascii=False)
        code = f"import json\ndaten = json.loads({data!r})\n{step.code}"
        try:
            result = await self.sandbox.run(code, PYTHON_LIMIT_S)
        except SandboxError as exc:
            raise SkillError(str(exc)) from exc
        if not result.ok:
            log.info("Python-Schritt fehlgeschlagen: %s", result.stderr[-500:])
            if result.timed_out:
                raise SkillError("Die Berechnung hat zu lange gedauert.")
            detail = f" {result.stderr.strip()[-400:]}" if run.dry else ""
            raise SkillError(f"Die Berechnung ist fehlgeschlagen.{detail}")
        return result.stdout.strip()[:MAX_VALUE]


async def dry_run(runner: Runner, steps: list[Step], values: dict[str, str]) -> list[str]:
    """Probelauf: rechnet und liest wirklich, schaltet, wartet und spricht aber nicht. Gibt die
    Texte zurück, die der Skill jetzt sagen würde. Wirft SkillError, wenn etwas nicht geht."""
    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    async def pause(_: float) -> None: ...

    run = Run(say, pause, dict(values), dry=True)
    try:
        await asyncio.wait_for(runner.run(steps, run), 90)
    except TimeoutError:
        raise SkillError("Der Probelauf hat zu lange gedauert.") from None
    if run.problems:
        raise SkillError(" ".join(dict.fromkeys(run.problems)))
    return said
