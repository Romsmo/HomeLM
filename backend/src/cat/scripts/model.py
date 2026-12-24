"""Datenmodell der Python-Skripte (docs/scripts.md): Code, Übergabewerte und Rückgabe."""

import ast
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_CODE = 12_000
MAX_TEXT = 2000
ParamKind = Literal["text", "zahl", "janein", "offen"]

_KINDS: dict[str, ParamKind] = {"int": "zahl", "float": "zahl", "str": "text", "bool": "janein"}
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_YES = frozenset("ja true wahr an 1 yes".split())
_NO = frozenset("nein false falsch aus 0 no".split())


class ScriptError(Exception):
    """Deutsche Meldung, die der Nutzer oder Claude sehen darf."""


@dataclass(frozen=True)
class Param:
    name: str
    kind: ParamKind
    required: bool
    default: str = ""


class Script(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)
    code: str = Field(min_length=1, max_length=MAX_CODE)
    origin: Literal["user", "claude"] = "user"
    created: float = Field(default_factory=time.time)
    updated: float = Field(default_factory=time.time)

    @property
    def params(self) -> list[Param]:
        return params_of(self.code)


@dataclass
class ScriptResult:
    text: str
    fields: dict[str, str] = field(default_factory=dict)  # aus einem zurückgegebenen dict
    printed: str = ""
    duration_ms: int = 0


def find_main(code: str) -> ast.FunctionDef | None:
    try:
        tree = ast.parse(code, "skript")
    except (SyntaxError, ValueError) as exc:
        line = f" in Zeile {exc.lineno}" if isinstance(exc, SyntaxError) and exc.lineno else ""
        reason = exc.msg if isinstance(exc, SyntaxError) else str(exc)
        raise ScriptError(f"Der Python-Code ist fehlerhaft{line}: {reason}.") from exc
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "main":
            raise ScriptError("main darf nicht async sein.")
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
    return found[-1] if found else None


def params_of(code: str) -> list[Param]:
    """Die Übergabewerte stehen in der Signatur von `main`. Ohne `main` gibt es keine."""
    main = find_main(code)
    if main is None:
        return []
    args = main.args
    if args.vararg or args.kwarg or args.posonlyargs:
        raise ScriptError("main darf nur benannte Übergabewerte haben (kein *args, **kwargs, /).")
    defaults: list[ast.expr | None] = [None] * (len(args.args) - len(args.defaults))
    pairs = list(zip([*args.args, *args.kwonlyargs],
                     [*defaults, *args.defaults, *args.kw_defaults], strict=True))  # fmt: skip
    return [_param(arg, default) for arg, default in pairs]


def _param(arg: ast.arg, default: ast.expr | None) -> Param:
    if not _KEY.match(arg.arg):
        raise ScriptError(
            f"Der Übergabewert „{arg.arg}“ darf nur Kleinbuchstaben ohne Umlaute, Ziffern und _ "
            "enthalten."
        )
    kind: ParamKind = "offen"
    if isinstance(arg.annotation, ast.Name):
        kind = _KINDS.get(arg.annotation.id, "offen")
    shown = ""
    if default is not None:
        try:
            value = ast.literal_eval(default)
        except ValueError:
            value = None
        if kind == "offen" and value is not None:
            kind = _KINDS.get(type(value).__name__, "offen")
        shown = "" if value is None else as_text(value)
    return Param(arg.arg, kind, default is None, shown)


def convert(param: Param, value: str) -> Any:
    """Werte aus Sätzen und Formularen sind Text. Zahlen werden Zahlen, wenn der Übergabewert eine
    ist oder keine Angabe hat."""
    text = value.strip()
    if param.kind == "text":
        return value
    if param.kind == "janein":
        if text.lower() in _YES | _NO:
            return text.lower() in _YES
        raise ScriptError(f"„{param.name}“ braucht ja oder nein, nicht „{value}“.")
    try:
        number = float(text.replace(",", "."))
        if number != number or abs(number) == float("inf"):
            raise ValueError
    except ValueError:
        if param.kind == "zahl":
            raise ScriptError(f"„{param.name}“ braucht eine Zahl, nicht „{value}“.") from None
        return value
    return int(number) if number.is_integer() else number


def as_text(value: Any) -> str:
    """Rückgabewert als Text, wie ihn Platzhalter brauchen."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "ja" if value else "nein"
    if isinstance(value, float):
        rounded = round(value, 6)
        return str(int(rounded)) if rounded.is_integer() else str(rounded)
    if isinstance(value, list):
        return ", ".join(as_text(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def result_of(value: Any, printed: str, duration_ms: int) -> ScriptResult:
    fields: dict[str, str] = {}
    if isinstance(value, dict):
        fields = {
            k: as_text(v)[:MAX_TEXT]
            for k, v in list(value.items())[:30]
            if isinstance(k, str) and _KEY.match(k)
        }
        text = fields.get("text") or as_text(value)
    else:
        text = as_text(value) if value is not None else printed
    return ScriptResult(text[:MAX_TEXT], fields, printed[:MAX_TEXT], duration_ms)
