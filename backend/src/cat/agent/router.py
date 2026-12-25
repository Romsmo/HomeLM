"""Lokal zuerst, Claude nur für den Rest.

Das lokale Modell (Ollama) beantwortet alles selbst. Claude (über die Brücke und das Abo des
Nutzers) kommt nur ins Spiel, wenn

- das lokale Modell `ask_claude` aufruft ("das kann ich nicht sicher"),
- der Nutzer ausdrücklich Claude verlangt ("frag Claude ...") oder etwas will, das das lokale
  Modell sicher nicht kann (Animationen, HTML, Code schreiben),
- die ersten Worte der lokalen Antwort nach "kann ich nicht" / "weiß ich nicht" klingen,
- das lokale Modell ausfällt, zu viele Schritte braucht oder nichts antwortet.

Gelernte Kurzbefehle (intents/learned.py) laufen davor in `dialog.py` und fragen nie Claude.
Jede Frage an Claude steht im Audit-Log und zählt gegen das Tageslimit.
"""

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator

from cat.agent.context import (
    CONVERSATION_GAP_S,
    FOLLOW_UP_CHARS,
    current_conversation,
    is_follow_up,
    recent_exchanges,
    refers_back,
)
from cat.agent.loop import Agent, to_llm_messages
from cat.agent.prompt import build_context
from cat.agent.tools import Escalation, Tool, ToolContext, ToolError
from cat.assistant.words import flat
from cat.claude.bridge import ClaudeBridge, ClaudeResult
from cat.claude.budget import ClaudeBudget
from cat.claude.supervisor import LocalOutcome, Outcome, Supervisor
from cat.claude.text import (
    CLAUDE_SYSTEM,
    FOOTER_ASSIST,
    FOOTER_PREFIX,
    build_prompt,
    chunk,
    is_explicit_request,
    looks_like_refusal,
    needs_claude,
    split_html,
)
from cat.intents.text import tokenize
from cat.llm.base import LLMError, Message, ToolSchema
from cat.stage.tools import show_html
from cat.state import AppState
from cat.voice.sentences import opening
from cat.web.search import is_local
from cat.ws.protocol import ChatMessage

log = logging.getLogger("cat.agent")

ASK_CLAUDE = "ask_claude"
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
SPOKEN_HINT = (
    "Diese Antwort wird laut vorgelesen: höchstens 1 bis 2 kurze Sätze, kein Markdown, keine "
    "Aufzählungen, keine Sonderzeichen. Stelle bei Bedarf genau eine kurze Rückfrage."
)
# So viele Zeichen der lokalen Antwort werden zurückgehalten, um eine Absage zu erkennen.
HEAD_CHARS = 120
# Ein ganzer Satz genügt dafür: Früher kann Cat ohnehin nicht zu sprechen beginnen.
_FIRST_SENTENCE = re.compile(r"\s*\S.{18,}?[^\d\s][.!?](?:\s|$)", re.DOTALL)


# Das kleine Modell setzt selten ein sinnloses "agy:" vor die Antwort. Ein deutscher Satz
# beginnt nie mit einem kleingeschriebenen Wort und Doppelpunkt.
_LABEL = re.compile(r"^\s*(?:[a-z]{2,12}|Cat|Assistent|Antwort):\s+")
# Der Kalender läuft vor dem Modell, es selbst sieht ihn nicht. Behauptet es trotzdem, dort stehe
# etwas nicht, ist das geraten.
_GUESSED = re.compile(
    r"\b(?:nicht|nichts|kein\w*)\b[^.!?]*\b(?:im|in \w+) (?:familien)?kalender\b|"
    r"\b(?:im|in \w+) (?:familien)?kalender\b[^.!?]*\b(?:nicht|nichts|kein\w*)\b|"
    r"\b(?:hast|habt|stehen|gibt)\b[^.!?]*\bkeine\w* termine?\b",
    re.IGNORECASE,
)
NOT_LOOKED = (
    "Das habe ich nicht im Kalender nachgesehen, weil ich die Frage nicht verstanden habe. "
    "Frag zum Beispiel: Wann ist der Zahnarzt? Oder: Was steht noch an?"
)
_TIME_WORDS = frozenset(
    "uhr uhrzeit spaet zeit datum heute morgen gestern uebermorgen wochentag woche monat jahr "
    "wann tag tage stunde stunden minute minuten".split()
)


