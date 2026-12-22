"""Claude als Aufseher von Cat (siehe docs/claude.md, "Claude als Aufseher").

Kommt das lokale Modell nicht weiter, übernimmt Claude nicht nur mit Text: Es bekommt den
Gerätekatalog und Cats Werkzeuge und kann

- Werkzeuge über Cat ausführen lassen (Übersteuern des lokalen Modells),
- das lokale Modell im Hintergrund selbst anweisen ("prompten") und das Ergebnis prüfen,
- Cat Begriffe beibringen (Lexikon), damit dieselbe Anfrage künftig lokal klappt,

und mehrere Runden mit den Ergebnissen arbeiten. Gesichert ist das im Backend, nicht im Prompt:
Claude führt nie selbst etwas aus, Cat ruft seine eigenen Werkzeuge auf (Allowlist, Risikostufen
und Bestätigungen gelten unverändert), `set_state` nur, wenn der Nutzer etwas verlangt hat, jede
Aktion steht im Audit-Log (`source: claude`), und mehr als `max_rounds` Runden gibt es nicht.
"""

import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from cat.agent.tools import ToolContext, ToolError, ToolRegistry, ToolTrace
from cat.audit import AuditLog
from cat.claude.bridge import ClaudeBridge, ClaudeResult
from cat.claude.plan import (
    SUPERVISOR_PROTOCOL,
    SUPERVISOR_TOOLS,
    Action,
    Step,
    Teach,
    catalog_text,
    parse_step,
    render_round,
    tools_text,
)
from cat.claude.text import CLAUDE_SYSTEM, build_prompt, strip_footer
from cat.devices.commands import DeviceError
from cat.devices.models import DeviceInfo
from cat.devices.service import DeviceService
from cat.intents.lexicon import Lexicon
from cat.intents.text import (
    intent_kind,
    negated_or_reported,
    power_conflict,
    shutter_conflict,
    shutter_intent,
)
from cat.people.parse import parse_yes_no
from cat.ws.protocol import ChatMessage

log = logging.getLogger("cat.claude")

OVERALL_TIMEOUT_S = 420.0  # alle Runden zusammen
LAST_ROUND_HINT = (
    'Das ist die letzte Runde: Antworte jetzt mit normalem Text oder mit "say" (keine weiteren '
    "Aktionen mehr)."
)


@dataclass
class LocalOutcome:
    """Was das lokale Modell auf eine Anweisung von Claude getan hat."""

    text: str
    trace: list[ToolTrace] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)
    stuck: bool = False


# Anweisung -> Ergebnis des lokalen Modells (vom Router bereitgestellt, siehe agent/router.py).
LocalRunner = Callable[[str], Awaitable[LocalOutcome]]


@dataclass
class Outcome:
    ok: bool
    text: str = ""
    kind: str = ""  # Fehlerart der Brücke (limit, auth, ...)
    message: str = ""
    acted: bool = False  # Claude hat etwas ausführen lassen oder etwas beigebracht
    trace: list[ToolTrace] = field(default_factory=list)
    taught: list[str] = field(default_factory=list)
    rounds: int = 0
    duration_s: float = 0.0


_READ_TOOLS = frozenset({"list_devices", "get_state", "list_automations", "memory_search"})


@dataclass
class _Result:
    text: str
    ok: bool
    problem: str = ""  # Fehler einer Aktion in Worten für den Nutzer (nicht bei "teach")


def _state_text(info: DeviceInfo) -> str:
    """Zustand für den Katalog, Rollläden und Markisen verständlich (0 = offen, 100 = zu)."""
    if info.state is None:
        return ""
    if info.type == "shutter":
        try:
            level = float(info.state)
        except ValueError:
            return info.state
        if level <= 0:
            return "offen"
        return "zu" if level >= 100 else f"{level:g} Prozent zu"
    return f"{info.state}{(' ' + info.unit) if info.unit else ''}"


