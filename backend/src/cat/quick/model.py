"""Datenmodell der Quick-Responses: feste Sätze mit fester Antwort und Aktion (docs/quick.md)."""

import time
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from cat.skills.model import Step

MAX_VARIANTS = 12  # vom Modell dazugeschriebene Antworten

Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Reply = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class Draft(BaseModel):
    """Was der Nutzer oder Claude festlegt."""

    model_config = ConfigDict(extra="ignore")

    name: str = Field(default="", max_length=60)
    phrases: list[Phrase] = Field(min_length=1, max_length=12)
    replies: list[Reply] = Field(default_factory=list, max_length=20)
    steps: list[Step] = Field(default_factory=list)
    creative: bool = False  # Das lokale Modell schreibt im Leerlauf weitere Antworten dazu


class Entry(Draft):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    enabled: bool = True
    origin: Literal["user", "claude"] = "user"
    variants: list[str] = Field(default_factory=list)  # vom Modell dazugeschrieben
    banned: list[str] = Field(default_factory=list)  # gelöschte Varianten kommen nicht wieder
    created: float = Field(default_factory=time.time)
    uses: int = 0
    last_used: float | None = None


class DeviceReplies(BaseModel):
    """Antworten nach dem Schalten eines Geräts, je Befehl."""

    texts: list[Reply] = Field(default_factory=list, max_length=20)
    variants: list[str] = Field(default_factory=list)
    banned: list[str] = Field(default_factory=list)


class Builtin(BaseModel):
    """Einstellungen der eingebauten Antworten."""

    off: list[str] = Field(default_factory=list)  # abgeschaltete Bereiche
    creative: bool = True
    replies: dict[str, DeviceReplies] = Field(default_factory=dict)
