"""Chat mit Claude in der Verwaltung: Quick-Responses und Skripte beschreiben statt bauen.

Claude liefert nur Vorschläge. Cat übersetzt und prüft sie, lässt Skripte in der Sandbox und Abläufe
zur Probe laufen (ohne etwas zu schalten) und schickt Fehler zurück, höchstens `ROUNDS` Runden.
Gespeichert wird erst, wenn der Nutzer den Vorschlag übernimmt. Eine Nachricht zählt als eine Frage
im Tageslimit.
"""

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from cat.audit import AuditLog
from cat.claude.chat import NO_TOOLS, ClaudeChat, Message, Status, plain_answer
from cat.intents.text import fold
from cat.quick.model import Draft, Entry
from cat.quick.prompts import COACH_SYSTEM
from cat.quick.service import QuickService, phrase_key
from cat.scripts.model import Script, ScriptError
from cat.scripts.service import ScriptLibrary
from cat.skills.builder import read_json
from cat.skills.check import SkillError

log = logging.getLogger("cat.quick")

ROUNDS = 3
KNOWN_CHARS = 10_000  # so viel Platz bekommen Einträge und Skripte im Prompt je
MAX_ITEMS = 10


@dataclass
class Proposal:
    entries: list[Draft] = field(default_factory=list)
    scripts: list[Script] = field(default_factory=list)
    delete: list[Entry] = field(default_factory=list)
    trials: dict[str, str] = field(default_factory=dict)  # Name -> Ergebnis des Probelaufs
    status: Status = "open"

    @property
    def empty(self) -> bool:
        return not (self.entries or self.scripts or self.delete)


