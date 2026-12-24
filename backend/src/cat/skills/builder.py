"""Baut aus einem gesprochenen Wunsch einen Skill: zuerst das lokale Modell, sonst Claude.

Beide liefern nur einen Plan als JSON. Ob er taugt, entscheidet Cat: `check.py` prüft Geräte und
Befehle, `missing()` sucht nach Teilen des Wunsches, die im Plan fehlen, und der Probelauf rechnet
alles durch, ohne etwas zu schalten. Fehler gehen an Claude zurück (höchstens drei Runden, das zählt
als eine Frage im Tageslimit).
"""

import asyncio
import json
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from cat.audit import AuditLog
from cat.claude.bridge import ClaudeBridge
from cat.claude.budget import ClaudeBudget
from cat.claude.plan import FENCE, balanced_object, catalog_text
from cat.devices.service import DeviceService
from cat.intents.text import fold, parse_number, tokenize
from cat.scripts.service import ScriptLibrary
from cat.skills.check import SkillError, compile_plan, phrase_problem
from cat.skills.model import (
    IfStep,
    Plan,
    PythonStep,
    RepeatStep,
    ScriptStep,
    Skill,
    WaitStep,
    slots_of,
    walk,
)
from cat.skills.prompts import CLAUDE_SYSTEM, LOCAL_SYSTEM
from cat.skills.runner import Runner, dry_run
from cat.skills.speech import Creation

log = logging.getLogger("cat.skills")

CLAUDE_ROUNDS = 3
LOCAL_TIMEOUT_S = 120.0
LOCAL_DEVICES = 25

# Wörter, bei denen das kleine Modell erfahrungsgemäß nicht reicht: gleich zu Claude.
_COMPLEX = re.compile(
    r"\b(?:falls|sonst|ansonsten|berechn\w*|rechn\w*|ausrechn\w*|umrechn\w*|zuf(?:ä|ae)ll\w*|zufall\w*|"
    r"w(?:ü|ue)rf\w*|wetter\w*|regnet|temperatur\w*|solange|jedes\s+mal\s+wenn|z(?:ä|ae)hl\w*|"
    r"witz\w*|geschichte\w*|gedicht\w*|quiz\w*|r(?:ä|ae)tsel\w*|sobald|wenn\s+(?!ich\b)\w+)\b",
    re.IGNORECASE,
)
_TIME = re.compile(
    r"\b\w+(?::\d{2})?\s*uhr\b|\b(?:jeden|täglich|taeglich|werktags|morgens|abends)\b", re.I
)
_WAIT = re.compile(r"\b(?:warte\w*|nach\s+\w+\s+(?:sekunden?|minuten?|stunden?))\b", re.I)


@dataclass
class Built:
    """Ergebnis des Baus: genau eines von skill, question oder problem ist gesetzt."""

    skill: Skill | None = None
    preview: list[str] = field(default_factory=list)  # was der Skill jetzt sagen würde
    question: str = ""
    problem: str = ""
    later: bool = False  # liegt nicht am Wunsch: aufheben und später noch einmal versuchen


class _NotUsable(Exception):
    pass


def read_json(text: str) -> dict[str, Any] | None:
    body = text.strip()
    if fenced := FENCE.match(body):
        body = fenced.group(1)
    raw = balanced_object(body)
    try:
        data = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def scripts_text(library: ScriptLibrary | None) -> str:
    """Gespeicherte Python-Skripte für Claude: Name, Übergabewerte, Zweck."""
    rows = []
    for script in library.all() if library else []:
        given = ", ".join(p.name + ("" if p.required else f"={p.default}") for p in script.params)
        rows.append(f"- {script.name}({given}): {script.description or 'ohne Beschreibung'}")
    return "Gespeicherte Skripte:\n" + "\n".join(rows) if rows else ""


def is_complex(wish: str) -> bool:
    return bool(_COMPLEX.search(wish))


def missing(wish: str, skill: Skill, change: str = "") -> str | None:
    """Fehlt im Plan etwas, das der Nutzer genannt hat? Das kleine Modell lässt gern einen Teil weg
    oder ändert eine Zahl. Lieber einmal zu oft Claude fragen als etwas Falsches vorlesen.
    `change`: bei einer Änderung zählen nur deren Zahlen (die alten gelten nicht mehr)."""
    steps = [s for s, _ in walk(skill.steps)]
    if _TIME.search(wish) and not skill.triggers:
        return "Die genannte Zeit fehlt als Auslöser."
    if skill.triggers and not _TIME.search(wish):
        return "Der Nutzer hat keinen Auslöser verlangt."
    if _WAIT.search(wish) and not any(isinstance(s, WaitStep) for s in steps):
        return "Die Wartezeit fehlt."
    if any(isinstance(s, IfStep | PythonStep | ScriptStep | RepeatStep) for s in steps):
        return "Bedingungen und Berechnungen soll Claude bauen."
    values = json.dumps([s.model_dump() for s in [*skill.steps, *skill.triggers]])
    numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", values)}
    for token in tokenize(re.sub(r"(\d):(\d)", r"\1 \2", change or wish)):
        # "ein" und "eine" sind fast immer Artikel, keine Zahl.
        number = None if fold(token) in ("ein", "eine", "eins") else parse_number(token)
        if number is None or number in numbers or number * 60 in numbers:
            continue
        if number * 3600 not in numbers:
            return f"Die Zahl {number:g} aus dem Wunsch fehlt."
    return None


