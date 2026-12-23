"""Skills in Worten: So liest Cat vor, was es verstanden hat, bevor es etwas speichert."""

from cat.devices.commands import describe_command
from cat.devices.service import DeviceService
from cat.intents.replies import join_names
from cat.skills.model import (
    WEEKDAYS,
    AssistantStep,
    GetStep,
    IfStep,
    PythonStep,
    RepeatStep,
    SayStep,
    SceneStep,
    SetStep,
    Skill,
    Step,
    TimeTrigger,
    Trigger,
    WaitStep,
    WeatherStep,
    WriteStep,
)
from cat.skills.values import refs

_DAY_NAMES = dict(
    zip(
        WEEKDAYS,
        ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"),
        strict=True,
    )
)
_OPS = {"==": "gleich", "!=": "nicht gleich", "<": "unter", "<=": "höchstens", ">": "über",
        ">=": "mindestens"}  # fmt: skip
_STATE_WORDS = {"on": "an", "off": "aus", "open": "offen", "closed": "zu"}


def _duration(seconds: float) -> str:
    if seconds < 90:
        n = f"{seconds:g}".replace(".", ",")
        return f"{n} Sekunde{'' if seconds == 1 else 'n'}"
    minutes = seconds / 60
    if minutes < 90:
        return f"{f'{minutes:.3g}'.replace('.', ',')} Minuten"
    return f"{f'{minutes / 60:.3g}'.replace('.', ',')} Stunden"


def _spoken(text: str) -> str:
    """Platzhalter vorlesbar machen: "{wetter_lage}" wird zu "[wetter lage]"."""
    for name in refs(text):
        text = text.replace(f"{{{name}}}", f"[{name.replace('_', ' ')}]")
    return text


class Describer:
    def __init__(self, devices: DeviceService) -> None:
        self._devices = devices

    def _name(self, device_id: str) -> str:
        spec = next((s for s in self._devices.specs if s.id == device_id), None)
        return spec.name if spec else f"{device_id} (gibt es nicht mehr)"

    def step(self, step: Step) -> str:
        match step:
            case SetStep():
                ids = [step.device] if isinstance(step.device, str) else step.device
                specs = [s for i in ids for s in self._devices.specs if s.id == i]
                names = join_names([self._name(i) for i in ids])
                if not specs or refs(step.command):
                    return f"{names} auf {_spoken(step.command)} stellen"
                what = describe_command(specs[0], step.command)
                text = what.replace(f"'{specs[0].name}'", names)
                if any(s.effective_risk == "high" for s in specs):
                    text += " (da frage ich jedes Mal nach)"
                return text
            case GetStep():
                return f"{self._name(step.device)} ablesen"
            case SayStep():
                return f"„{_spoken(step.text)}“ sagen"
            case WaitStep():
                return f"{_duration(step.seconds)} warten"
            case SceneStep():
                return f"das Szenario {step.name} starten"
            case WeatherStep():
                return "das Wetter nachsehen"
            case AssistantStep():
                return f"„{_spoken(step.command)}“ ausführen"
            case PythonStep():
                return step.note or "etwas berechnen"
            case WriteStep():
                return f"mir einen Text ausdenken ({_spoken(step.prompt)})"
            case IfStep():
                condition = (
                    f"{_spoken(step.left)} {_OPS[step.op]} "
                    f"{_STATE_WORDS.get(step.right.lower(), _spoken(step.right))}"
                )
                text = f"falls {condition}: {self.steps(step.then) or 'nichts tun'}"
                if step.otherwise:
                    text += f", sonst: {self.steps(step.otherwise)}"
                return text
            case RepeatStep():
                return f"{step.times} Mal: {self.steps(step.steps)}"
        raise AssertionError(step)

    def steps(self, steps: list[Step]) -> str:
        return ", dann ".join(self.step(s) for s in steps)

    def trigger(self, trigger: Trigger) -> str:
        if isinstance(trigger, TimeTrigger):
            days = sorted(set(trigger.days), key=WEEKDAYS.index)
            if not days or len(days) == 7:
                when = "jeden Tag"
            elif days == list(WEEKDAYS[:5]):
                when = "von Montag bis Freitag"
            elif days == list(WEEKDAYS[5:]):
                when = "am Wochenende"
            else:
                when = "jeden " + join_names([_DAY_NAMES[d] for d in days])
            return f"{when} um {trigger.at} Uhr"
        value = _STATE_WORDS.get(trigger.value.lower(), trigger.value)
        name = self._name(trigger.device)
        if trigger.op == "==":
            return f"sobald {name} auf {value} wechselt"
        return f"sobald {name} {_OPS[trigger.op]} {value} ist"

    def starts(self, skill: Skill) -> str:
        """Wann der Skill läuft: Startsätze und Auslöser."""
        parts = [self.trigger(t) for t in skill.triggers]
        if skill.phrases:
            said = " oder ".join(f"„{p}“" for p in skill.phrases)
            parts.append(f"wenn du {_spoken(said)} sagst")
        return " und ".join(parts) or f"wenn du „Starte {skill.name}“ sagst"

    def skill(self, skill: Skill) -> str:
        starts = self.starts(skill)
        return f"{starts[0].upper()}{starts[1:]}: {self.steps(skill.steps)}."
