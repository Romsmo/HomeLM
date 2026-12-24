"""Dauerhafter Stand von Timern, Weckern, Erinnerungen, Listen und "Nicht stören"."""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from cat.files_atomic import write_atomic

log = logging.getLogger("cat.assistant")


class JsonStore:
    """Eine JSON-Datei. Geschrieben wird nacheinander und außerhalb des Event-Loops."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._writable = True

    def load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log.warning("%s ist unlesbar: %s", self.path.name, exc)
        # Den kaputten Stand aufheben statt ihn mit dem nächsten Schreiben zu verlieren.
        try:
            self.path.replace(self.path.with_name(self.path.name + ".kaputt"))
        except OSError:
            self._writable = False
        return {}

    async def save(self, data: dict[str, Any]) -> None:
        if not self._writable:
            return
        text = json.dumps(data, ensure_ascii=False, indent=1)
        async with self._lock:
            try:
                await asyncio.to_thread(write_atomic, self.path, text)
            except OSError:
                log.exception("%s konnte nicht gespeichert werden", self.path.name)


class NullStore(JsonStore):
    """Vergisst alles: für Proben, die nichts verändern dürfen."""

    def __init__(self) -> None:
        super().__init__(Path())

    def load(self) -> dict[str, Any]:
        return {}

    async def save(self, data: dict[str, Any]) -> None:
        return
