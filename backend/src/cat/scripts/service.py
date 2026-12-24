"""Python-Skripte speichern und ausführen (docs/scripts.md).

Ausgeführt wird nur in der Sandbox (sandbox/worker.py): eigener Container ohne Netzwerk, ohne
Zugriff auf Geräte, Dateien des Hauses oder Cats Daten, mit Zeit- und Speicherlimit. Läuft sie
nicht, läuft auch kein Skript.
"""

import json
import logging
import os
import time
from collections.abc import Mapping
from pathlib import Path

from pydantic import ValidationError

from cat.files_atomic import write_atomic
from cat.intents.text import fold
from cat.sandbox.client import SandboxClient, SandboxError
from cat.scripts.model import (
    Script,
    ScriptError,
    ScriptResult,
    convert,
    find_main,
    params_of,
    result_of,
)

log = logging.getLogger("cat.scripts")

MAX_SCRIPTS = 100
LIMIT_S = 15
_MARK = "\x1eCAT-ERGEBNIS "
# Der Code läuft über exec, damit Zeilennummern in Fehlern zum gespeicherten Skript passen.
_HARNESS = """\
import json, sys
_werte = json.loads({args!r})
_raum = {{"__name__": "skript", "daten": _werte}}
exec(compile(json.loads({code!r}), "skript", "exec"), _raum)
_wert = _raum["main"](**_werte) if {has_main} else None
sys.stdout.flush()
print("\\n" + {mark!r} + json.dumps(_wert, default=str, ensure_ascii=False))
"""


class ScriptLibrary:
    def __init__(self, path: Path, sandbox: SandboxClient | None) -> None:
        self._path = path
        self.sandbox = sandbox
        self._scripts: dict[str, Script] = {}
        self._load()

    # --- Speicher ---

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            loaded = [Script.model_validate(row) for row in raw["scripts"]]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            broken = self._path.with_name(self._path.name + ".kaputt")
            log.error("%s ist unlesbar und wird als %s aufgehoben", self._path, broken.name)
            try:
                os.replace(self._path, broken)
            except OSError:
                log.warning("Die unlesbare Datei ließ sich nicht umbenennen")
            return
        self._scripts = {s.id: s for s in loaded}

    def _save(self) -> None:
        rows = [s.model_dump() for s in self._scripts.values()]
        write_atomic(self._path, json.dumps({"scripts": rows}, ensure_ascii=False, indent=1))

    def all(self) -> list[Script]:
        return sorted(self._scripts.values(), key=lambda s: s.name.lower())

    def get(self, script_id: str) -> Script | None:
        return self._scripts.get(script_id)

    def find(self, ref: str) -> Script | None:
        """Über id oder Namen."""
        key = fold(ref).strip()
        return self._scripts.get(ref) or next(
            (s for s in self._scripts.values() if fold(s.name).strip() == key), None
        )

    def check(self, script: Script) -> None:
        """Wirft ScriptError, wenn sich das Skript so nicht speichern lässt."""
        params_of(script.code)
        other = self.find(script.name)
        if other is not None and other.id != script.id:
            raise ScriptError(f"Ein Skript „{other.name}“ gibt es schon.")
        if script.id not in self._scripts and len(self._scripts) >= MAX_SCRIPTS:
            raise ScriptError(f"Mehr als {MAX_SCRIPTS} Skripte gehen nicht.")

    def put(self, script: Script) -> None:
        self.check(script)
        script.updated = time.time()
        self._scripts[script.id] = script
        self._save()

    def delete(self, script_id: str) -> bool:
        if self._scripts.pop(script_id, None) is None:
            return False
        self._save()
        return True

    def draft(self, scripts: list[Script]) -> "ScriptLibrary":
        """Kopie mit noch nicht gespeicherten Skripten, um Vorschläge von Claude zu prüfen."""
        copy = object.__new__(ScriptLibrary)
        copy._path, copy.sandbox = Path(os.devnull), self.sandbox
        copy._scripts = {**self._scripts, **{s.id: s for s in scripts}}
        return copy

    # --- Ausführen ---

    async def run(self, code: str, args: Mapping[str, str]) -> ScriptResult:
        """Führt den Code mit den Übergabewerten aus. Wirft ScriptError mit lesbarer Meldung."""
        if self.sandbox is None:
            raise ScriptError("Die Code-Sandbox ist ausgeschaltet (CAT_SANDBOX).")
        params = params_of(code)
        has_main = find_main(code) is not None
        values: dict[str, object] = dict(args)
        if has_main:
            known = {p.name for p in params}
            if extra := sorted(set(args) - known):
                raise ScriptError(f"Das Skript kennt den Übergabewert „{extra[0]}“ nicht.")
            values = {}
            for param in params:
                given = args.get(param.name, "")
                if given.strip():
                    values[param.name] = convert(param, given)
                elif param.required:
                    raise ScriptError(f"Der Übergabewert „{param.name}“ fehlt.")
        program = _HARNESS.format(
            args=json.dumps(values, ensure_ascii=False),
            code=json.dumps(code, ensure_ascii=False),
            has_main=has_main,
            mark=_MARK,
        )
        try:
            result = await self.sandbox.run(program, LIMIT_S)
        except SandboxError as exc:
            raise ScriptError(str(exc)) from exc
        if result.timed_out:
            raise ScriptError(f"Das Skript hat länger als {LIMIT_S} Sekunden gebraucht.")
        if not result.ok:
            raise ScriptError(f"Das Skript ist abgebrochen: {_reason(result.stderr)}")
        printed, mark, raw = result.stdout.rpartition(_MARK)
        if has_main and not mark:
            raise ScriptError("Das Skript hat sich vorzeitig beendet oder zu viel ausgegeben.")
        try:
            value = json.loads(raw) if mark else None
        except ValueError:
            raise ScriptError("Die Rückgabe des Skripts ist zu lang.") from None
        return result_of(value, (printed if mark else result.stdout).strip(), result.duration_ms)


def _reason(stderr: str) -> str:
    """Letzte Zeile des Python-Fehlers und die Zeile im Skript des Nutzers."""
    lines = [line.strip() for line in stderr.strip().splitlines() if line.strip()]
    where = [x for x in lines if x.startswith('File "skript"')]
    line = where[-1].split("line ")[-1].split(",")[0] if where else ""
    last = lines[-1][:300] if lines else "ohne Meldung"
    return f"{last}{f' (Zeile {line})' if line else ''}"
