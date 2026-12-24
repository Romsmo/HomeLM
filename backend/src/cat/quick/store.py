"""Gespeicherte Quick-Responses und Einstellungen der eingebauten (`data/quick.json`)."""

import json
import logging
import os
from pathlib import Path

from pydantic import ValidationError

from cat.files_atomic import write_atomic
from cat.quick.model import Builtin, Entry

log = logging.getLogger("cat.quick")

MAX_ENTRIES = 300


class QuickStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._entries: dict[str, Entry] = {}
        self.builtin = Builtin()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._entries = {e.id: e for e in (Entry.model_validate(row) for row in raw["entries"])}
            self.builtin = Builtin.model_validate(raw.get("builtin", {}))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            broken = path.with_name(path.name + ".kaputt")
            log.error("%s ist unlesbar und wird als %s aufgehoben", path, broken.name)
            try:
                os.replace(path, broken)
            except OSError:
                log.warning("Die unlesbare Datei ließ sich nicht umbenennen")

    def save(self) -> None:
        data = {
            "entries": [e.model_dump(by_alias=True) for e in self._entries.values()],
            "builtin": self.builtin.model_dump(),
        }
        write_atomic(self._path, json.dumps(data, ensure_ascii=False, indent=1))

    def all(self) -> list[Entry]:
        return sorted(self._entries.values(), key=lambda e: e.name.lower())

    def get(self, entry_id: str) -> Entry | None:
        return self._entries.get(entry_id)

    def put(self, entry: Entry) -> None:
        self._entries[entry.id] = entry
        self.save()

    def delete(self, entry_id: str) -> bool:
        if self._entries.pop(entry_id, None) is None:
            return False
        self.save()
        return True