class Coach(ClaudeChat[Proposal]):
    error = SkillError
    audit_tool = "quick_chat"

    def __init__(
        self,
        quick: QuickService,
        catalog: Callable[[], str],
        audit: AuditLog,
        on_claude: Callable[[bool], Awaitable[None]],
    ) -> None:
        super().__init__(audit, on_claude)
        self._quick = quick
        self._catalog = catalog

    async def _ask(self) -> Message[Proposal]:
        assert self.claude is not None
        bridge, budget = self.claude
        base = self._prompt()
        budget.record()
        feedback = error = ""
        for _ in range(ROUNDS):
            result = await bridge.ask(f"{base}{feedback}", COACH_SYSTEM)
            if not result.ok:
                budget.block_for(result.kind, result.message)
                return Message("error", f"Claude antwortet nicht: {result.message}")
            data = read_json(result.text)
            if data is None:
                if plain_answer(result.text):  # eine Rückfrage als bloßer Text ist auch gut
                    return Message("claude", result.text[:3000])
                error = f"Das war kein gültiges JSON-Objekt. {NO_TOOLS}"
            else:
                try:
                    proposal = await self._read(data)
                    text = str(data.get("antwort") or "").strip()[:3000]
                    text = text or ("Hier ist mein Vorschlag." if not proposal.empty else "")
                    if text:
                        return Message(
                            "claude",
                            text,
                            None if proposal.empty else proposal,
                            result.text[:8000],
                        )
                    error = "„antwort“ fehlt."
                except (SkillError, ScriptError) as exc:
                    error = str(exc)
            log.info("Vorschlag von Claude abgewiesen: %s", error)
            feedback = (
                f"\n\nDein letzter Vorschlag:\n{result.text[:8000]}\n\nCat hat ihn abgewiesen: "
                f"{error[:1500]}\nKorrigiere ihn und gib das ganze JSON-Objekt neu aus."
            )
        return Message("error", f"Claude hat keinen brauchbaren Vorschlag geliefert. {error[:300]}")

    # --- Prompt -----------------------------------------------------------------------------------

    def _prompt(self) -> str:
        parts = (
            self._catalog()[:10_000],
            "Vorhandene Quick-Responses:\n" + (self._entries() or "keine"),
            "Vorhandene Skripte:\n" + (self._scripts() or "keine"),
            "Gespräch:\n" + self._talk(),
        )
        return "\n\n".join(p for p in parts if p)

    def _entries(self) -> str:
        names = {s.id: s.name for s in self._quick.scripts.all()}
        rows = []
        for entry in self._quick.store.all():
            keep = {"name", "phrases", "replies", "creative", "steps"}
            text = json.dumps(entry.model_dump(by_alias=True, include=keep), ensure_ascii=False)
            for script_id, name in names.items():
                text = text.replace(f'"{script_id}"', json.dumps(name, ensure_ascii=False))
            rows.append(text)
        return _fit(rows, [f"{e.name}: {e.phrases[0]}" for e in self._quick.store.all()])

    def _scripts(self) -> str:
        scripts = self._quick.scripts.all()
        rows = [
            json.dumps(s.model_dump(include={"name", "description", "code"}), ensure_ascii=False)
            for s in scripts
        ]
        return _fit(rows, [f"{s.name}: {s.description}" for s in scripts])

    # --- Vorschlag prüfen -------------------------------------------------------------------------

    async def _read(self, data: dict[str, Any]) -> Proposal:
        out = Proposal()
        errors: list[str] = []
        library = self._quick.scripts
        for row in _rows(data, "skripte"):
            try:
                script = Script.model_validate({**row, "id": uuid.uuid4().hex[:12]})
                if old := library.find(script.name):
                    script = script.model_copy(update={"id": old.id, "created": old.created})
                script.origin = "claude"
                library.check(script)
                sample = row.get("beispiel")
                args = (
                    {str(k): str(v) for k, v in sample.items()} if isinstance(sample, dict) else {}
                )
                result = await library.run(script.code, args)
                out.trials[script.name] = result.text[:300]
                out.scripts.append(script)
            except (ValidationError, ScriptError) as exc:
                errors.append(f"Skript „{row.get('name', '?')}“: {_explain(exc)}")
        for name in data.get("loeschen") or []:
            if found := self._same_name(str(name)):
                out.delete.append(found)
            else:
                errors.append(f"Einen Eintrag „{name}“ zum Löschen gibt es nicht.")
        leaving = {e.id for e in out.delete}
        draft_library: ScriptLibrary = library.draft(out.scripts)
        taken: set[str] = set()
        for row in _rows(data, "eintraege"):
            try:
                draft = Draft.model_validate(row)
                previous = self._same_name(draft.name)
                ready = self._quick.compile(draft, previous, draft_library, leaving)
                keys = {phrase_key(p) for p in ready.phrases}
                if double := keys & taken:
                    raise SkillError(f"„{sorted(double)[0]}“ kommt in zwei Einträgen vor.")
                taken |= keys
                said = await self._quick.try_out(ready, draft_library)
                out.trials[ready.name] = " ".join(said)[:300]
                out.entries.append(ready)
            except (ValidationError, SkillError) as exc:
                errors.append(f"Eintrag „{row.get('name', '?')}“: {_explain(exc)}")
        if errors:
            raise SkillError(" ".join(errors))
        return out

    def _same_name(self, name: str) -> Entry | None:
        key = fold(name).strip()
        return next((e for e in self._quick.store.all() if key and fold(e.name) == key), None)

    def describe(self, entry: Draft, proposal: Proposal) -> list[str]:
        """Schritte in Worten, auch mit Skripten, die es erst im Vorschlag gibt."""
        return self._quick.describe(entry.steps, self._quick.scripts.draft(proposal.scripts))

    # --- Übernehmen -------------------------------------------------------------------------------

    async def accept(self, message_id: str) -> list[str]:
        """Speichert den Vorschlag. Gibt die Namen zurück."""
        proposal = self._open(message_id)
        library = self._quick.scripts
        # Erst alles prüfen, dann speichern: Seit dem Vorschlag kann sich etwas geändert haben.
        draft = library.draft(proposal.scripts)
        for script in proposal.scripts:
            library.check(script)
        leaving = {e.id for e in proposal.delete}
        for entry in proposal.entries:
            self._quick.compile(entry, self._same_name(entry.name), draft, leaving)
        names = []
        for old in proposal.delete:
            if self._quick.store.get(old.id) is not None:
                await self._quick.delete(old)
        for script in proposal.scripts:
            library.put(script)
            await self._audit.record("script_save", {"name": script.name}, "Claude", source="ui")
            names.append(script.name)
        for entry in proposal.entries:
            saved = await self._quick.save(entry, self._same_name(entry.name), origin="claude")
            names.append(saved.name)
        proposal.status = "accepted"
        return names


def _rows(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = data.get(key) or []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise SkillError(f"„{key}“ muss eine Liste von Objekten sein.")
    if len(rows) > MAX_ITEMS:
        raise SkillError(f"Höchstens {MAX_ITEMS} auf einmal in „{key}“.")
    return rows


def _fit(rows: list[str], short: list[str]) -> str:
    """Ausführlich, solange es in den Prompt passt, der Rest nur als Übersicht."""
    out: list[str] = []
    size = 0
    for full, brief in zip(rows, short, strict=True):
        text = full if size + len(full) <= KNOWN_CHARS else f"(gekürzt) {brief[:120]}"
        size += len(text)
        if size > KNOWN_CHARS + 2000:
            break
        out.append(text)
    return "\n".join(out)


def _explain(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:4]
        )
    return str(exc)
