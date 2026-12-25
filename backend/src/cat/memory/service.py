"""Gedächtnis-Dienst: Notizen, Index, Kontext für den Agenten und Werkzeuge."""

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any

from cat.agent.tools import Tool, ToolContext, ToolError
from cat.intents.text import fold
from cat.memory import knowledge
from cat.memory.index import Hit, NoteIndex
from cat.memory.notes import Note, NoteError, NoteStore, slug
from cat.memory.sessions import SessionLog
from cat.memory.strength import FADED, Strength

log = logging.getLogger("cat.memory")

# Nichts, was wie ein Geheimnis aussieht, ins Gedächtnis schreiben (die Dateien liegen im Klartext).
_SECRET = re.compile(
    r"sk-[A-Za-z0-9_\-]{16,}|oh\.[A-Za-z0-9_\-]{20,}|eyJ[A-Za-z0-9_\-]{20,}\."
    r"|\b(?:passwort|password|kennwort|pin|token|api[-_ ]?key)\s*(?:ist|=|:)\s*\S+",
    re.IGNORECASE,
)
CONTEXT_HITS = 3
EARLIER = "Früher: "
_NOT_FOR_MODEL = frozenset({"gelerntes"})  # Kurzbefehle: nur für Menschen und Claude
CONTEXT_CHARS = 500
# Gesprochene Fragen: Jedes Token kostet das lokale Modell Zeit, in der niemand etwas hört.
BRIEF_HITS = 2
BRIEF_CHARS = 160


