"""Gespeicherte Skills (`data/skills.json`)."""

import json
import logging
import os
from pathlib import Path

from pydantic import ValidationError

from cat.files_atomic import write_atomic
from cat.skills.model import Skill

log = logging.getLogger("cat.skills")

MAX_SKILLS = 100


class SkillStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._skills: dict[str, Skill] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            rows = raw["skills"]
            loaded = [Skill.model_validate(row) for row in rows]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            # Nie überschreiben: Die Datei bleibt zum Reparieren liegen.
            broken = self._path.with_name(self._path.name + ".kaputt")
            log.error("%s ist unlesbar und wird als %s aufgehoben", self._path, broken.name)
            try:
                os.replace(self._path, broken)
            except OSError:
                log.warning("Die unlesbare Datei ließ sich nicht umbenennen")
            return
        self._skills = {s.id: s for s in loaded}

    def save(self) -> None:
        rows = [s.model_dump(by_alias=True) for s in self._skills.values()]
        write_atomic(self._path, json.dumps({"skills": rows}, ensure_ascii=False, indent=1))

    def all(self) -> list[Skill]:
        return sorted(self._skills.values(), key=lambda s: s.name.lower())

    def get(self, skill_id: str) -> Skill | None:
        return self._skills.get(skill_id)

    def full(self) -> bool:
        return len(self._skills) >= MAX_SKILLS

    def put(self, skill: Skill) -> None:
        self._skills[skill.id] = skill
        self.save()

    def delete(self, skill_id: str) -> bool:
        if self._skills.pop(skill_id, None) is None:
            return False
        self.save()
        return True
