"""Was Claude sich bei der Fehlersuche ansehen darf. Alles hier liest nur."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cat
from cat.admin_ops import overview_of
from cat.audit import read_tail
from cat.doctor.logfile import entries, is_problem
from cat.quick.stage import who_answers

if TYPE_CHECKING:
    from cat.state import AppState

LOOK_CHARS = 7000
CODE_LINES = 160
SOURCE = Path(cat.__file__).parent

Look = Callable[["AppState", dict[str, Any]], Awaitable[str]]


class LookError(Exception):
    """Geht so nicht. Die Meldung bekommt Claude."""


def _text(ask: dict[str, Any], key: str) -> str:
    value = ask.get(key)
    return str(value).strip()[:200] if value is not None else ""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _newest(rows: list[str], limit: int = LOOK_CHARS) -> str:
    """Die neuesten Zeilen, die hineinpassen, älteste zuerst. `rows` ist älteste zuerst."""
    out: list[str] = []
    size = 0
    for row in reversed(rows):
        row = row if len(row) <= 2500 else f"{row[:700]}\n…\n{row[-1700:]}"
        size += len(row) + 1
        if size > limit:
            out.append(f"(ältere Einträge weggelassen, insgesamt {len(rows)})")
            break
        out.append(row)
    return "\n".join(reversed(out)) or "nichts gefunden"


def _first(rows: list[str], limit: int = LOOK_CHARS) -> str:
    out: list[str] = []
    size = 0
    for i, row in enumerate(rows):
        size += len(row) + 1
        if size > limit:
            out.append(f"(noch {len(rows) - i} weitere, suche genauer)")
            break
        out.append(row)
    return "\n".join(out) or "nichts gefunden"


async def status(state: "AppState", _: dict[str, Any]) -> str:
    data = overview_of(state)
    data["started_at"] = time.strftime("%d.%m. %H:%M", time.localtime(data["started_at"]))
    rows = [f"Überblick: {_json(data)}"]
    rows += [
        f"Anzeige {w.id}: {w.status}{f' ({w.error})' if w.error else ''}"
        for w in state.widgets.values()
    ]
    found = await asyncio.to_thread(entries, state.settings.log_file)
    bad = [e for e in found if is_problem(e)]
    rows.append(f"Warnungen und Fehler im Log: {len(bad)}, die letzten:")
    rows.append(_newest([e[:400] for e in bad[-6:]], 2500))
    return "\n".join(rows)


async def log(state: "AppState", ask: dict[str, Any]) -> str:
    needle = _text(ask, "suche").lower()
    found = await asyncio.to_thread(entries, state.settings.log_file)
    return _newest(
        [e for e in found if needle in e.lower() and (is_problem(e) or not ask.get("nur_fehler"))]
    )


async def audit(state: "AppState", ask: dict[str, Any]) -> str:
    needle = _text(ask, "suche").lower()
    rows = await asyncio.to_thread(read_tail, state.settings.audit_file)
    lines = [_json(r) for r in reversed(rows) if not (ask.get("nur_fehler") and r.get("ok"))]
    return _newest([line for line in lines if needle in line.lower()])


async def talk(state: "AppState", _: dict[str, Any]) -> str:
    return _newest(
        [
            f"{time.strftime('%H:%M:%S', time.localtime(m.ts))} {m.role}: {m.text[:400]}"
            for m in state.chat[-30:]
        ]
    )


async def sentence(state: "AppState", ask: dict[str, Any]) -> str:
    text = _text(ask, "satz")
    if not text:
        raise LookError("„satz“ fehlt.")
    return _json(await who_answers(state, text))


async def devices(state: "AppState", ask: dict[str, Any]) -> str:
    service = state.devices
    query = _text(ask, "suche")
    if query:
        ids = {d.id for d in service.search(query, 25)}
        specs = [s for s in service.specs if s.id in ids or s.id == query]
    else:
        specs = [s for s in service.specs if s.listed]
    rows = []
    for spec in specs:
        info = service.info(spec)
        row = {
            "id": spec.id,
            "name": spec.name,
            "raum": spec.room,
            "art": spec.type,
            "zustand": f"{info.state}{info.unit or ''}",
            "erreichbar": info.online,
            "schaltbar": info.controllable,
        }
        if query:
            row |= {
                "item": spec.item,
                "sichtbar": spec.listed,
                "gesperrt": spec.locked,
                "weitere_namen": spec.synonyms,
                "risiko": spec.effective_risk,
            }
        rows.append(_json(row))
    return _first(rows)


async def settings(state: "AppState", _: dict[str, Any]) -> str:
    rows = []
    for field in state.settings_store.listing():
        row = {"name": field["key"], "titel": field["label"], "wert": field["value"]}
        if field["options"]:
            row["auswahl"] = [o["value"] for o in field["options"]]
        if field["pending"]:
            row["gilt"] = "erst nach einem Neustart"
        rows.append(_json(row))
    s = state.settings
    fixed = {
        "openhab_url": s.openhab_url,
        "ollama_url": s.ollama_url,
        "claude_url": s.claude_url,
        "music_url": s.music_url,
        "audio_url": s.audio_url,
        "local_model": s.local_model,
        "calendar_openhab": s.calendar_openhab,
        "news": s.news,
        "radio": s.radio,
        "sandbox": s.sandbox,
    }
    return _first([*rows, f"Nur in der .env auf dem Server: {_json(fixed)}"])


async def satellites(state: "AppState", _: dict[str, Any]) -> str:
    rows = [_json({"art": "satellit", **r}) for r in state.satellites.listing()]
    if state.esphome is not None:
        if state.esphome.error:
            rows.append(f"Fehler: {state.esphome.error}")
        rows += [_json({"art": "echo", **x.status()}) for x in state.esphome.links.values()]
    return _first(rows)


async def learned(state: "AppState", _: dict[str, Any]) -> str:
    names = {s.id: s.name for s in state.devices.specs}
    rows = [
        _json({"kurzbefehl": r["phrase"], "tut": r["does"], "aktiv": r["active"]})
        for r in state.learner.listing()
    ]
    rows += [
        _json({"begriff": r["term"], "meint": [names.get(i, i) for i in r["ids"]]})
        for r in state.lexicon.listing()
    ]
    return _first(rows)


async def routines(state: "AppState", _: dict[str, Any]) -> str:
    rows = [
        _json(
            {
                "quick": e.name,
                "an": e.enabled,
                "saetze": e.phrases,
                "tut": state.quick.describe(e.steps),
            }
        )
        for e in state.quick.store.all()
    ]
    for skill in state.skills.store.all():
        keep = {"name", "status", "phrases", "triggers", "steps", "runs", "last_error"}
        rows.append(_json({"skill": skill.model_dump(mode="json", by_alias=True, include=keep)}))
    return _first(rows)


def _source_files() -> list[Path]:
    return sorted(SOURCE.rglob("*.py"))


def _code(ask: dict[str, Any]) -> str:
    name = _text(ask, "datei").removeprefix("cat/")
    if name:
        path = next((p for p in _source_files() if p.relative_to(SOURCE).as_posix() == name), None)
        if path is None:
            raise LookError(f"Die Datei „{name}“ gibt es nicht. Suche zuerst mit „suche“.")
        lines = path.read_text(encoding="utf-8").splitlines()
        try:
            start = max(1, int(ask.get("ab") or 1))
        except (TypeError, ValueError):
            start = 1
        part = lines[start - 1 : start - 1 + CODE_LINES]
        head = f"{name}, {len(lines)} Zeilen"
        return "\n".join([head, *(f"{start + i}: {line}" for i, line in enumerate(part))])
    needle = _text(ask, "suche").lower()
    if len(needle) < 3:
        raise LookError("Gib „suche“ (mindestens 3 Zeichen) oder „datei“ an.")
    hits = []
    for path in _source_files():
        rel = path.relative_to(SOURCE).as_posix()
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if needle in line.lower():
                hits.append(f"{rel}:{i}: {line.strip()[:160]}")
    return _first(hits, 5000)


async def code(_: "AppState", ask: dict[str, Any]) -> str:
    return (await asyncio.to_thread(_code, ask))[:LOOK_CHARS]


# Name im Prompt -> (Anzeige für den Nutzer, Funktion)
LOOKS: dict[str, tuple[str, Look]] = {
    "status": ("Status", status),
    "log": ("Log", log),
    "protokoll": ("Protokoll", audit),
    "gespraech": ("Gespräch mit Cat", talk),
    "satz": ("Satz geprüft", sentence),
    "geraete": ("Geräte", devices),
    "einstellungen": ("Einstellungen", settings),
    "satelliten": ("Satelliten", satellites),
    "gelerntes": ("Gelerntes", learned),
    "ablaeufe": ("Quick-Responses und Skills", routines),
    "code": ("Programmcode", code),
}


def label(ask: dict[str, Any]) -> str:
    """Für den Nutzer: was Claude sich ansieht."""
    title = LOOKS[str(ask.get("was"))][0]
    detail = _text(ask, "satz") or _text(ask, "suche") or _text(ask, "datei")
    return f"{title}: {detail}" if detail else title