class MemoryService:
    def __init__(self, root: Path, sessions_dir: Path, log_sessions: bool = True) -> None:
        self.store = NoteStore(root)
        self.index = NoteIndex(self.store, root / "index.sqlite")
        self.strength = Strength(root / "usage.json")
        self.sessions = SessionLog(sessions_dir, enabled=log_sessions)

    # --- Lesen ---

    def search(self, query: str, limit: int = 5, topic: str | None = None) -> list[Hit]:
        return self.index.search(query, limit, topic)

    def context_for(self, user_text: str, person: str | None = None, *, brief: bool = False) -> str:
        """Relevante Erinnerungen als Text für den Systemprompt (leer, wenn nichts passt).
        Mit `person` kommen deren Notizen zuerst (Profil und mit ihrem Namen markierte Fakten).
        `brief`: wenige, kurze Auszüge für gesprochene Fragen."""
        try:
            hits = self._present(self.index.search(user_text, CONTEXT_HITS + 5))[:CONTEXT_HITS]
            if person:
                own = self._present(
                    [
                        h
                        for h in self.index.search(person, 5)
                        if person in h.note.tags and not _only_introduced(h.note)
                    ]
                )
                seen = {h.note.path for h in own}
                hits = [*own[: 1 if brief else 2], *[h for h in hits if h.note.path not in seen]][
                    : CONTEXT_HITS + 1
                ]
        except Exception:
            log.exception("Gedächtnissuche fehlgeschlagen")
            return ""
        if not hits:
            return ""
        if brief:
            hits = hits[:BRIEF_HITS]
        chars = BRIEF_CHARS if brief else CONTEXT_CHARS
        self.strength.used([h.note for h in hits])
        lines = [f"- [{h.note.topic}] {h.note.title}: {_gist(h.note, chars)}" for h in hits]
        return (
            "Erinnerungen aus dem Gedächtnis (können veraltet sein; nutze sie nur, wenn sie zur "
            "Frage passen, und erfinde nichts dazu):\n" + "\n".join(lines)
        )

    def _present(self, hits: list[Hit]) -> list[Hit]:
        """Treffer nach Passung und Stärke geordnet, ohne Verblasstes."""
        rows = [
            (h, s)
            for h in hits
            if h.note.topic not in _NOT_FOR_MODEL and (s := self.strength.of(h.note)) >= FADED
        ]
        rows.sort(key=lambda r: -r[0].score * (0.5 + 0.5 * r[1]))
        return [h for h, _ in rows]

    def cached_answer(self, question: str) -> knowledge.Cached | None:
        """Hat Claude diese (zeitlose) Frage schon einmal beantwortet?"""
        try:
            for hit in self.index.search(question, 3, topic=knowledge.TOPIC):
                if (cached := knowledge.matches(question, hit.note)) is not None:
                    return cached
        except Exception:
            log.exception("Wissens-Cache fehlgeschlagen")
        return None

    def list_notes(self) -> list[Note]:
        return sorted(self.store.all(), key=lambda n: (n.topic, n.title))

    # --- Schreiben ---

    def remember(
        self, title: str, text: str, topic: str = "allgemein", tags: list[str] | None = None
    ) -> str:
        if _SECRET.search(title) or _SECRET.search(text):
            raise NoteError(
                "Das sieht nach einem Passwort oder Schlüssel aus. "
                "Solche Angaben speichere ich nicht."
            )
        note = self.store.write(title, text, topic, tags)
        self.index.sync()
        return note.path

    def learn_fact(self, title: str, text: str, topic: str, tags: list[str]) -> bool:
        """Einen selbst erkannten Fakt ablegen. Sagt die Person etwas Neues zur selben Sache
        ("trinkt jetzt Tee"), gilt das Neue; das Alte bleibt als "Früher" stehen, statt daneben
        weiter als wahr zu gelten. False, wenn Cat das genauso schon wusste."""
        old = self._same_subject(title, topic, tags)
        if old is None:
            if any(slug(n.title) == slug(title) for n in self.store.all(topic)):
                # Gleiche Sache, andere Person: eigene Notiz, sonst vermischen sich beide
                title = f"{title} ({next((t for t in tags if t != 'auto'), 'Haushalt')})"
            self.remember(title, text, topic, tags)
            return True
        current, _, earlier = old.body.partition(f"\n\n{EARLIER}")
        if fold(current.strip()) == fold(text.strip()):
            self.strength.used([old])
            return False
        if _SECRET.search(text):
            raise NoteError("Das sieht nach einem Passwort oder Schlüssel aus.")
        day = old.changed or old.date
        past = [f"(bis {time.strftime('%Y-%m-%d')}, seit {day}) {' '.join(current.split())}"]
        past += [p for p in earlier.split(f"\n{EARLIER}") if p.strip()]
        body = f"{text.strip()}\n\n" + "\n".join(f"{EARLIER}{p.strip()}" for p in past[:3])
        self.store.replace(old, body)
        self.index.sync()
        return True

    def _same_subject(self, title: str, topic: str, tags: list[str]) -> Note | None:
        """Die selbst gemerkte Notiz derselben Person zur selben Sache (gleicher Titel)."""
        wanted = knowledge.stems(title)
        people = set(tags) - {"auto"}
        for note in self.store.all(topic):
            if "auto" not in note.tags or people != set(note.tags) - {"auto"}:
                continue
            have = re.sub(r" \([^()]+\)$", "", note.title)
            if slug(have) == slug(title) or (wanted and wanted == knowledge.stems(have)):
                return note
        return None

    def fact_titles(self, person: str | None, limit: int = 12) -> list[str]:
        """Titel der selbst gemerkten Fakten einer Person: Das Modell soll sie wiederverwenden."""
        return [
            n.title
            for n in self.store.all()
            if "auto" in n.tags and (person in n.tags if person else len(n.tags) == 1)
        ][:limit]

    def delete(self, path: str) -> bool:
        gone = self.store.delete(path)
        self.index.sync()
        return gone

    def remember_answer(self, question: str, answer: str, has_pages: bool = False) -> bool:
        """Antwort von Claude als Wissens-Notiz ablegen (nur zeitlose, allgemeine Fragen)."""
        if not knowledge.cacheable(question, answer, has_pages):
            return False
        title = knowledge.title_of(question)
        try:
            self.store.delete(f"{knowledge.TOPIC}/{slug(title)}.md")  # neue Antwort ersetzt alte
            self.store.write(
                title,
                f"Frage: {question.strip()}\n\nAntwort: {answer.strip()}",
                knowledge.TOPIC,
                ["claude", "wissen"],
            )
            self.index.sync()
        except NoteError:
            return False
        return True

    def forget(self, query: str) -> str:
        """Eine Notiz anhand von Stichwörtern löschen, wenn eindeutig. Gibt eine Meldung zurück."""
        wanted = knowledge.stems(query)
        if not wanted:
            return "Sag mir bitte, was ich vergessen soll."
        candidates = [
            h.note
            for h in self.index.search(query, 8)
            if wanted & (knowledge.stems(h.note.title) | knowledge.stems(h.note.body[:200]))
        ]
        if not candidates:
            return "Dazu habe ich keine Notiz gefunden."
        if len(candidates) > 1:
            names = "; ".join(f"{n.title} ({n.topic})" for n in candidates[:4])
            return f"Das passt zu mehreren Notizen: {names}. Welche soll ich vergessen?"
        note = candidates[0]
        self.store.delete(note.path)
        self.index.sync()
        return f"Vergessen: {note.title}."


