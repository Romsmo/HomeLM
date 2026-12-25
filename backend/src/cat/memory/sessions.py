"""Gesprächsverlauf je Sitzung (JSON-Zeilen) und Zusammenfassung alter Gespräche in Notizen."""

import asyncio
import json
import logging
import time
from pathlib import Path

from cat.files_atomic import write_atomic
from cat.intents.text import tokenize
from cat.llm.base import LLMError, LLMProvider, TextDelta
from cat.memory.notes import NoteStore

log = logging.getLogger("cat.memory")

MAX_TRANSCRIPT = 12000
RECALL_FILES = 30
_DAYS = {"gestern": 1, "vorgestern": 2}
_RECALL_WORDS = frozenset(
    "gestern vorgestern vorhin letztens neulich damals frueher letzte letzten letztes habe haben "
    "hast hatte gesagt gefragt gesprochen erzaehlt besprochen geredet erwaehnt gemeint unterhalten "
    "ueber wann worueber noch weisst dass eigentlich nochmal welche welcher dich dir mich".split()
)
SUMMARY_SYSTEM = (
    "Du fasst ein Gespräch zwischen einem Haushaltsmitglied und dem Assistenten Cat zusammen. "
    "Schreibe auf Deutsch 3 bis 8 kurze Stichpunkte (Markdown-Liste) mit dem, was später "
    "nützlich sein kann: Wünsche, Vorlieben, Entscheidungen, offene Aufgaben, Fakten über den "
    "Haushalt. Keine Floskeln, keine Passwörter oder Schlüssel. Wenn nichts Bleibendes "
    "vorkam, antworte mit dem einen Wort: LEER."
)


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


class SessionLog:
    def __init__(self, directory: Path, enabled: bool = True) -> None:
        self._dir = directory
        self._enabled = enabled
        self.session_id = new_session_id()

    def new_session(self) -> None:
        self.session_id = new_session_id()

    def _path(self, session_id: str | None = None) -> Path:
        return self._dir / f"{session_id or self.session_id}.jsonl"

    def append(self, role: str, text: str) -> None:
        if not self._enabled or not text.strip():
            return
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            line = json.dumps({"ts": time.time(), "role": role, "text": text}, ensure_ascii=False)
            with self._path().open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            log.exception("Sitzungsverlauf nicht schreibbar")

    def read(self, session_id: str) -> list[dict[str, object]]:
        path = self._path(session_id)
        if not path.is_file():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def forget(self, since: float) -> int:
        """Löscht alle Zeilen ab diesem Zeitpunkt, in allen Sitzungen. Gibt ihre Zahl zurück."""
        gone = 0
        for path in self._dir.glob("*.jsonl") if self._dir.is_dir() else ():
            if path.stat().st_mtime < since:
                continue
            rows = self.read(path.stem)
            keep = [r for r in rows if float(str(r.get("ts") or 0)) < since]
            gone += len(rows) - len(keep)
            if keep:
                lines = [json.dumps(r, ensure_ascii=False) for r in keep]
                write_atomic(path, "\n".join(lines) + "\n")
            else:
                path.unlink()
        return gone

    def recall(self, question: str, limit: int = 2, now: float | None = None) -> str:
        """Frühere Gespräche zu dieser Frage ("Was habe ich gestern über Lena gesagt?"), sonst "".
        Durchsucht die letzten Sitzungen wörtlich: Verlauf ist nicht zusammengefasst."""
        if not self._dir.is_dir():
            return ""
        now = now or time.time()
        words = set(tokenize(question))
        back = next((d for w, d in _DAYS.items() if w in words), None)
        day = time.strftime("%Y-%m-%d", time.localtime(now - back * 86400)) if back else None
        wanted = {t[:5] for t in words if len(t) >= 4 and t not in _RECALL_WORDS}
        found: list[tuple[int, float, str]] = []
        for path in sorted(self._dir.glob("*.jsonl"), reverse=True)[:RECALL_FILES]:
            rows = self.read(path.stem)
            for i, row in enumerate(rows):
                text, ts = str(row.get("text", "")), row.get("ts")
                if row.get("role") != "user" or not isinstance(ts, int | float):
                    continue
                stamp = time.localtime(ts)
                if now - ts < 60 or (day and time.strftime("%Y-%m-%d", stamp) != day):
                    continue  # die laufende Frage selbst oder ein anderer Tag
                reply = rows[i + 1] if i + 1 < len(rows) else {}
                answer = str(reply.get("text", "")) if reply.get("role") == "assistant" else ""
                hits = len(wanted & {t[:5] for t in tokenize(f"{text} {answer}")})
                if hits or (not wanted and day):
                    when = time.strftime("%d.%m. %H:%M", stamp)
                    line = f"- {when} Nutzer: {text[:140]} Cat: {answer[:140]}"
                    found.append((hits, ts, line))
        found.sort(key=lambda f: (-f[0], -f[1]))
        if not found:
            return "In früheren Gesprächen steht dazu nichts. Sag das ehrlich."
        return "Aus früheren Gesprächen:\n" + "\n".join(line for _, _, line in found[:limit])

    def old_unsummarized(self, min_age_days: float, now: float | None = None) -> list[str]:
        """Sitzungen, die älter als `min_age_days` sind, nicht laufen und noch keine Notiz haben."""
        if not self._dir.is_dir():
            return []
        now = now or time.time()
        found = []
        for path in sorted(self._dir.glob("*.jsonl")):
            if path.stem == self.session_id or path.with_suffix(".done").exists():
                continue
            if now - path.stat().st_mtime >= min_age_days * 86400:
                found.append(path.stem)
        return found

    def mark_done(self, session_id: str) -> None:
        self._path(session_id).with_suffix(".done").write_text("ok\n", encoding="utf-8")


def transcript(rows: list[dict[str, object]]) -> str:
    names = {"user": "Nutzer", "assistant": "Cat"}
    text = "\n".join(
        f"{names.get(str(r.get('role')), 'System')}: {r.get('text', '')}" for r in rows
    )
    return text[-MAX_TRANSCRIPT:]


async def summarize_old_sessions(
    sessions: SessionLog,
    notes: NoteStore,
    provider: LLMProvider,
    min_age_days: float = 3.0,
) -> int:
    """Fasst alte Sitzungen per LLM zusammen (Thema "gespraeche"). Gibt die Zahl der Notizen zurück.

    Fehler (z. B. kein Internet) lassen die Sitzung unberührt, der nächste Start versucht es erneut.
    """
    written = 0
    for session_id in sessions.old_unsummarized(min_age_days):
        rows = sessions.read(session_id)
        if len([r for r in rows if r.get("role") == "user"]) < 2:
            sessions.mark_done(session_id)  # zu kurz, nichts Bleibendes zu erwarten
            continue
        try:
            parts = [
                event.text
                async for event in provider.stream(
                    SUMMARY_SYSTEM, [{"role": "user", "content": transcript(rows)}], []
                )
                if isinstance(event, TextDelta)
            ]
        except LLMError as exc:
            log.warning("Zusammenfassung von %s nicht möglich: %s", session_id, exc)
            return written
        summary = "".join(parts).strip()
        if summary and summary.upper() != "LEER":
            date = f"{session_id[:4]}-{session_id[4:6]}-{session_id[6:8]}"
            await asyncio.to_thread(
                notes.write,
                f"Gespräch {date} {session_id[9:13]}",
                summary,
                "gespraeche",
                ["gespräch"],
            )
            written += 1
        sessions.mark_done(session_id)
    return written