def may_switch(history: list[ChatMessage]) -> bool:
    """Hat der Nutzer zuletzt etwas verlangt, das Cat schalten darf? Ein Befehl zählt, ebenso ein
    kurzes "ja" auf eine Rückfrage von Cat. Fragen, Feststellungen, Rückblicke und "nein" nie."""
    turns = [m for m in history if m.role in ("user", "assistant") and m.text.strip()]
    if not turns or turns[-1].role != "user":
        return False
    text = turns[-1].text
    kind = intent_kind(text)
    if kind == "act":
        return True
    if kind == "read":
        return False
    earlier = turns[-2] if len(turns) >= 2 else None
    return (
        earlier is not None
        and earlier.role == "assistant"
        # Im Chat steht hinter Claudes Rückfrage noch die Fußzeile ("Antwort von Claude").
        and strip_footer(earlier.text).endswith("?")
        and len(text.split()) <= 5
        and parse_yes_no(text) is not False
        and not negated_or_reported(text)
    )


_PLACE = re.compile(r"\bauf\s+(?=(?:der|dem|den|die|das)\b)", re.IGNORECASE)


def instruction_conflict(user_text: str, instruction: str) -> str | None:
    """Verlangt Claudes Anweisung an das lokale Modell das Gegenteil dessen, was der Nutzer gesagt
    hat? Dann das Wort des Nutzers, sonst None. ("auf der Terrasse" heißt nicht "öffnen".)"""
    said, told = _PLACE.sub("", user_text), _PLACE.sub("", instruction)
    for command, opposite in (("on", "off"), ("off", "on")):
        # Die Anweisung widerspricht `opposite`: Sie verlangt also eindeutig `command`.
        if power_conflict(told, opposite) and (word := power_conflict(said, command)):
            return word
    wanted = shutter_intent(told)
    return shutter_conflict(said, wanted) if wanted else None