def asks_time(question: str) -> bool:
    """Braucht die Antwort Datum oder Uhrzeit? Nur dann geht sie in den Kontext."""
    return bool(set(tokenize(question)) & _TIME_WORDS)


# Wörter, die in einer reinen Uhrzeit- oder Datumsfrage sonst noch vorkommen.
_TIME_FILLERS = frozenset(
    "wie viel wieviel welche welcher welches welchen was ist es sind haben wir der die das den "
    "dem ein im in fuer jetzt gerade eigentlich denn bitte cat hey sag sage mir mal aktuell "
    "aktuelle genaue und".split()
)


def only_asks_time(question: str) -> bool:
    """Geht es um nichts als Uhrzeit oder Datum ("Wie spät ist es?")? Dann braucht das Modell
    weder Erinnerungen noch Verlauf: 600 Token davon kosteten am Echo Dot 29 s Wartezeit."""
    words = set(tokenize(question))
    return bool(words & _TIME_WORDS) and words <= _TIME_WORDS | _TIME_FILLERS


def room_hint(room: str) -> str:
    """Ein Satellit oder Raumgerät spricht: "das Licht" ohne Raumangabe meint diesen Raum."""
    return (
        f'Der Nutzer spricht gerade im Raum "{room}". Geräte ohne Raumangabe ("das Licht", '
        f'"der Rollladen") meinen diesen Raum.'
    )


def build_ask_claude_tool() -> Tool:
    """Schema für das lokale Modell. Der Agent fängt den Aufruf ab (`Agent(escalate_tool=...)`),
    der Handler läuft nie."""

    async def never(_: dict[str, object], __: ToolContext) -> str:
        raise ToolError("ask_claude wird vom Router behandelt.")

    return Tool(
        name=ASK_CLAUDE,
        description=(
            "Gibt die Frage an Claude weiter, ein viel stärkeres Modell. Nutze es, wenn du "
            "die Aufgabe nicht sicher lösen kannst. Claude antwortet dem Nutzer direkt."
        ),
        parameters={
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "Die Aufgabe oder Frage, vollständig und verständlich.",
                }
            },
            "required": ["question"],
        },
        handler=never,
    )


def ctx_device_related(state: AppState, question: str) -> bool:
    """Geht es um Geräte? Dann nie aus dem Wissens-Cache antworten."""
    return state.devices.mentions_device(question)


def _messages(history: list[ChatMessage]) -> list[Message]:
    """Ohne Geräte-Runden: Das Modell soll Werkzeuge nutzen, nicht frühere Antworten kopieren.
    Kurzer Verlauf: Lange frühere Antworten (z. B. von Claude) sind für das kleine Modell nur
    Prompt-Zeit."""
    return to_llm_messages(
        [(m.role, m.model_text or m.text) for m in history if not m.tooled],
        limit=8,
        max_chars=280,
    )


