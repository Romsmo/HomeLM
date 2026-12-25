"""Anpassungen aus der Verwaltung: Name, Raum, Sichtbarkeit, Sperre je Gerät (docs/admin.md).

Sie liegen in `data/config/overrides.json` neben der von Hand gepflegten `devices.yaml` und ändern
nur, wie Cat ein Gerät sieht. openHAB bleibt unberührt. Anpassungen können Cat nur vorsichtiger
machen: Das Risiko lässt sich anheben, nie senken, und der Typ nur zwischen Licht und Schalter
wechseln (beide haben dieselben Befehle und dasselbe Risiko).

Ist die Datei unlesbar, sind alle Geräte gesperrt (nur lesen), bis sie wieder stimmt: Sonst wäre
eine gesetzte Sperre stillschweigend weg.
"""

import json
import logging
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from cat.devices.models import RISK_ORDER, DeviceSpec, Risk
from cat.files_atomic import write_atomic

log = logging.getLogger("cat.devices")

_SWAPPABLE = {"light", "switch"}


class DeviceOverride(BaseModel):
    """None = keine Anpassung, es gilt der Wert aus openHAB oder devices.yaml."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    room: str | None = Field(default=None, min_length=1, max_length=60)
    type: Literal["light", "switch"] | None = None
    risk: Risk | None = None
    listed: bool | None = None
    locked: bool | None = None
    synonyms: list[str] | None = Field(default=None, max_length=15)

    @field_validator("name", "room", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("synonyms")
    @classmethod
    def _clean(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        words = list(dict.fromkeys(" ".join(v.split()) for v in value))
        if any(len(w) > 100 for w in words):
            raise ValueError("Ein Synonym darf höchstens 100 Zeichen haben")
        return [w for w in words if w]

    @property
    def empty(self) -> bool:
        return not self.model_dump(exclude_none=True)


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid")

    devices: dict[str, DeviceOverride] = Field(default_factory=dict)
    rooms: dict[str, str] = Field(default_factory=dict)


class DeviceOverrides:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._data = _File()
        self.error: str | None = None
        if path is not None and path.is_file():
            try:
                self._data = _File.model_validate(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, ValidationError):
                self.error = (
                    "overrides.json ist unlesbar. Alle Geräte sind bis zur Korrektur nur lesbar."
                )
                log.error("%s (%s)", self.error, path)

    def device(self, device_id: str) -> DeviceOverride:
        return self._data.devices.get(device_id) or DeviceOverride()

    def room_name(self, base_room: str) -> str:
        return self._data.rooms.get(base_room, base_room)

    def apply(self, spec: DeviceSpec) -> DeviceSpec:
        """Das Gerät, wie Cat es zeigen und ansprechen soll."""
        own = self.device(spec.id)
        changes: dict[str, object] = {}
        room = own.room or self.room_name(spec.room)
        if room != spec.room:
            changes["room"] = room
        synonyms = [*(own.synonyms or [])]
        if own.name and own.name != spec.name:
            changes["name"] = own.name
            synonyms.append(spec.name)  # der alte Name versteht sich weiterhin
        if synonyms:
            changes["synonyms"] = list(dict.fromkeys([*synonyms, *spec.synonyms]))
        if own.type and spec.type in _SWAPPABLE:
            changes["type"] = own.type
        if own.risk and RISK_ORDER[own.risk] > RISK_ORDER[spec.risk]:
            changes["risk"] = own.risk
        if own.listed is not None:
            changes["listed"] = own.listed
        if own.locked or self.error:
            changes["locked"] = True
        return spec.model_copy(update=changes) if changes else spec

    def set_device(self, device_id: str, override: DeviceOverride) -> None:
        if override.empty:
            self._data.devices.pop(device_id, None)
        else:
            self._data.devices[device_id] = override
        self._save()

    def rename_room(self, old: str, new: str, base_rooms: set[str]) -> None:
        """`old` heißt ab jetzt `new`. `base_rooms`: die Raumnamen aus openHAB und devices.yaml."""
        rooms = self._data.rooms
        for base in base_rooms:
            if rooms.get(base, base) == old:
                rooms[base] = new
        for base in [b for b, name in rooms.items() if b == name]:
            del rooms[base]
        for override in self._data.devices.values():
            if override.room == old:
                override.room = new
        self._save()

    def _save(self) -> None:
        if self.error:
            # Nie über eine kaputte Datei schreiben: darin stecken noch die alten Sperren.
            raise ValueError(self.error)
        if self._path is not None:
            write_atomic(self._path, self._data.model_dump_json(indent=1, exclude_none=True))