class Supervisor:
    def __init__(
        self,
        bridge: ClaudeBridge,
        registry: ToolRegistry,
        devices: DeviceService,
        lexicon: Lexicon | None,
        audit: AuditLog | None,
        run_local: LocalRunner,
        max_rounds: int = 4,
        emit_note: Callable[[str], Awaitable[None]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bridge = bridge
        self._registry = registry.only(SUPERVISOR_TOOLS)
        self._devices = devices
        self._lexicon = lexicon
        self._audit = audit
        self._run_local = run_local
        self._max_rounds = max(1, max_rounds)
        self._clock = clock

    # --- Prompt ---

    def system_prompt(self) -> str:
        return (
            CLAUDE_SYSTEM.replace(
                "- Du kannst nichts steuern oder verändern. Geräte schaltet Cat selbst; sag, wenn "
                "dafür etwas zu tun wäre.\n",
                "",
            )
            + SUPERVISOR_PROTOCOL
        )

    def context_text(self) -> str:
        rows = [(i.name, i.room, i.type, _state_text(i)) for i in self._devices.snapshot()]
        terms = [t["term"] for t in self._lexicon.listing()] if self._lexicon else []
        catalog = catalog_text(rows, self._devices.scenes.listing(), terms)
        return f"{catalog}\n\n{tools_text(self._registry.schemas())}"

    # --- Ablauf ---

    async def run(
        self,
        history: list[ChatMessage],
        note: str,
        memory: str,
        files: str,
        spoken: bool,
        ctx: ToolContext,
    ) -> Outcome:
        """Fragt Claude, führt aus, was es verlangt, und wiederholt das bis zur Antwort."""
        started = self._clock()
        base = build_prompt(history, note, memory, spoken, files) + "\n\n" + self.context_text()
        switch_ok = may_switch(history)
        user_text = next((m.text for m in reversed(history) if m.role == "user"), "")
        ctx.user_text = user_text
        rounds: list[str] = []
        outcome = Outcome(ok=True)
        last_replies: list[str] = []
        last_failure = ""
        for index in range(1, self._max_rounds + 1):
            hint = LAST_ROUND_HINT if index == self._max_rounds else ""
            prompt = "\n\n".join(p for p in (base, *rounds, hint) if p)
            if self._clock() - started > OVERALL_TIMEOUT_S:
                return self._failed(outcome, "timeout", "Claude hat zu lange gebraucht.", started)
            result = await self._bridge.ask(prompt, self.system_prompt())
            outcome.rounds = index
            await self._audit_round(index, result)
            if not result.ok:
                return self._failed(outcome, result.kind, result.message, started)
            step = parse_step(result.text)
            if step is None:
                outcome.text = result.text  # normaler Text: die Antwort an den Nutzer
                break
            mark = len(ctx.final_replies)
            executed = await self._execute(step, ctx, user_text, switch_ok, outcome)
            last_replies = ctx.final_replies[mark:]
            failures = [r.text for r in executed if not r.ok]
            problems = list(dict.fromkeys(r.problem for r in executed if r.problem))
            last_failure = " ".join(problems) or (failures[0] if failures else "")
            if index == self._max_rounds and problems:
                # Keine Runde mehr zum Prüfen: nie Claudes vorab geschriebene Erfolgsmeldung zeigen.
                trouble = f"Das hat leider nicht geklappt: {last_failure}"
                outcome.text = "\n".join(dict.fromkeys([*last_replies, trouble]))
                break
            # "say" hat Claude vor der Ausführung geschrieben: Ging etwas schief, stimmt es nicht
            # mehr, und Claude bekommt die Ergebnisse, bevor der Nutzer eine Antwort sieht.
            if (step.say and not problems) or not step.acts or index == self._max_rounds:
                outcome.text = step.say
                break
            reads = any(a.tool in _READ_TOOLS for a in step.actions)
            local_unanswered = bool(step.ask_local) and not last_replies
            only_taught = bool(step.teach) and not step.actions and not step.ask_local
            if (
                not failures
                and not reads
                and not local_unanswered
                and (last_replies or only_taught)
            ):
                break  # Schaltungen gelungen: Cat bestätigt selbst
            rounds.append(render_round(index, step, [r.text for r in executed]))
        outcome.acted = bool(outcome.trace or outcome.taught)
        if not outcome.text:
            outcome.text = "\n".join(dict.fromkeys(last_replies))
        if not outcome.text and outcome.taught:
            outcome.text = "Okay, das habe ich mir gemerkt."
        if not outcome.text and last_failure:
            outcome.text = f"Das hat leider nicht geklappt: {last_failure}"
        outcome.duration_s = self._clock() - started
        return outcome

    def _failed(
        self,
        outcome: Outcome,
        kind: str,
        message: str,
        started: float,
    ) -> Outcome:
        outcome.ok = False
        outcome.kind = kind
        outcome.message = message
        outcome.duration_s = self._clock() - started
        # Wurde schon etwas ausgeführt, geht die Antwort nicht verloren: Router meldet es ehrlich.
        outcome.acted = bool(outcome.trace or outcome.taught)
        return outcome

    # --- Ausführen ---

    async def _execute(
        self, step: Step, ctx: ToolContext, user_text: str, switch_ok: bool, outcome: Outcome
    ) -> list["_Result"]:
        results: list[_Result] = []
        for action in step.actions:
            text, ok = await self._act(action, ctx, user_text, switch_ok)
            problem = "" if ok else re.sub(r"^(?:Fehler|Abgelehnt): ", "", text)
            results.append(_Result(f"{action.tool}: {text}", ok, problem))
            outcome.trace.append(ToolTrace(action.tool, action.args, ok, text))
        if step.ask_local:
            local = await self._ask_local(step.ask_local, ctx, user_text, switch_ok)
            problem = local.text if local.stuck else ""
            results.append(_Result(f"ask_local: {local.text}", not local.stuck, problem))
            outcome.trace.extend(local.trace)
        for teach in step.teach:
            line = self._teach(teach)
            results.append(_Result(f"teach: {line[0]}", line[1]))
            if line[1]:
                outcome.taught.append(f"„{teach.phrase}“ = {', '.join(teach.devices)}")
        return results

    async def _act(
        self, action: Action, ctx: ToolContext, user_text: str, switch_ok: bool
    ) -> tuple[str, bool]:
        tool = self._registry.get(action.tool)
        if tool is None:
            return (
                f"Fehler: Das Werkzeug '{action.tool}' gibt es nicht oder ist nicht erlaubt.",
                False,
            )
        if action.tool == "set_state":
            if not switch_ok:
                return (
                    "Abgelehnt: Der Nutzer hat nichts verlangt, das ich schalten dürfte. "
                    "Antworte mit Text oder lies mit get_state nach.",
                    False,
                )
            word = power_conflict(user_text, str(action.args.get("command", "")).lower())
            if word:
                return (
                    f'Abgelehnt: Der Nutzer hat "{word}" gesagt, du hast das Gegenteil gesendet.',
                    False,
                )
        try:
            result, ok = await tool.handler(action.args, ctx), True
        except ToolError as exc:
            result, ok = f"Fehler: {exc}", False
        except Exception:
            log.exception("Werkzeug %s ist im Aufseher-Modus abgestürzt", action.tool)
            result, ok = "Fehler: Das Werkzeug ist intern fehlgeschlagen.", False
        finally:
            # Ein Namensvorschlag ("Meinst du ...?") gehört zur Rückfrage an den Nutzer, nicht zu
            # dieser Aktion: sonst würde ein späteres "ja" etwas Unbeabsichtigtes lernen.
            self._devices.suggestion = None
            ctx.clarify = ""
        if self._audit is not None:
            await self._audit.record(action.tool, action.args, result, ok=ok, source="claude")
        return result, ok

    async def _ask_local(
        self, instruction: str, ctx: ToolContext, user_text: str, switch_ok: bool
    ) -> LocalOutcome:
        if not switch_ok and intent_kind(instruction) == "act":
            return LocalOutcome(
                "Abgelehnt: Der Nutzer hat nichts verlangt, das geschaltet werden dürfte.",
                stuck=True,
            )
        if word := instruction_conflict(user_text, instruction):
            return LocalOutcome(
                f'Abgelehnt: Der Nutzer hat "{word}" gesagt, du verlangst das Gegenteil.',
                stuck=True,
            )
        local = await self._run_local(instruction)
        ctx.final_replies.extend(local.replies)
        if self._audit is not None:
            await self._audit.record(
                "claude_prompts_local",
                {"instruction": instruction},
                local.text[:300],
                ok=not local.stuck,
                source="claude",
            )
        self._devices.suggestion = None
        return local

    def _teach(self, teach: Teach) -> tuple[str, bool]:
        if self._lexicon is None:
            return "Cat kann sich gerade keine Begriffe merken.", False
        ids: list[str] = []
        for name in teach.devices:
            try:
                spec = self._devices.resolve(name)
            except DeviceError as exc:
                return f"Gerät „{name}“ nicht eindeutig gefunden: {exc}", False
            ids.append(spec.id)
        try:
            self._lexicon.add(teach.phrase, list(dict.fromkeys(ids)))
        except ValueError as exc:
            return str(exc), False
        return f"Gemerkt: „{teach.phrase}“ = {', '.join(teach.devices)}.", True

    async def _audit_round(self, index: int, result: ClaudeResult) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            "claude_supervisor_round",
            {"round": index, "model": self._bridge.model},
            f"{len(result.text)} Zeichen, {result.duration_s:.1f} s"
            if result.ok
            else f"{result.kind}: {result.message}",
            ok=result.ok,
            source="claude",
        )