class RoutedResponder:
    """Responder für den Lokal-zuerst-Modus (Protokoll `state.Responder`)."""

    def __init__(
        self,
        state: AppState,
        agent: Agent,
        local_name: str,
        claude: ClaudeBridge | None = None,
        budget: ClaudeBudget | None = None,
    ) -> None:
        self._state = state
        self._agent = agent
        self._local_name = local_name
        self._claude = claude
        self._budget = budget
        self.budget = budget  # für die Verwaltung: Verbrauch und Tageslimit
        self._last_use = 0.0
        self._prepared: object = None  # der zuletzt vorgelesene Anfang, siehe prepare()
        # Aufseher-Modus (claude/supervisor.py): wird nach dem Bau gesetzt (er braucht den Router).
        self.supervisor: Supervisor | None = None

    async def warm(self, idle_s: float = 240.0) -> bool:
        """Modell vorladen, wenn es länger ruhte (z. B. beim Öffnen der Oberfläche)."""
        if time.monotonic() - self._last_use < idle_s and self._last_use:
            return True
        self._last_use = time.monotonic()
        return await self._agent.warm()

    async def warm_at_start(self, retry_s: float = 10.0) -> None:
        """Nach dem Hochfahren des Servers ist Ollama oft später da als Cat: weiter versuchen,
        längstens rund 10 Minuten."""
        for _ in range(60):
            if await self.warm(idle_s=0):
                return
            await asyncio.sleep(retry_s)
        log.warning("Das lokale Modell war beim Start nicht erreichbar")

    def prefix(self) -> tuple[str, list[ToolSchema]]:
        """Für Nebenaufgaben (llm/shared.py). Sie verdrängen das vorgelesene Gespräch."""
        self._prepared = None
        return self._agent.prefix()

    async def prepare(self, room: str | None, idle_s: float = 60.0) -> None:
        """Alles vorlesen, was vor der nächsten gesprochenen Frage schon feststeht: Anweisungen,
        Verlauf, Raum. Auf dem Server kostet jedes Token rund 25 ms, und so bleibt der Frage
        nur noch ihr eigener Text."""
        rows = self._state.chat
        fresh = bool(rows) and time.time() - rows[-1].ts <= CONVERSATION_GAP_S
        history = current_conversation(list(rows)) if fresh else []
        messages = _messages([*history, ChatMessage(id="", role="user", text="?", ts=time.time())])
        head = self._lead(history, True, room)
        messages[-1] = {"role": "user", "content": f"[{head}\n\n"}
        idle = time.monotonic() - self._last_use
        if messages == self._prepared and idle < idle_s:
            return
        self._prepared = messages
        self._last_use = time.monotonic()
        await self._agent.warm(messages)

    def _lead(
        self, before: list[ChatMessage], spoken: bool, room: str | None, follow_up: bool = False
    ) -> str:
        """Der Teil des Kontexts, der nicht von der Frage abhängt. Er steht immer vorn."""
        if follow_up:  # bei einer Rückfrage mehr Runden und ausführlicher
            just_now = recent_exchanges(before, 4, latest_chars=FOLLOW_UP_CHARS)
        else:
            just_now = recent_exchanges(before, 2)
        parts = (
            SPOKEN_HINT if spoken else "",
            room_hint(room) if room else "",
            self._state.devices.last_device_hint(),
            just_now,
        )
        return "\n\n".join(p for p in parts if p)

    def _place(self, question: str) -> str:
        """Der Wohnort, aber nur für Fragen, die davon abhängen."""
        name = self._state.web.home.name
        return f"Der Haushalt wohnt in {name}." if name and is_local(flat(question)) else ""

    def _available(self) -> bool:
        return self._claude is not None and self._budget is not None and not self._budget.blocked()

    async def reply(
        self, history: list[ChatMessage], spoken: bool = False, room: str | None = None
    ) -> AsyncIterator[str]:
        question = next((m.text for m in reversed(history) if m.role == "user"), "")
        self._last_use = time.monotonic()
        t0 = time.perf_counter()
        previous = self._state.devices.last_device
        context = [(m.role, m.text) for m in history[:-1]][-4:]
        if self._claude and is_explicit_request(question):
            async for part in self._escalate(history, Escalation("explicit"), spoken, room):
                yield part
            return
        if self._available() and needs_claude(question):
            async for part in self._escalate(history, Escalation("task"), spoken, room):
                yield part
            return

        if not ctx_device_related(self._state, question):
            parts = [p async for p in self._from_memory(question, spoken)]
            if parts:
                for part in parts:
                    yield part
                return

        ctx = ToolContext(emit=self._state.emit, stage=self._state.stage)
        ctx.device_related = self._state.devices.mentions_device(question)
        speaker = self._state.current_speaker
        ctx.speaker = speaker.name if speaker else ""
        ctx.room = room or ""
        # Ausdrücklich Früheres ("Was habe ich gestern gesagt?"): alles, sonst das laufende Gespräch
        back = refers_back(question)
        if not back:
            history = current_conversation(history)
        self._prepared = None
        lead = self._lead(history[:-1], spoken, room, is_follow_up(question))
        if ctx.device_related:
            # Geräteanfragen brauchen weder Uhrzeit noch Erinnerungen: Jedes Token davon kostet
            # auf der CPU Prompt-Zeit (ca. 130 bis 500 Token je Sekunde), und die Uhrzeit am
            # Anfang der Nutzernachricht verhindert, dass Ollama deren Anfang wiederverwendet.
            extra = lead
        elif only_asks_time(question):
            history = history[-1:]
            extra = "\n\n".join(p for p in (SPOKEN_HINT if spoken else "", build_context()) if p)
        else:
            memory = await asyncio.to_thread(
                self._state.memory.context_for,
                question,
                speaker.name if speaker else None,
                brief=spoken,
            )
            if back:
                past = await asyncio.to_thread(self._state.memory.sessions.recall, question)
                memory = "\n\n".join(p for p in (memory, past) if p)
            extra = "\n\n".join(
                p
                for p in (
                    lead,
                    build_context() if asks_time(question) else "",
                    self._place(question),
                    self._state.people.context_line(speaker),
                    memory,
                )
                if p
            )
        messages = _messages(history)
        shown = False
        head = ""  # Anfang der Antwort, solange noch nicht klar ist, ob es eine Absage ist
        deciding = self._available()
        t1 = time.perf_counter()
        stream = self._agent.run(messages, ctx, system_extra=extra)
        try:
            async for delta in stream:
                if not deciding:
                    shown = shown or bool(delta.strip())
                    yield delta
                    continue
                head += delta
                begun = _FIRST_SENTENCE.match(head) or (spoken and opening(head))
                if len(head) < HEAD_CHARS and not begun:
                    continue
                deciding = False
                head = _LABEL.sub("", head)
                if looks_like_refusal(head):
                    break  # Absage: Claude übernimmt, der Text wird nicht gezeigt
                if _GUESSED.search(head) and not ctx.trace:
                    yield NOT_LOOKED
                    return
                shown = True
                yield head
            else:
                if deciding and head.strip():
                    deciding = False
                    head = _LABEL.sub("", head)
                    if _GUESSED.search(head) and not ctx.trace:
                        yield NOT_LOOKED
                        return
                    if not looks_like_refusal(head):
                        shown = True
                        yield head
                    else:
                        ctx.escalation = ctx.escalation or Escalation("refused", head.strip())
                        head = ""  # Absage verworfen
        except LLMError as exc:
            if self._claude and not shown:
                log.warning("Lokales Modell ausgefallen, Claude übernimmt: %s", exc)
                async for part in self._escalate(
                    history, Escalation("failed", str(exc)), spoken, room
                ):
                    yield part
                return
            yield f"Das hat leider nicht geklappt: {exc}"
            return
        finally:
            await stream.aclose()

        t2 = time.perf_counter()
        if not deciding and not shown and head and looks_like_refusal(head):
            ctx.escalation = ctx.escalation or Escalation("refused", head.strip())
        escalation = ctx.escalation or (None if shown else Escalation("empty"))
        if escalation is None:
            await self._state.learn_from(question, ctx.trace, room, previous, context)
            log.info(
                "Router: vorbereiten %.2f s, Agent %.1f s, Lernen %.2f s",
                t1 - t0,
                t2 - t1,
                time.perf_counter() - t2,
            )
            return
        if shown:
            yield "\n\n"
        if self._claude is None:
            yield "Dazu fällt mir lokal keine verlässliche Antwort ein."
            return
        async for part in self._escalate(history, escalation, spoken, room):
            yield part

    async def _escalate(
        self,
        history: list[ChatMessage],
        escalation: Escalation,
        spoken: bool,
        room: str | None = None,
    ) -> AsyncIterator[str]:
        assert self._claude is not None and self._budget is not None
        if reason := self._budget.blocked():
            yield self._refusal(escalation, reason)
            return
        self._state.turn_stage = "claude"
        question = next((m.text for m in reversed(history) if m.role == "user"), "")
        if escalation.reason != "explicit" and (
            found := await self._from_web(question, escalation)
        ):
            for part in chunk(found):
                yield part
            return
        if not refers_back(question):
            history = current_conversation(history)
        settings = self._state.settings
        if escalation.reason != "explicit":
            parts = [p async for p in self._from_memory(question, spoken)]
            if parts:
                for part in parts:
                    yield part
                return
        who = self._state.current_speaker
        memory = await asyncio.to_thread(
            self._state.memory.context_for, question, who.name if who else None
        )
        if place := self._place(question):
            memory = f"{place}\n\n{memory}".strip()
        if who:
            memory = f"{self._state.people.context_line(who)}\n\n{memory}".strip()
        # Das lokale Modell darf die Frage präzisieren; bei Ausfall steht dort nur der Fehlertext.
        note = escalation.question if escalation.reason == "model" else ""
        if escalation.reason == "refused" and escalation.question:
            note = f"(Es kam nicht weiter, sein Anfang war: „{escalation.question[:300]}“)"
        files = await asyncio.to_thread(self._file_note)
        if self.supervisor is not None:
            async for part in self._supervise(
                history, escalation, question, note, memory, files, spoken, room
            ):
                yield part
            return
        prompt = build_prompt(history, note, memory, spoken, files)
        self._budget.record()
        await self._state.set_provider(f"claude/{self._claude.model}", False)
        try:
            result = await self._claude.ask(prompt, CLAUDE_SYSTEM)
        finally:
            await self._state.set_provider(self._local_name, False)
        await self._audit(escalation, question, prompt, result)

        if not result.ok:
            self._block_after(result)
            yield self._refusal(escalation, result.message)
            return
        text, pages = split_html(result.text)
        ctx = ToolContext(emit=self._state.emit, stage=self._state.stage)
        if settings.knowledge_cache:
            await asyncio.to_thread(self._state.memory.remember_answer, question, text, bool(pages))
        for title, html in pages:
            try:
                await show_html({"title": title, "html": html}, ctx)
            except ToolError as exc:
                text += f"\n\n(Die Grafik konnte nicht angezeigt werden: {exc})"
        for part in chunk(text or "Das habe ich auf der Stage angezeigt."):
            yield part
        if not spoken:
            yield FOOTER_PREFIX

    async def _from_web(self, question: str, escalation: Escalation) -> str | None:
        """Kennt das lokale Modell eine Tatsache nicht, sucht Cat im Internet, statt Claude aus dem
        Gedächtnis antworten zu lassen. None bei allem, was nicht ins Internet gehört."""
        if needs_claude(question) or refers_back(question) or escalation.reason == "stuck":
            return None
        if found := await self._state.web.find(question):
            return found
        # "Und wie alt ist sie?" hat das Modell vielleicht zu einer ganzen Frage ergänzt.
        if escalation.reason == "model" and escalation.question:
            return await self._state.web.find(escalation.question)
        return None

    async def _supervise(
        self,
        history: list[ChatMessage],
        escalation: Escalation,
        question: str,
        note: str,
        memory: str,
        files: str,
        spoken: bool,
        room: str | None,
    ) -> AsyncIterator[str]:
        """Claude als Aufseher: kann Werkzeuge ausführen lassen und das lokale Modell anweisen."""
        assert self._claude is not None and self._budget is not None and self.supervisor
        previous = self._state.devices.last_device
        context = [(m.role, m.text) for m in history[:-1]][-4:]
        ctx = ToolContext(emit=self._state.emit, stage=self._state.stage)
        ctx.device_related = self._state.devices.mentions_device(question)
        speaker = self._state.current_speaker
        ctx.speaker = speaker.name if speaker else ""
        ctx.room = room or ""
        self._budget.record()
        await self._state.set_provider(f"claude/{self._claude.model}", False)
        try:
            outcome = await self.supervisor.run(history, note, memory, files, spoken, ctx)
        finally:
            await self._state.set_provider(self._local_name, False)
        await self._audit_supervised(escalation, question, outcome)

        if not outcome.ok:
            self._block_after_kind(outcome.kind, outcome.message)
            done = "\n".join(dict.fromkeys(ctx.final_replies)) if outcome.acted else ""
            text = self._refusal(escalation, outcome.message)
            yield "\n\n".join(p for p in (done, text) if p)
            return
        text, pages = split_html(outcome.text)
        if not outcome.acted and self._state.settings.knowledge_cache and text:
            await asyncio.to_thread(self._state.memory.remember_answer, question, text, bool(pages))
        for title, html in pages:
            try:
                await show_html({"title": title, "html": html}, ctx)
            except ToolError as exc:
                text += f"\n\n(Die Grafik konnte nicht angezeigt werden: {exc})"
        if outcome.taught and not spoken:
            text += "\n\nGemerkt: " + "; ".join(outcome.taught) + "."
        if outcome.acted:
            await self._state.learn_from(question, outcome.trace, room, previous, context)
        for part in chunk(text or "Das habe ich auf der Stage angezeigt."):
            yield part
        if not spoken:
            yield FOOTER_ASSIST if outcome.acted else FOOTER_PREFIX

    async def run_local(self, instruction: str) -> LocalOutcome:
        """Claude weist das lokale Modell an (Aufseher-Modus): Szenarien, sonst der Agent."""
        scene = await self._state.scenes.intercept(instruction)
        if scene is not None:
            return LocalOutcome(f"Szenarien: {scene}", [], [scene])
        ctx = ToolContext(emit=self._state.emit, stage=self._state.stage)
        ctx.device_related = self._state.devices.mentions_device(instruction)
        speaker = self._state.current_speaker
        ctx.speaker = speaker.name if speaker else ""
        parts: list[str] = []
        try:
            async for delta in self._agent.run(to_llm_messages([("user", instruction)]), ctx):
                parts.append(delta)
        except LLMError as exc:
            return LocalOutcome(
                f"Das lokale Modell hat nicht geantwortet: {exc}", ctx.trace, [], True
            )
        text = "".join(parts).strip()
        stuck = ctx.escalation is not None
        if stuck:
            text = text or (ctx.escalation.question if ctx.escalation else "")
            text = text or "Das lokale Modell kam auch damit nicht weiter."
        used = ", ".join(f"{t.tool}{'' if t.ok else ' (fehlgeschlagen)'}" for t in ctx.trace)
        summary = f"Lokales Modell: {text or '(keine Antwort)'}"
        if used:
            summary += f" [Werkzeuge: {used}]"
        return LocalOutcome(summary, list(ctx.trace), list(ctx.final_replies), stuck)

    async def _audit_supervised(self, escalation: Escalation, question: str, out: Outcome) -> None:
        assert self._claude is not None
        await self._state.audit.record(
            "claude_escalation",
            {
                "reason": escalation.reason,
                "model": self._claude.model,
                "question": question,
                "supervised": True,
                "rounds": out.rounds,
                "actions": [t.tool for t in out.trace],
                "taught": out.taught,
            },
            f"{len(out.text)} Zeichen, {out.duration_s:.1f} s"
            if out.ok
            else f"{out.kind}: {out.message}",
            ok=out.ok,
            source="router",
        )

    async def _from_memory(self, question: str, spoken: bool) -> AsyncIterator[str]:
        """Hat Claude diese zeitlose Frage schon einmal beantwortet? Dann sofort daraus antworten
        (ohne Sprachmodell, ohne Claude, ohne Kontingent). Nichts, wenn es keinen Treffer gibt."""
        if not self._state.settings.knowledge_cache:
            return
        cached = await asyncio.to_thread(self._state.memory.cached_answer, question)
        if cached is None:
            return
        log.info("Wissens-Cache: Antwort vom %s", cached.date)
        answer = (
            " ".join(_SENTENCE_END.split(cached.answer.strip())[:2]) if spoken else cached.answer
        )
        for part in chunk(answer):
            yield part
        if not spoken:
            yield (
                f"\n\n*Aus dem Gedächtnis (Antwort von Claude vom {cached.date}). "
                "Sag „frag Claude nochmal“ für eine frische Antwort.*"
            )

    def _file_note(self) -> str:
        """Hinweis auf die zuletzt abgelegten Dateien (Pfad im Container der Brücke: /inbox)."""
        recent = self._state.inbox.list(5)
        if not recent:
            return ""
        lines = [f"- /inbox/{f.name} ({f.kind})" for f in recent]
        return "Zuletzt vom Nutzer abgelegte Dateien (neueste zuerst):\n" + "\n".join(lines)

    def _block_after(self, result: ClaudeResult) -> None:
        self._block_after_kind(result.kind, result.message)

    def _block_after_kind(self, kind: str, message: str) -> None:
        assert self._budget is not None
        self._budget.block_for(kind, message)

    async def _audit(
        self, escalation: Escalation, question: str, prompt: str, result: ClaudeResult
    ) -> None:
        assert self._claude is not None
        await self._state.audit.record(
            "claude_escalation",
            {
                "reason": escalation.reason,
                "model": self._claude.model,
                "question": question,
                "prompt_chars": len(prompt),
            },
            f"{len(result.text)} Zeichen, {result.duration_s:.1f} s"
            if result.ok
            else f"{result.kind}: {result.message}",
            ok=result.ok,
            source="router",
        )

    @staticmethod
    def _refusal(escalation: Escalation, reason: str) -> str:
        if escalation.reason == "stuck" and escalation.question:
            return (
                escalation.question
            )  # die ursprüngliche Rückfrage ("Das Gerät kenne ich nicht ...")
        if escalation.reason == "failed":
            return (
                f"Das lokale Modell hat nicht geantwortet, und Claude geht gerade nicht: {reason}"
            )
        return f"Dafür bräuchte ich Claude, aber das geht gerade nicht: {reason}"
