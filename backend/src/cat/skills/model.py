"""Datenmodell der Skills: kleine Abläufe aus festen Schritten (docs/skills.md).

Ein Skill ist bewusst kein freies Programm. Schalten, Lesen und Warten sind feste Schritte, die Cat
selbst ausführt (mit Allowlist, Risikostufen und Bestätigung). Freier Code steckt nur im Schritt
`python` und läuft ausschließlich in der Sandbox ohne Netzwerk und ohne Zugriff auf Geräte.
"""

import re
import time
import uuid
from collections.abc import Iterator
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_STEPS = 30  # alle Ebenen zusammen
MAX_DEPTH = 3
MAX_WAIT_S = 2 * 3600
MAX_REPEAT = 20
WEEKDAYS = ("mo", "di", "mi", "do", "fr", "sa", "so")
_VAR = r"^[a-z][a-z0-9_]{0,30}$"

Op = Literal["==", "!=", "<", "<=", ">", ">="]
Status = Literal["active", "paused", "wish"]
Origin = Literal["local", "claude"]


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore")


class SetStep(_Base):
    do: Literal["set"]
    device: str | list[str]  # im Plan Namen, im gespeicherten Skill ids
    command: str = Field(max_length=40)

    @field_validator("command", mode="before")
    @classmethod
    def _text(cls, value: object) -> object:
        return str(value) if isinstance(value, int | float) else value


class GetStep(_Base):
    do: Literal["get"]
    device: str
    into: str = Field(pattern=_VAR)


class SayStep(_Base):
    do: Literal["say"]
    text: str = Field(min_length=1, max_length=600)


class WaitStep(_Base):
    do: Literal["wait"]
    seconds: float = Field(gt=0, le=MAX_WAIT_S)


class SceneStep(_Base):
    do: Literal["scene"]
    name: str = Field(min_length=1, max_length=100)


class WeatherStep(_Base):
    do: Literal["weather"]


class AssistantStep(_Base):
    """Ein gesprochener Befehl an die Alltagsfunktionen (Timer, Listen, ..., docs/assistant.md)."""

    do: Literal["assistant"]
    command: str = Field(min_length=1, max_length=300)


class PythonStep(_Base):
    do: Literal["python"]
    code: str = Field(min_length=1, max_length=12_000)
    into: str = Field(pattern=_VAR)
    note: str = Field(default="", max_length=120)


class ScriptStep(_Base):
    """Ein gespeichertes Python-Skript (scripts/, docs/scripts.md) mit Übergabewerten."""

    do: Literal["script"]
    script: str = Field(min_length=1, max_length=60)  # im Plan der Name, gespeichert die id
    args: dict[str, str] = Field(default_factory=dict, max_length=20)
    into: str = Field(default="ergebnis", pattern=_VAR)

    @field_validator("args", mode="before")
    @classmethod
    def _texts(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        # JSON-Zahlen und true/false als Text, wie sie aus Platzhaltern kämen
        return {
            k: ("ja" if v else "nein") if isinstance(v, bool)
            else str(v) if isinstance(v, int | float) else v
            for k, v in value.items()
        }  # fmt: skip


class WriteStep(_Base):
    """Das lokale Modell schreibt einen Text (ohne Werkzeuge)."""

    do: Literal["write"]
    prompt: str = Field(min_length=1, max_length=600)
    into: str = Field(pattern=_VAR)


class IfStep(_Base):
    do: Literal["if"]
    left: str = Field(max_length=100)
    op: Op
    right: str = Field(max_length=100)
    then: list["Step"] = Field(default_factory=list)
    otherwise: list["Step"] = Field(default_factory=list, alias="else")

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    @field_validator("left", "right", mode="before")
    @classmethod
    def _text(cls, value: object) -> object:
        return str(value) if isinstance(value, int | float) else value


class RepeatStep(_Base):
    do: Literal["repeat"]
    times: int = Field(ge=1, le=MAX_REPEAT)
    steps: list["Step"] = Field(min_length=1)


Step = Annotated[
    SetStep
    | GetStep
    | SayStep
    | WaitStep
    | SceneStep
    | WeatherStep
    | AssistantStep
    | PythonStep
    | ScriptStep
    | WriteStep
    | IfStep
    | RepeatStep,
    Field(discriminator="do"),
]
IfStep.model_rebuild()
RepeatStep.model_rebuild()


class TimeTrigger(_Base):
    kind: Literal["time"]
    at: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[Literal["mo", "di", "mi", "do", "fr", "sa", "so"]] = Field(default_factory=list)


class DeviceTrigger(_Base):
    kind: Literal["device"]
    device: str
    op: Op = "=="
    value: str = Field(max_length=40)

    @field_validator("value", mode="before")
    @classmethod
    def _text(cls, value: object) -> object:
        return str(value) if isinstance(value, int | float) else value


Trigger = Annotated[TimeTrigger | DeviceTrigger, Field(discriminator="kind")]


class Plan(_Base):
    """Was das Modell liefert, noch ungeprüft (Geräte als Namen)."""

    name: str = Field(min_length=1, max_length=60)
    phrases: list[str] = Field(default_factory=list, max_length=8)
    triggers: list[Trigger] = Field(default_factory=list, max_length=4)
    steps: list[Step] = Field(min_length=1)


class Skill(_Base):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str
    phrases: list[str] = Field(default_factory=list)
    triggers: list[Trigger] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    wish: str = ""  # was der Nutzer gesagt hat
    room: str | None = None  # dort wurde er beschrieben: Raum für Ansagen automatischer Starts
    origin: Origin = "local"
    status: Status = "active"
    created: float = Field(default_factory=time.time)
    last_run: float | None = None
    runs: int = 0
    last_error: str = ""
    waiting: bool = False  # läuft im Hintergrund weiter: nach einem Neustart ehrlich melden


def walk(steps: list[Step], depth: int = 1) -> Iterator[tuple[Step, int]]:
    """Alle Schritte mit ihrer Tiefe, auch die in Bedingungen und Wiederholungen."""
    for step in steps:
        yield step, depth
        if isinstance(step, IfStep):
            yield from walk([*step.then, *step.otherwise], depth + 1)
        elif isinstance(step, RepeatStep):
            yield from walk(step.steps, depth + 1)


SLOT = re.compile(r"\{(zahl|text)\}")


def slots_of(phrases: list[str]) -> set[str]:
    return {name for phrase in phrases for name in SLOT.findall(phrase)}
