"""Gemeinsamer Teil der Chats mit Claude in der Verwaltung (quick/coach.py, doctor/service.py).

Claude liefert nur Text und Vorschläge. Was daraus wird, entscheidet der Nutzer mit "Übernehmen".
Eine Nachricht zählt als eine Frage im Tageslimit, egal wie viele Runden sie braucht.
"""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from cat.audit import AuditLog
from cat.claude.bridge import ClaudeBridge
from cat.claude.budget import ClaudeBudget

log = logging.getLogger("cat.claude")

HISTORY = 12
TALK_CHARS = 14_000
MAX_MESSAGE = 4000
KEEP = 60

Status = Literal["open", "accepted", "rejected"]


class ChatError(Exception):
    """Meldung an den Nutzer."""


_MARKUP = re.compile(r"</?[a-z][\w:-]*(\s[^<>]*)?/?>", re.IGNORECASE)
NO_TOOLS = (
    "Du hast hier keine Werkzeuge, solche Aufrufe erreichen niemanden. Gib nur das JSON-Objekt aus."
)


def plain_answer(text: str) -> bool:
    """Ein bloßer Satz statt JSON ist als Antwort brauchbar. Als Text ausgeschriebene
    Werkzeugaufrufe (gesehen am 24.12.2026, als die CLI keine Werkzeuge hatte) sind es nicht."""
    return bool(text.strip()) and "{" not in text and not _MARKUP.search(text)


class Suggestion(Protocol):
    status: Status


@dataclass
class Message[P: Suggestion]:
    role: Literal["user", "claude", "error"]
    text: str
    proposal: P | None = None
    raw: str = ""  # Claudes JSON, damit es sich im nächsten Prompt darauf beziehen kann
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: float = field(default_factory=time.time)
    looked: list[str] = field(default_factory=list)  # was Claude sich dafür angesehen hat
    report: str = ""  # Fehlerbericht zum Weitergeben


class ClaudeChat[P: Suggestion]:
    error: type[Exception] = ChatError
    audit_tool = "claude_chat"

    def __init__(self, audit: AuditLog, on_claude: Callable[[bool], Awaitable[None]]) -> None:
        self._audit = audit
        self._on_claude = on_claude
        self.claude: tuple[ClaudeBridge, ClaudeBudget] | None = None
        self.messages: list[Message[P]] = []
        self._task: asyncio.Task[None] | None = None

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def unavailable(self) -> str | None:
        """Warum gerade kein Chat möglich ist, sonst None."""
        if self.claude is None:
            return "Claude ist nicht eingerichtet (docs/claude.md)."
        return self.claude[1].blocked()

    def send(self, text: str) -> None:
        """Nimmt eine Nachricht an, die Antwort kommt im Hintergrund. Wirft `error`."""
        if self.busy:
            raise self.error("Claude antwortet noch auf die letzte Nachricht.")
        if reason := self.unavailable():
            raise self.error(reason)
        for message in self.messages:  # überholt: Es gilt der nächste Vorschlag
            if message.proposal and message.proposal.status == "open":
                message.proposal.status = "rejected"
        self.messages.append(Message("user", text.strip()[:MAX_MESSAGE]))
        self._changed()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def clear(self) -> None:
        await self.stop()
        self.messages = []
        self._changed()

    def _changed(self) -> None:
        """Der Verlauf hat sich geändert (zum Speichern)."""

    async def _ask(self) -> Message[P]:
        raise NotImplementedError

    async def _run(self) -> None:
        question = self.messages[-1].text
        await self._on_claude(True)
        try:
            answer = await self._ask()
        except Exception:
            log.exception("Der Chat mit Claude ist fehlgeschlagen (%s)", self.audit_tool)
            answer = Message("error", "Dabei ist intern etwas schiefgegangen. Details im Log.")
        finally:
            await self._on_claude(False)
        self.messages = [*self.messages, answer][-KEEP:]
        self._changed()
        params: dict[str, object] = {"question": question[:500]}
        if answer.looked:
            params["looked"] = answer.looked
        await self._audit.record(
            self.audit_tool, params, answer.text[:500], ok=answer.role != "error", source="ui"
        )

    def _talk(self) -> str:
        """Das Gespräch für den Prompt, die ältesten Nachrichten fallen zuerst weg."""
        talk = []
        for message in self.messages[-HISTORY:]:
            if message.role == "error":
                continue
            who = "Nutzer" if message.role == "user" else "Du"
            talk.append(f"{who}: {message.raw or message.text}")
            if message.proposal and message.proposal.status != "open":
                talk.append(self._outcome(message.proposal))
        while len(talk) > 1 and sum(map(len, talk)) > TALK_CHARS:
            talk.pop(0)
        return "\n".join(talk)

    def _outcome(self, proposal: P) -> str:
        done = "übernommen" if proposal.status == "accepted" else "nicht übernommen"
        return f"(Der Nutzer hat den Vorschlag {done}.)"

    def _open(self, message_id: str) -> P:
        found = next((m for m in self.messages if m.id == message_id and m.proposal), None)
        if found is None or found.proposal is None or found.proposal.status != "open":
            raise self.error("Diesen Vorschlag gibt es nicht mehr.")
        return found.proposal

    def reject(self, message_id: str) -> None:
        self._open(message_id).status = "rejected"
        self._changed()
