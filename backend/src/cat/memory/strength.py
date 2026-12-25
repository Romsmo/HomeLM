"""Wie präsent eine Notiz ist: Selbst Gemerktes verblasst, wenn es nie gebraucht wird.

Vorbild ist das menschliche Vergessen und die Gedächtnisse aktueller KI-Agenten (Quellen in
docs/memory.md): Die Stärke halbiert sich nach einer festen Zeit, und jeder Abruf frischt sie auf
und verlängert diese Zeit. Verblasste Notizen kommen nicht mehr von selbst in den Kontext, die
Suche findet sie weiter. Gelöscht wird nichts.
"""

import json
import logging
import os
import time
from pathlib import Path

from cat.memory.knowledge import age_days
from cat.memory.notes import Note

log = logging.getLogger("cat.memory")

FADED = 0.1  # darunter nicht mehr von selbst in den Kontext
DAY_S = 86400.0
# Halbwertszeit in Tagen. Was nicht hier steht ("merk dir ...", Personen), verblasst nie.
_AUTO_DAYS = 90.0
_TOPIC_DAYS = {"gespraeche": 21.0}


class Strength:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._uses: dict[str, list[float]] = {}  # Pfad -> [Anzahl, letzter Abruf (Unixzeit)]
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._uses = {str(k): [float(v[0]), float(v[1])] for k, v in raw.items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, IndexError, AttributeError):
            log.warning("%s ist unlesbar, die Abrufe zählen neu", path)

    def of(self, note: Note, now: float | None = None) -> float:
        """1.0 = frisch oder dauerhaft, gegen 0 = verblasst."""
        half = _TOPIC_DAYS.get(note.topic) or (_AUTO_DAYS if "auto" in note.tags else None)
        if half is None:
            return 1.0
        now = time.time() if now is None else now
        count, last = self._uses.get(note.path, [0.0, 0.0])
        age = age_days(note.changed or note.date) or 0.0
        if last:
            age = min(age, (now - last) / DAY_S)
        return float(0.5 ** (max(0.0, age) / (half * (1 + min(count, 10.0) / 2))))

    def used(self, notes: list[Note], now: float | None = None) -> None:
        """Abgerufen: auffrischen, höchstens einmal am Tag je Notiz."""
        now = time.time() if now is None else now
        changed = False
        for note in notes:
            count, last = self._uses.get(note.path, [0.0, 0.0])
            if now - last >= DAY_S:
                self._uses[note.path] = [count + 1, now]
                changed = True
        if changed:
            self._save()

    def _save(self) -> None:
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._uses), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError:
            log.warning("Abrufe des Gedächtnisses konnten nicht gespeichert werden")