def _only_introduced(note: Note) -> bool:
    """ "Roman gehört zum Haushalt (... kennengelernt)": sagt dem Modell nichts Neues."""
    return note.topic == "personen" and "kennengelernt)" in note.body and "\n" not in note.body


def _gist(note: Note, limit: int) -> str:
    """Der Kern der Notiz. Ergänzte Notizen wachsen unten: Das Neueste zählt zuerst, Überholtes
    ("Früher ...") gar nicht."""
    if note.topic in (knowledge.TOPIC, "gespraeche"):
        return _shorten(note.body, limit)
    parts = [p for p in note.body.split("\n\n") if p.strip() and not p.startswith(EARLIER)]
    return _shorten(" ".join(reversed(parts)), limit)


def _shorten(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def build_memory_tools(memory: MemoryService) -> list[Tool]:
    async def memory_search(args: dict[str, Any], _: ToolContext) -> str:
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ToolError("Parameter 'query' fehlt.")
        topic = args.get("topic")
        hits = await asyncio.to_thread(
            memory.search, query, 5, topic if isinstance(topic, str) and topic else None
        )
        if not hits:
            return "Dazu habe ich keine Erinnerung gefunden."
        await asyncio.to_thread(memory.strength.used, [hits[0].note])
        return "\n\n".join(
            f"[{h.note.topic}] {h.note.title} ({h.note.date})\n{_shorten(h.note.body, 800)}"
            for h in hits
        )

    async def memory_write(args: dict[str, Any], _: ToolContext) -> str:
        title, text = args.get("title"), args.get("text")
        if not isinstance(title, str) or not isinstance(text, str):
            raise ToolError("Parameter 'title' und 'text' werden benötigt.")
        topic = args.get("topic") if isinstance(args.get("topic"), str) else "allgemein"
        raw_tags = args.get("tags")
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else None
        try:
            path = await asyncio.to_thread(memory.remember, title, text, topic or "allgemein", tags)
        except NoteError as exc:
            raise ToolError(str(exc)) from exc
        return f"Gemerkt unter '{path}'."

    async def memory_list(args: dict[str, Any], _: ToolContext) -> str:
        topic = args.get("topic")
        notes = await asyncio.to_thread(
            memory.store.all, topic if isinstance(topic, str) and topic else None
        )
        if not notes:
            return (
                "Das Gedächtnis ist leer."
                if not topic
                else f"Im Thema '{topic}' ist nichts gespeichert."
            )
        return "\n".join(
            f"{n.topic} | {n.title} | {n.date} | {', '.join(n.tags)}" for n in notes[:100]
        )

    async def memory_forget(args: dict[str, Any], _: ToolContext) -> str:
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ToolError("Parameter 'query' fehlt.")
        return await asyncio.to_thread(memory.forget, query)

    return [
        Tool(
            name="memory_search",
            description=(
                "Sucht im Gedächtnis (Notizen über den Haushalt, Vorlieben, frühere Gespräche). "
                "Nutze es, wenn die Antwort von Wissen über den Nutzer oder früher "
                "Besprochenem abhängt."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Suchbegriffe."},
                    "topic": {"type": "string", "description": "Optional: nur dieses Thema."},
                },
                "required": ["query"],
            },
            handler=memory_search,
        ),
        Tool(
            name="memory_write",
            description=(
                "Merkt sich etwas dauerhaft. Nur auf ausdrückliche Bitte ('merk dir ...') oder bei "
                "klar dauerhaften Fakten wie Vorlieben. Keine Passwörter, Schlüssel oder "
                "Tagesnotizen. "
                "Gleicher Titel im gleichen Thema ergänzt die Notiz."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Kurzer Titel, z. B. 'Kaffee'."},
                    "text": {"type": "string", "description": "Der Inhalt als ein bis zwei Sätze."},
                    "topic": {"type": "string", "description": "Thema, z. B. 'vorlieben'."},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "text"],
            },
            handler=memory_write,
        ),
        Tool(
            name="memory_forget",
            description=(
                "Vergisst eine gespeicherte Notiz auf Wunsch des Nutzers ('vergiss, dass ...'). "
                "Löscht nur, wenn genau eine Notiz passt."
            ),
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Stichwörter."}},
                "required": ["query"],
            },
            handler=memory_forget,
            risk="medium",
        ),
        Tool(
            name="memory_list",
            description="Listet gespeicherte Notizen (Thema, Titel, Datum, Tags).",
            parameters={"type": "object", "properties": {"topic": {"type": "string"}}},
            handler=memory_list,
        ),
    ]
