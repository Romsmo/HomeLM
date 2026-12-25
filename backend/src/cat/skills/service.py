"""Skills im Gespräch: aufnehmen, vorlesen, speichern, starten, ändern, löschen (docs/skills.md).

Der Weg eines neuen Skills: Wunsch hören, bauen lassen (builder.py), vorlesen, was daraus wurde, und
erst nach einem Ja speichern. Die Spracherkennung kann sich verhören, und Cat schaltet echte Geräte:
Ohne dieses Ja läuft nie etwas Neues.
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal

from cat.audit import AuditLog
from cat.claude.bridge import ClaudeBridge
from cat.claude.budget import ClaudeBudget
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService, RawState
from cat.intents.replies import join_names
from cat.intents.scenes import SceneService
from cat.intents.text import fold
from cat.sandbox.client import SandboxClient
from cat.scripts.service import ScriptLibrary
from cat.skills.builder import Built, SkillBuilder
from cat.skills.check import SkillError, compile_plan, phrase_problem
from cat.skills.describe import Describer
from cat.skills.model import WEEKDAYS, DeviceTrigger, Plan, Skill, TimeTrigger, slots_of
from cat.skills.runner import Run, Runner
from cat.skills.speech import (
    Creation,
    change_text,
    match_start,
    named,
    parse_answer,
    parse_command,
    parse_creation,
    wants_list,
)
from cat.skills.store import SkillStore
from cat.skills.values import clock_vars, compare, fill, refs

log = logging.getLogger("cat.skills")

PENDING_TTL_S = 600.0
DETACH_AFTER_S = 5.0  # längere Pausen laufen im Hintergrund weiter
FOREGROUND_S = 60.0
TICK_S = 10.0
CATCH_UP = timedelta(minutes=5)
AUTO_GAP_S = 10.0
AUTO_PER_HOUR = 20

Progress = Callable[[str], Awaitable[None]]
Generate = Callable[[str, str], Awaitable[str]]


@dataclass
class Pending:
    """Worauf Cat in diesem Gespräch wartet."""

    kind: Literal["describe", "question", "confirm", "phrase", "delete"]
    creation: Creation
    skill: Skill | None = None
    previous: Skill | None = None
    at: float = field(default_factory=time.monotonic)


@dataclass
class QuickRun:
    """Zusatz für Quick-Responses: die Antwort nach dem letzten Schritt und Geräte im Satz."""

    closing: str = ""
    devices: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Handle:
    skill: Skill
    task: asyncio.Task[None]
    detached: asyncio.Event
    said: list[str]


class SkillService:
    def __init__(
        self,
        store: SkillStore,
        devices: DeviceService,
        scenes: SceneService,
        sandbox: SandboxClient | None,
        audit: AuditLog,
        weather: Callable[[], dict[str, object] | None],
        post: Callable[[str], Awaitable[None]],
        on_claude: Callable[[bool], Awaitable[None]],
        enabled: bool = True,
    ) -> None:
        self.store = store
        self.enabled = enabled
        self.describer = Describer(devices)
        self._devices = devices
        self._audit = audit
        self._post = post
        self._on_claude = on_claude
        self._generate: Generate | None = None
        self._runner = Runner(devices, scenes, sandbox, weather, self._write)
        self._builder = SkillBuilder(devices, self._runner, None, None, audit, on_claude)
        self._pending: dict[str, Pending] = {}
        self._running: dict[str, Handle] = {}
        self._truth: dict[tuple[str, int], bool] = {}
        self._auto: dict[str, deque[float]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._ticker: asyncio.Task[None] | None = None
        # Spricht im Raum, wenn gerade niemand mit Cat redet (Text, Raum). Ohne: nur im Chat.
        self.speak: Callable[[str, str | None], Awaitable[None]] | None = None
        # Ist ein Startsatz schon als Quick-Response vergeben? (quick/service.py)
        self.phrase_taken: Callable[[str], str | None] = lambda phrase: None
        devices.state_listeners.append(self._on_state)

    def use_assistant(
        self,
        command: Callable[[str, str | None], Awaitable[str | None]],
        check: Callable[[str], Awaitable[str | None]],
    ) -> None:
        self._runner.assistant, self._runner.check_assistant = command, check

    def use_scripts(self, scripts: ScriptLibrary) -> None:
        self._runner.scripts = self.describer.scripts = scripts

    def catalog_text(self) -> str:
        """Geräte, Szenarien und Begriffe für Claude."""
        return self._builder.catalog()

    @property
    def runner(self) -> Runner:
        return self._runner

    def attach(
        self, generate: Generate | None, claude: tuple[ClaudeBridge, ClaudeBudget] | None
    ) -> None:
        """Modelle zum Bauen (agent/responder.py). Ohne sie laufen gespeicherte Skills trotzdem."""
        self._generate = generate
        self._builder = SkillBuilder(
            self._devices, self._runner, generate, claude, self._audit, self._on_claude
        )

    async def _write(self, prompt: str) -> str:
        if self._generate is None:
            raise SkillError("Das Sprachmodell ist nicht verfügbar.")
        system = (
            "Du bist Cat, ein Heimassistent. Schreibe den verlangten Text auf Deutsch, höchstens "
            "fünf kurze Sätze, zum Vorlesen, ohne Markdown und Emojis."
        )
        try:
            return (await self._generate(system, prompt)).strip()
        except Exception as exc:
            raise SkillError("Das Sprachmodell antwortet gerade nicht.") from exc

    # --- Gespräch ---------------------------------------------------------------------------------

    async def intercept(
        self,
        text: str,
        channel: str = "chat",
        room: str | None = None,
        progress: Progress | None = None,
    ) -> str | None:
        """Antwort, wenn es um Skills geht, sonst None (dann läuft alles wie gewohnt)."""
        if not self.enabled:
            return None
        clean = " ".join(text.split()).strip()
        if not clean:
            return None
        pending = self._pending.get(channel)
        if pending and time.monotonic() - pending.at > PENDING_TTL_S:
            del self._pending[channel]
            pending = None
        if pending:
            reply = await self._answer(pending, clean, channel, room, progress)
            if reply is not None:
                return reply
        creation = parse_creation(clean)
        if creation is not None:
            if self.store.full():
                return (
                    "Ich habe schon sehr viele Skills. Lösche zuerst einen, den du nicht brauchst."
                )
            if creation.empty:
                self._pending[channel] = Pending("describe", creation)
                return "Gern. Was soll der Skill tun, und mit welchem Satz willst du ihn starten?"
            return await self._build(creation, None, channel, room, progress)
        if wants_list(clean):
            return self._listing()
        verb = parse_command(clean)
        if verb is not None:
            reply = await self._command(verb, clean, channel, room, progress)
            if reply is not None:
                return reply
        found = match_start(clean, [s for s in self.store.all() if s.status == "active"])
        if found is not None:
            return await self.run_now(found[0], found[1], room)
        return None

    def _listing(self) -> str:
        skills = self.store.all()
        if not skills:
            return "Noch keine. Sag zum Beispiel: „Wenn ich Filmabend sage, mach das Licht aus.“"
        active = [s.name for s in skills if s.status == "active"]
        parts = [f"Ich habe {join_names(active)}."] if active else []
        if paused := [s.name for s in skills if s.status == "paused"]:
            parts.append(f"Pausiert: {join_names(paused)}.")
        if wishes := [s.name for s in skills if s.status == "wish"]:
            parts.append(f"Noch nicht gebaut: {join_names(wishes)}.")
        return " ".join(parts)

    async def _command(
        self, verb: str, text: str, channel: str, room: str | None, progress: Progress | None
    ) -> str | None:
        found = named(text, self.store.all())
        if not found and verb == "stop" and len(self._running) == 1:
            found = [next(iter(self._running.values())).skill]
        if not found and verb == "retry":
            wishes = [s for s in self.store.all() if s.status == "wish"]
            found = wishes if len(wishes) == 1 else []
        if not found and verb == "retry" and any(s.status == "wish" for s in self.store.all()):
            return f"Welchen Skill soll ich fertig bauen? {self._listing()}"
        if not found:
            if verb in ("explain", "retry") or not self.store.all():
                return None  # vielleicht eine allgemeine Frage: normal beantworten
            return f"Diesen Skill kenne ich nicht. {self._listing()}"
        if len(found) > 1:
            names = " oder ".join(f"„{s.name}“" for s in found)
            return f"Welchen meinst du: {names}?"
        skill = found[0]
        if skill.status == "wish" and verb in ("run", "retry", "resume"):
            verb = "retry"
        elif skill.status != "wish" and verb == "retry":
            verb = "run"
        match verb:
            case "run":
                if skill.status == "paused":
                    return f"„{skill.name}“ ist pausiert. Sag „Aktiviere den Skill {skill.name}“."
                if slots_of(skill.phrases):
                    return f"Dafür brauche ich eine Angabe. Sag {self._said(skill)}."
                return await self.run_now(skill, {}, room)
            case "stop":
                stopped = await self.stop_run(skill.id)
                return (
                    f"„{skill.name}“ ist gestoppt." if stopped else f"„{skill.name}“ läuft nicht."
                )
            case "delete":
                self._pending[channel] = Pending("delete", Creation(text), skill)
                return f"Soll ich den Skill „{skill.name}“ wirklich löschen?"
            case "pause" | "resume":
                await self.set_enabled(skill, verb == "resume", source="skill")
                word = "wieder aktiv" if verb == "resume" else "pausiert"
                return f"„{skill.name}“ ist {word}."
            case "change":
                change = change_text(text)
                if not change:
                    creation = Creation(skill.wish)
                    self._pending[channel] = Pending("question", creation, None, skill)
                    return f"Was soll ich an „{skill.name}“ ändern?"
                return await self._revise(skill, skill, change, channel, room, progress)
            case "retry":
                creation = parse_creation(skill.wish) or Creation(skill.wish)
                return await self._build(creation, skill, channel, room, progress)
        if skill.status == "wish":
            return f"„{skill.name}“ habe ich mir gemerkt, aber noch nicht gebaut: {skill.wish}"
        return self.describer.skill(skill)

    async def _answer(
        self,
        pending: Pending,
        text: str,
        channel: str,
        room: str | None,
        progress: Progress | None,
    ) -> str | None:
        answer = parse_answer(text)
        skill, creation = pending.skill, pending.creation
        if pending.kind == "delete":
            del self._pending[channel]
            if answer == "yes" and skill is not None:
                await self.delete(skill, source="skill")
                return f"„{skill.name}“ ist gelöscht."
            return "Okay, ich behalte ihn." if answer == "no" else None
        if answer == "no":
            del self._pending[channel]
            if pending.previous and pending.previous.status != "wish":
                return "Okay, ich lasse ihn, wie er ist."
            return "Okay, ich verwerfe ihn."
        if pending.kind == "confirm":
            assert skill is not None
            if answer == "yes":
                del self._pending[channel]
                return await self._save(skill, pending.previous, room)
            if answer == "change":
                return await self._revise(skill, pending.previous, text, channel, room, progress)
            return None  # etwas anderes: normal beantworten, die Frage bleibt offen
        if self._is_command(text) or text.endswith("?"):
            return None
        if pending.kind == "phrase":
            assert skill is not None
            phrase = text.strip(" .!?„“\"'")
            if problem := self._phrase_problem(phrase, pending.previous):
                return f"{problem} Mit welchem anderen Satz soll ich ihn starten?"
            skill = skill.model_copy(update={"phrases": [phrase]})
            return self._confirm(skill, creation, pending.previous, [], channel)
        # Beschreibung oder Antwort auf eine Rückfrage beim Bauen
        del self._pending[channel]
        if pending.kind == "question" and pending.previous and pending.previous.status != "wish":
            if creation.wish == pending.previous.wish:  # "Was soll ich ändern?"
                previous = pending.previous
                return await self._revise(previous, previous, text, channel, room, progress)
        fresh = parse_creation(text)
        joined = replace(
            creation,
            wish=f"{creation.wish}\n{text}",
            phrase=creation.phrase or (fresh.phrase if fresh else ""),
            name=creation.name or (fresh.name if fresh else ""),
            empty=False,
        )
        return await self._build(joined, pending.previous, channel, room, progress)

    def _is_command(self, text: str) -> bool:
        """Mitten in der Aufnahme eine Frage zu Skills oder ein Startsatz: das geht vor."""
        active = [s for s in self.store.all() if s.status == "active"]
        return wants_list(text) or match_start(text, active) is not None

    # --- Bauen und Speichern ----------------------------------------------------------------------

    async def _build(
        self,
        creation: Creation,
        previous: Skill | None,
        channel: str,
        room: str | None,
        progress: Progress | None,
        draft: Skill | None = None,
    ) -> str:
        """`previous`: gespeicherter Skill, der ersetzt wird. `draft`: Stand, von dem Claude oder
        das lokale Modell ausgehen soll."""
        self._pending.pop(channel, None)
        if creation.phrase and (problem := self._phrase_problem(creation.phrase, previous)):
            creation = replace(creation, phrase="", name=creation.name)
            note = problem
        else:
            note = ""
        if progress is not None:
            await progress("Okay, ich baue den Skill. Das dauert einen Moment.")
        built: Built = await self._builder.build(creation, draft)
        if built.question:
            self._pending[channel] = Pending("question", creation, None, previous)
            return built.question
        if built.skill is None:
            return await self._park(creation, built, previous)
        skill = built.skill
        skill.phrases = [p for p in skill.phrases if not self._phrase_problem(p, previous)]
        if note or not (skill.phrases or skill.triggers):
            skill.phrases = []
            self._pending[channel] = Pending("phrase", creation, skill, previous)
            return f"{note} Mit welchem Satz soll ich „{skill.name}“ starten?".strip()
        return self._confirm(skill, creation, previous, built.preview, channel)

    def _confirm(
        self,
        skill: Skill,
        creation: Creation,
        previous: Skill | None,
        preview: list[str],
        channel: str,
    ) -> str:
        self._pending[channel] = Pending("confirm", creation, skill, previous)
        text = f"„{skill.name}“. {self.describer.skill(skill)}"
        # Nur wenn der Skill etwas ausrechnet oder nachsieht, sagt ein Beispiel mehr als der Ablauf.
        if preview and refs(str(skill.model_dump(include={"steps"}))):
            text += f" Im Probelauf sage ich: „{' '.join(preview)[:200]}“"
        return f"{text} Soll ich das so speichern?"

    async def _revise(
        self,
        draft: Skill,
        previous: Skill | None,
        change: str,
        channel: str,
        room: str | None,
        progress: Progress | None,
    ) -> str:
        wish = f"{draft.wish}\nÄnderung: {change}"
        return await self._build(
            Creation(wish, change=change), previous, channel, room, progress, draft
        )

    async def _park(self, creation: Creation, built: Built, previous: Skill | None) -> str:
        """Der Wunsch geht nicht verloren, wenn nur gerade kein Modell da ist."""
        if not built.later:
            return built.problem
        if previous is None:
            name = self._unique(creation.name or creation.phrase or "Neuer Wunsch", None)
            wish = Skill(name=name, wish=creation.wish, status="wish")
            self.store.put(wish)
            previous = wish
        if previous.status != "wish":
            return f"{built.problem} „{previous.name}“ bleibt, wie er war."
        return (
            f"{built.problem} Deinen Wunsch habe ich mir gemerkt. Sag später „Bau den Skill "
            f"{previous.name} fertig“."
        )

    async def _save(self, skill: Skill, previous: Skill | None, room: str | None) -> str:
        skill.name = self._unique(skill.name, previous)
        skill.room = room
        if previous is not None:
            await self.stop_run(previous.id)
            skill.id, skill.created = previous.id, previous.created
            skill.runs, skill.last_run = previous.runs, previous.last_run
            skill.room = room or previous.room
        self.store.put(skill)
        self._reset_truth(skill.id)
        await self._audit.record(
            "skill_save",
            {"id": skill.id, "name": skill.name, "wish": skill.wish},
            self.describer.skill(skill),
            source="skill",
        )
        if self._devices.control == "readonly" and '"set"' in skill.model_dump_json():
            return (
                f"„{skill.name}“ ist gespeichert. Schalten kann er erst, wenn die Gerätesteuerung "
                "freigegeben ist."
            )
        if skill.phrases:
            return f"„{skill.name}“ ist gespeichert. Sag {self._said(skill)}, dann lege ich los."
        return f"„{skill.name}“ ist gespeichert und läuft {self.describer.starts(skill)}."

    @staticmethod
    def _said(skill: Skill) -> str:
        phrase = skill.phrases[0].replace("{zahl}", "zehn").replace("{text}", "etwas")
        return f"„{phrase}“" + (" zum Beispiel" if phrase != skill.phrases[0] else "")

    def _unique(self, name: str, previous: Skill | None) -> str:
        taken = {
            s.name.lower() for s in self.store.all() if previous is None or s.id != previous.id
        }
        candidate, number = name, 2
        while candidate.lower() in taken:
            candidate, number = f"{name} {number}", number + 1
        return candidate

    def _phrase_problem(self, phrase: str, previous: Skill | None) -> str | None:
        if problem := phrase_problem(phrase, self._devices):
            return problem
        others = [s for s in self.store.all() if previous is None or s.id != previous.id]
        found = match_start(phrase, others)
        if found:
            return f"„{phrase}“ startet schon den Skill „{found[0].name}“."
        return self.phrase_taken(phrase)

    async def save_plan(self, plan: Plan, previous: Skill | None) -> Skill:
        """In der Verwaltung angelegt oder bearbeitet. Wirft SkillError, wenn etwas nicht stimmt."""
        if previous is None and self.store.full():
            raise SkillError("Es gibt schon sehr viele Skills. Lösche zuerst einen.")
        skill = compile_plan(plan, self._devices, self._runner.scripts)
        for phrase in skill.phrases:
            if problem := self._phrase_problem(phrase, previous):
                raise SkillError(problem)
        skill.name = self._unique(skill.name, previous)
        skill.wish = skill.name
        if previous is not None:
            await self.stop_run(previous.id)
            kept = "id created runs last_run wish room origin status".split()
            skill = skill.model_copy(update={k: getattr(previous, k) for k in kept})
            if skill.status == "wish":
                skill.status = "active"
        self.store.put(skill)
        self._reset_truth(skill.id)
        await self._audit.record(
            "skill_save",
            {"id": skill.id, "name": skill.name},
            self.describer.skill(skill),
            source="ui",
        )
        return skill

    # --- Verwalten --------------------------------------------------------------------------------

    async def set_enabled(self, skill: Skill, enabled: bool, source: str) -> None:
        if skill.status == "wish":
            raise SkillError("Dieser Skill ist noch nicht gebaut.")
        skill.status = "active" if enabled else "paused"
        self.store.put(skill)
        self._reset_truth(skill.id)
        if not enabled:
            await self.stop_run(skill.id)
        await self._audit.record("skill_pause", {"name": skill.name}, skill.status, source=source)

    def rename_room(self, old: str, new: str) -> None:
        """Ansagen automatischer Skills ziehen beim Umbenennen eines Raums mit."""
        for skill in self.store.all():
            if skill.room and fold(skill.room) == fold(old):
                skill.room = new
                self.store.put(skill)

    async def delete(self, skill: Skill, source: str) -> None:
        await self.stop_run(skill.id)
        self.store.delete(skill.id)
        self._reset_truth(skill.id)
        await self._audit.record("skill_delete", {"name": skill.name}, "gelöscht", source=source)

    # --- Ausführen --------------------------------------------------------------------------------

    def is_running(self, skill_id: str) -> bool:
        return skill_id in self._running

    async def run_now(
        self,
        skill: Skill,
        values: dict[str, str],
        room: str | None,
        quick: QuickRun | None = None,
    ) -> str:
        """Startet und wartet auf das Ergebnis. Nach einer längeren Pause im Ablauf kommt die
        Antwort sofort, und der Rest läuft im Hintergrund weiter. `quick`: Es ist kein Skill,
        sondern eine Quick-Response mit fester Antwort am Ende."""
        if skill.status != "active":
            return f"„{skill.name}“ ist nicht aktiv."
        if self.is_running(skill.id):
            return f"„{skill.name}“ läuft schon."
        handle = self._start(skill, values, room, auto=False, quick=quick)
        detached = asyncio.create_task(handle.detached.wait())
        try:
            await asyncio.wait(
                {handle.task, detached}, timeout=FOREGROUND_S, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            detached.cancel()
        texts = list(handle.said)
        if not handle.task.done():
            self._detach(handle)
            return " ".join([*texts, f"„{skill.name}“ läuft im Hintergrund weiter."])
        if handle.task.cancelled():
            return f"„{skill.name}“ wurde gestoppt."
        done = "Okay." if quick else f"Okay, „{skill.name}“ ist erledigt."
        return " ".join(texts) or done

    def _detach(self, handle: Handle) -> None:
        handle.detached.set()
        if not handle.skill.waiting:
            handle.skill.waiting = True
            self._persist(handle.skill)

    def _persist(self, skill: Skill) -> None:
        """Nur, wenn es ihn noch gibt: Ein gelöschter Skill darf nicht wieder auftauchen."""
        if self.store.get(skill.id) is skill:
            self.store.put(skill)

    def _start(
        self,
        skill: Skill,
        values: dict[str, str],
        room: str | None,
        auto: bool,
        quick: QuickRun | None = None,
    ) -> Handle:
        said: list[str] = []
        detached = asyncio.Event()

        async def say(text: str) -> None:
            if not text.strip():
                return
            if detached.is_set():
                await self._announce(text, room or skill.room)
            else:
                said.append(text)

        async def pause(seconds: float) -> None:
            if seconds > DETACH_AFTER_S and not detached.is_set():
                self._detach(handle)
            await asyncio.sleep(seconds)

        run = Run(say, pause, dict(values), room=room or skill.room)
        if quick:
            run.devices = quick.devices
        task = asyncio.create_task(self._execute(skill, run, auto, quick))
        handle = Handle(skill, task, detached, said)
        if auto:
            detached.set()  # niemand wartet auf eine Antwort
        self._running[skill.id] = handle
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return handle

    async def _execute(
        self, skill: Skill, run: Run, auto: bool, quick: QuickRun | None = None
    ) -> None:
        error = ""
        stopped = False
        try:
            try:
                await self._runner.run(skill.steps, run)
                if quick and not run.problems:  # "Licht ist an" nur, wenn es stimmt
                    run.values.update(clock_vars(self._runner.now()))
                    await run.say(fill(quick.closing, run.values, spoken=True))
            except SkillError as exc:
                run.problems.append(str(exc))
            except asyncio.CancelledError:
                stopped = True
                raise
            except Exception:
                log.exception("Skill %s ist abgestürzt", skill.name)
                run.problems.append("Dabei ist intern etwas schiefgegangen.")
            error = " ".join(dict.fromkeys(run.problems))
            if error and quick:
                await run.say(f"Das hat nicht geklappt: {error}")
            elif error:
                await run.say(f"Bei „{skill.name}“ hat etwas nicht geklappt: {error}")
        finally:
            self._running.pop(skill.id, None)
            skill.waiting = False
            skill.runs += 1
            skill.last_run = time.time()
            skill.last_error = error
            self._persist(skill)
            if not stopped:
                await self._audit.record(
                    "quick_run" if quick else "skill_run",
                    {"name": skill.name, "auto": auto},
                    error or "erledigt",
                    ok=not error,
                    source="quick" if quick else "skill",
                )

    async def stop_run(self, skill_id: str) -> bool:
        handle = self._running.get(skill_id)
        if handle is None:
            return False
        handle.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await handle.task
        self._running.pop(skill_id, None)
        await self._audit.record(
            "skill_run", {"name": handle.skill.name}, "gestoppt", source="skill"
        )
        return True

    async def _announce(self, text: str, room: str | None) -> None:
        await self._post(text)
        if self.speak is not None:
            try:
                await self.speak(text, room)
            except Exception:
                log.exception("Die Ansage eines Skills ist fehlgeschlagen")

    # --- Auslöser ---------------------------------------------------------------------------------

    async def start(self) -> None:
        if not self.enabled:
            return
        for skill in self.store.all():
            if skill.waiting:  # Cat wurde neu gestartet, während der Skill lief
                skill.waiting = False
                skill.last_error = "Durch einen Neustart unterbrochen."
                self.store.put(skill)
                await self._post(f"„{skill.name}“ wurde durch einen Neustart unterbrochen.")
        self._ticker = asyncio.create_task(self._tick_loop())

    async def stop(self) -> None:
        tasks = [t for t in (self._ticker, *self._tasks) if t is not None]
        for handle in list(self._running.values()):
            # Der Vermerk muss den Neustart überleben, das Abbrechen löscht ihn sonst.
            handle.skill = handle.skill.model_copy()
        waiting = [h.skill for h in self._running.values() if h.skill.waiting]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for skill in waiting:
            if self.store.get(skill.id) is not None:
                self.store.put(skill)

    async def _tick_loop(self) -> None:
        last = datetime.now().astimezone()
        while True:
            await asyncio.sleep(TICK_S)
            now = datetime.now().astimezone()
            try:
                self.tick(last, now)
            except Exception:
                log.exception("Zeitauslöser fehlgeschlagen")
            last = now

    def tick(self, last: datetime, now: datetime) -> None:
        """Startet, was zwischen `last` und `now` fällig war (höchstens fünf Minuten nachgeholt)."""
        last = max(last, now - CATCH_UP)
        for skill in self.store.all():
            if skill.status != "active":
                continue
            for index, trigger in enumerate(skill.triggers):
                if isinstance(trigger, DeviceTrigger):
                    self._prime(skill, index, trigger)
                elif self._due(trigger, last, now):
                    self._auto_start(skill)

    @staticmethod
    def _due(trigger: TimeTrigger, last: datetime, now: datetime) -> bool:
        hour, minute = map(int, trigger.at.split(":"))
        for day in {last.date(), now.date()}:
            at = now.replace(
                year=day.year, month=day.month, day=day.day,
                hour=hour, minute=minute, second=0, microsecond=0,
            )  # fmt: skip
            if last < at <= now and (not trigger.days or WEEKDAYS[at.weekday()] in trigger.days):
                return True
        return False

    def _prime(self, skill: Skill, index: int, trigger: DeviceTrigger) -> None:
        """Ausgangszustand merken, ohne etwas zu starten: Gestartet wird nur beim Wechsel."""
        if (skill.id, index) in self._truth:
            return
        spec = next((s for s in self._devices.specs if s.id == trigger.device), None)
        state = self._devices.info(spec).state if spec else None
        if state is not None:
            self._truth[skill.id, index] = compare(state, trigger.op, trigger.value)

    def _reset_truth(self, skill_id: str) -> None:
        for key in [k for k in self._truth if k[0] == skill_id]:
            del self._truth[key]
        skill = self.store.get(skill_id)
        for index, trigger in enumerate(skill.triggers if skill else []):
            if isinstance(trigger, DeviceTrigger):
                assert skill is not None
                self._prime(skill, index, trigger)

    def _on_state(self, spec: DeviceSpec, before: RawState | None, after: RawState) -> None:
        if not self.enabled or after.state is None:
            return
        for skill in self.store.all():
            if skill.status != "active":
                continue
            for index, trigger in enumerate(skill.triggers):
                if not isinstance(trigger, DeviceTrigger) or trigger.device != spec.id:
                    continue
                was = self._truth.get((skill.id, index))
                if was is None and before is not None and before.state is not None:
                    was = compare(before.state, trigger.op, trigger.value)
                now = compare(after.state, trigger.op, trigger.value)
                self._truth[skill.id, index] = now
                if now and was is False:
                    self._auto_start(skill)

    def _auto_start(self, skill: Skill) -> None:
        if self.is_running(skill.id):
            return
        now = time.monotonic()
        recent = self._auto.setdefault(skill.id, deque(maxlen=AUTO_PER_HOUR))
        if recent and now - recent[-1] < AUTO_GAP_S:
            return
        if len(recent) == AUTO_PER_HOUR and now - recent[0] < 3600:
            # Schaltet ein Skill sein eigenes Auslösegerät, liefe er sonst endlos im Kreis.
            skill.status = "paused"
            skill.last_error = "Zu oft von selbst gestartet, deshalb pausiert."
            self._persist(skill)
            task = asyncio.create_task(
                self._announce(
                    f"„{skill.name}“ ist zu oft von selbst gestartet, ich habe ihn pausiert.",
                    skill.room,
                )
            )
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            recent.clear()
            return
        recent.append(now)
        self._start(skill, {}, None, auto=True)