class SkillBuilder:
    def __init__(
        self,
        devices: DeviceService,
        runner: Runner,
        generate: Callable[[str, str], Awaitable[str]] | None,
        claude: tuple[ClaudeBridge, ClaudeBudget] | None,
        audit: AuditLog,
        on_claude: Callable[[bool], Awaitable[None]],
    ) -> None:
        self._devices = devices
        self._runner = runner
        self._generate = generate
        self._claude = claude
        self._audit = audit
        self._on_claude = on_claude

    async def build(self, creation: Creation, previous: Skill | None = None) -> Built:
        """`previous`: der bisherige Stand, wenn der Nutzer etwas geändert haben will."""
        wish = creation.wish
        reason = "Bedingung oder Berechnung" if is_complex(wish) else ""
        library = self._runner.scripts
        if library and any(fold(s.name) in fold(wish) for s in library.all()):
            reason = "gespeichertes Skript"
        if self._generate is not None and not reason:
            try:
                return await self._local(creation, previous)
            except (_NotUsable, SkillError) as exc:
                reason = str(exc)
                log.info("Skill lokal nicht gebaut: %s", reason)
        built = await self._ask_claude(creation, previous)
        await self._audit.record(
            "skill_build",
            {"wish": wish, "by": "claude", "why_not_local": reason},
            built.problem or built.question or (built.skill.name if built.skill else ""),
            ok=built.skill is not None,
            source="skill",
        )
        return built

    # --- lokal ---

    async def _local(self, creation: Creation, previous: Skill | None) -> Built:
        assert self._generate is not None
        user = "\n\n".join(
            p
            for p in (
                "Geräte: " + ("; ".join(self._relevant(creation.wish, previous)) or "keine"),
                self._previous_text(previous),
                f"Wunsch: {creation.wish}",
            )
            if p
        )
        try:
            text = await asyncio.wait_for(self._generate(LOCAL_SYSTEM, user), LOCAL_TIMEOUT_S)
        except TimeoutError:
            raise _NotUsable("Das lokale Modell war zu langsam.") from None
        except Exception as exc:  # Modell nicht erreichbar: Claude übernimmt
            raise _NotUsable(f"Das lokale Modell antwortet nicht: {exc}") from exc
        data = read_json(text)
        if data is None or "steps" not in data:
            raise _NotUsable("Das lokale Modell war sich nicht sicher.")
        built = await self._accept(data, creation, "local")
        assert built.skill is not None
        if gap := missing(creation.wish, built.skill, creation.change):
            raise _NotUsable(gap)
        await self._audit.record(
            "skill_build",
            {"wish": creation.wish, "by": "local"},
            built.skill.name,
            source="skill",
        )
        return built

    def _relevant(self, wish: str, previous: Skill | None) -> list[str]:
        """Nur Geräte, die zum Wunsch passen könnten: Jede Zeile kostet auf der CPU Zeit."""
        words = {fold(t)[:5] for t in tokenize(wish) if len(t) >= 4}
        used = previous.model_dump_json() if previous else ""
        scored: list[tuple[int, str]] = []
        for spec in self._devices.listed_specs:
            if spec.type == "sensor":
                continue
            own = {fold(t)[:5] for n in (spec.name, spec.room, *spec.synonyms) for t in tokenize(n)}
            score = len(own & words) + (9 if f'"{spec.id}"' in used else 0)
            # "Dachrollo", "Küchenlicht": das Wort steckt im Namen
            score += sum(1 for w in words if any(w in fold(n) for n in (spec.name, spec.room)))
            if score:
                scored.append((score, f"{spec.name} ({spec.room})"))
        scored.sort(key=lambda x: (-x[0], x[1]))
        names = [name for _, name in scored[:LOCAL_DEVICES]]
        terms = (
            [t["term"] for t in self._devices.lexicon.listing()] if self._devices.lexicon else []
        )
        return [*names, *(t for t in terms if fold(t)[:5] in words)]

    # --- Claude ---

    async def _ask_claude(self, creation: Creation, previous: Skill | None) -> Built:
        if self._claude is None:
            return Built(problem="Das schaffe ich allein nicht, und Claude ist nicht eingerichtet.")
        bridge, budget = self._claude
        if reason := budget.blocked():
            return Built(
                problem=f"Dafür brauche ich Claude, aber das geht nicht: {reason}", later=True
            )
        base = "\n\n".join(
            p
            for p in (
                self.catalog(),
                scripts_text(self._runner.scripts),
                self._previous_text(previous),
                f"Wunsch: {creation.wish}",
            )
            if p
        )
        budget.record()
        await self._on_claude(True)
        feedback = ""
        try:
            for _ in range(CLAUDE_ROUNDS):
                result = await bridge.ask(f"{base}{feedback}", CLAUDE_SYSTEM)
                if not result.ok:
                    budget.block_for(result.kind, result.message)
                    return Built(problem=f"Claude antwortet nicht: {result.message}", later=True)
                data = read_json(result.text)
                if data is None:
                    error = "Das war kein JSON-Objekt."
                elif isinstance(data.get("frage"), str) and data["frage"].strip():
                    question = data["frage"].strip()[:300]
                    return Built(question=question if question.endswith("?") else f"{question}?")
                elif isinstance(data.get("unmoeglich"), str):
                    return Built(
                        problem=f"Das geht leider nicht: {data['unmoeglich'].strip()[:300]}"
                    )
                else:
                    try:
                        return await self._accept(data, creation, "claude")
                    except SkillError as exc:
                        error = str(exc)
                log.info("Skill-Plan von Claude abgewiesen: %s", error)
                feedback = (
                    f"\n\nDein letzter Plan:\n{result.text[:6000]}\n\nCat hat ihn abgewiesen: "
                    f"{error[:1500]}\nKorrigiere ihn und gib das ganze JSON-Objekt neu aus."
                )
        finally:
            await self._on_claude(False)
        return Built(problem=f"Ich habe keinen brauchbaren Ablauf hinbekommen. {error[:200]}")

    def catalog(self) -> str:
        words = {"ON": "an", "OFF": "aus", "OPEN": "offen", "CLOSED": "zu"}
        rows = [
            (i.name, i.room, i.type, words.get((i.state or "").upper(), i.state or ""))
            for i in self._devices.snapshot()
        ]
        terms = (
            [t["term"] for t in self._devices.lexicon.listing()] if self._devices.lexicon else []
        )
        return catalog_text(rows, self._devices.scenes.listing(), terms)

    def _previous_text(self, previous: Skill | None) -> str:
        if previous is None:
            return ""
        plan = previous.model_dump(by_alias=True, include={"name", "phrases", "triggers", "steps"})
        counted = Counter(s.name for s in self._devices.specs)
        names = {s.id: s.name for s in self._devices.specs if counted[s.name] == 1}
        text = json.dumps(plan, ensure_ascii=False)
        for device_id in set(re.findall(r'"([a-z0-9_]+)"', text)) & names.keys():
            text = text.replace(f'"{device_id}"', json.dumps(names[device_id], ensure_ascii=False))
        return f"Bisheriger Skill, den der Nutzer ändern will (Rest unverändert lassen):\n{text}"

    # --- beide ---

    async def _accept(self, data: dict[str, Any], creation: Creation, origin: str) -> Built:
        """Plan prüfen, Startsätze aussortieren, zur Probe durchspielen."""
        if creation.phrase:
            data = {**data, "phrases": [creation.phrase]}  # der Nutzer hat ihn selbst festgelegt
        if creation.name:
            data = {**data, "name": creation.name[0].upper() + creation.name[1:]}
        try:
            plan = Plan.model_validate(data)
        except ValidationError as exc:
            parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5]]
            raise SkillError("Falsches Format. " + "; ".join(parts)) from exc
        skill = compile_plan(plan, self._devices, self._runner.scripts)
        skill.origin = "claude" if origin == "claude" else "local"
        skill.wish = creation.wish
        good = [p for p in skill.phrases if phrase_problem(p, self._devices) is None]
        if slots_of(skill.phrases) and not slots_of(good):
            raise SkillError("Der Startsatz mit Platzhalter ist zu kurz oder zu alltäglich.")
        skill.phrases = list(dict.fromkeys(good))
        sample = {"zahl": "10", "text": "Beispiel"}
        values = {k: v for k, v in sample.items() if k in slots_of(skill.phrases)}
        preview = await dry_run(self._runner, skill.steps, values)
        return Built(skill=skill, preview=preview)
