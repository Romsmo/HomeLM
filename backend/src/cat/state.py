import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from typing import TYPE_CHECKING, Any, Literal, Protocol

from cat.agent.tools import ToolTrace
from cat.assistant.service import AssistantService
from cat.audit import AuditLog
from cat.auth import Auth
from cat.config import Settings
from cat.devices.allowlist import load_allowlist
from cat.devices.confirm import ConfirmManager
from cat.devices.overrides import DeviceOverrides
from cat.devices.service import DeviceService
from cat.doctor.service import Doctor
from cat.files import Inbox
from cat.intents.fillers import FillerBank
from cat.intents.learned import Learner
from cat.intents.lexicon import Lexicon
from cat.intents.scenes import SceneService
from cat.intents.smalltalk import Acknowledger
from cat.intents.teach import TeachService
from cat.intents.text import has_control_cue, is_question
from cat.memory.actions import ActionLog
from cat.memory.reflect import Fact, Reflector
from cat.memory.service import MemoryService
from cat.music.service import MusicService
from cat.people.service import PeopleService
from cat.people.store import PeopleStore, Person
from cat.plugins.manager import PluginManager
from cat.plugins.pending import PendingPlugins
from cat.quick.coach import Coach
from cat.quick.service import QuickService
from cat.quick.store import QuickStore
from cat.reflex.service import Reflex
from cat.sandbox.client import SandboxClient
from cat.satellites import SatelliteRegistry
from cat.scripts.service import ScriptLibrary
from cat.settings_store import SettingsStore
from cat.skills.service import SkillService
from cat.skills.store import SkillStore
from cat.stage.store import StageStore
from cat.voice.pipeline import VoiceEngine
from cat.web.service import WebService
from cat.ws.hub import Hub
from cat.ws.protocol import ChatMessage, ProviderState, ServerEvent, WidgetUpdate

if TYPE_CHECKING:
    from cat.esphome.hub import EsphomeHub

log = logging.getLogger("cat")


class Responder(Protocol):
    """Erzeugt die Assistentenantwort als Strom von Textteilen."""

    def reply(
        self, history: list[ChatMessage], spoken: bool = False, room: str | None = None
    ) -> AsyncIterator[str]: ...


class AppState:
    """Prozessweiter Zustand (ein Nutzer, ein Haushalt)."""

    def __init__(self, settings: Settings) -> None:
        # Werte aus der Verwaltung gelten vor der .env (settings_store.py).
        self.settings_store = SettingsStore(settings)
        settings = self.settings_store.running
        self.settings = settings
        self.started_at = time.time()
        self.plugins: PluginManager | None = None  # von main.create_app gesetzt
        # Wer sich Räume merkt, zieht beim Umbenennen in der Verwaltung mit: (alt, neu)
        self.auth = Auth(settings)
        self.hub = Hub()
        self.chat: list[ChatMessage] = []
        self.turn_stage: Literal["local", "claude"] = "local"  # wer die laufende Runde beantwortet
        self.turn_tooled = False  # hat die laufende Runde Werkzeuge benutzt?
        self.stage = StageStore()
        self.widgets: dict[str, WidgetUpdate] = {}
        self.run_lock = asyncio.Lock()
        self.tasks: set[asyncio.Task[None]] = set()
        self.responder: Responder | None = None
        self.audit = AuditLog(settings.audit_file)
        self.confirm = ConfirmManager(self.emit, lambda: bool(self.hub.connections))
        self.devices = DeviceService(
            load_allowlist(settings.devices_file),
            settings.device_control,
            self.emit,
            self.audit,
            self.confirm,
            DeviceOverrides(settings.overrides_file),
        )
        self.provider_state = ProviderState(
            name=settings.local_model or settings.llm_model, offline=False
        )
        self.memory = MemoryService(
            settings.memory_dir, settings.sessions_dir, settings.session_log
        )
        self.voice: VoiceEngine | None = None
        self.satellites = SatelliteRegistry.load(settings.satellites_file)
        self.sandbox = SandboxClient(settings.sandbox_dir)
        self.inbox = Inbox(settings.inbox_dir)
        self.pending_plugins = PendingPlugins(settings.plugins_dir)
        self.fillers = FillerBank(settings.fillers_file, settings.filler)
        self.reflector = Reflector(settings.reflect_idle_s)
        self.reflector.known = self.memory.fact_titles
        self.lexicon = Lexicon(settings.lexicon_file)
        self.devices.lexicon = self.lexicon
        self.devices.context_ttl_s = settings.context_ttl_s
        self.current_speaker: Person | None = None  # wer in der laufenden Runde spricht
        self.actions = ActionLog()  # Kurzzeitgedächtnis: Timer, Listen, Notizen (Rückgängig)
        self.acknowledger = Acknowledger()
        self.teach = TeachService(
            self.devices,
            self.lexicon,
            self.fillers,
            self.memory,
            self.audit,
            lambda: self.current_speaker.name if self.current_speaker else None,
            settings.teach,
            self.actions,
        )
        self.scenes = SceneService(self.devices, self.audit)
        self.skills = SkillService(
            SkillStore(settings.skills_file),
            self.devices,
            self.scenes,
            self.sandbox if settings.sandbox else None,
            self.audit,
            self._weather,
            self._post,
            self._claude_working,
            enabled=settings.skills,
        )
        self.scripts = ScriptLibrary(
            settings.scripts_file, self.sandbox if settings.sandbox else None
        )
        self.skills.use_scripts(self.scripts)
        self.quick = QuickService(
            QuickStore(settings.quick_file),
            self.devices,
            self.skills,
            self.scripts,
            self.audit,
            lambda: settings.quick,
        )
        self.coach = Coach(self.quick, self.skills.catalog_text, self.audit, self._claude_working)
        self.esphome: EsphomeHub | None = None  # von main.create_app gesetzt
        self.music = MusicService(self)
        self.assistant = AssistantService(self)
        self.web = WebService(self)  # Auskünfte aus dem Internet (docs/web.md)
        self.skills.use_assistant(self.assistant.command, self.assistant.check)
        self.people = PeopleService(
            PeopleStore(settings.people_file),
            enabled=settings.people,
            accept=settings.speaker_threshold,
            uncertain=settings.speaker_uncertain,
            margin=settings.speaker_margin,
            ttl_s=settings.people_ttl_h * 3600,
            ask_voice=settings.people_voice_ask,
            ask_chat=settings.people_chat_ask,
            # Ein Name kann auch ein Gerätewort sein ("Roman"): Als Anfrage zählen nur Fragen,
            # Schaltwörter und längere Sätze über Geräte.
            is_request=lambda text: (
                is_question(text)
                or has_control_cue(text)
                or (len(text.split()) > 3 and self.devices.mentions_device(text))
            ),
            on_new=self._person_created,
            on_forget=self._person_forgotten,
        )
        self.doctor = Doctor(self, self._claude_working)  # Fehlerhilfe in der Verwaltung
        self.last_activity = 0.0  # time.monotonic() der letzten Nutzeraktivität
        self.activity_gen = 0  # zählt Aktivität: Hintergrundaufgaben brechen dann ab
        self.learner = Learner(
            settings.learned_file, self.devices, settings.learn_after, settings.learn
        )
        # Wird vom Plugin-Manager gesetzt (Phase 3): Widget neu laden, True bei Erfolg.
        self.reflex = Reflex(self)  # Stufe 1 (docs/reflex.md)
        self.widget_refresher: Callable[[str], Awaitable[bool]] | None = None

    async def set_provider(self, name: str, offline: bool) -> None:
        """Vom Fallback-Anbieter aufgerufen, wenn das antwortende Modell wechselt."""
        self.provider_state = ProviderState(name=name, offline=offline)
        await self.emit(self.provider_state)

    def _weather(self) -> dict[str, object] | None:
        """Letzter guter Stand des Wetter-Widgets, sonst None."""
        widget = self.widgets.get("weather")
        return widget.data if widget is not None and widget.data else None

    async def _post(self, text: str) -> None:
        """Eine Nachricht von Cat, ohne dass gerade jemand gefragt hat."""
        note = ChatMessage(
            id=uuid.uuid4().hex, role="assistant", text=text, ts=time.time(), tooled=True
        )
        self.chat.append(note)
        await self.emit(note)

    async def _claude_working(self, active: bool) -> None:
        settings = self.settings
        local = settings.local_model or settings.llm_model
        await self.set_provider(f"claude/{settings.claude_model}" if active else local, False)

    async def _person_created(self, person: Person) -> None:
        """Profil-Notiz für eine neue Person (Fakten über sie bekommen ihren Namen als Tag)."""
        day = time.strftime("%Y-%m-%d")
        text = f"{person.name} gehört zum Haushalt (von Cat am {day} kennengelernt)."
        await asyncio.to_thread(
            self.memory.remember, person.name, text, "personen", ["person", person.name]
        )

    async def _person_forgotten(self, person: Person) -> None:
        """Notizen über die Person löschen (Profil und mit ihrem Namen markierte Fakten)."""

        def purge() -> None:
            for note in self.memory.store.all():
                if (
                    note.topic == "personen"
                    and note.title == person.name
                    or person.name in note.tags
                ):
                    self.memory.store.delete(note.path)
            self.memory.index.sync()

        await asyncio.to_thread(purge)

    def export_learned(self) -> None:
        """Gelernte Kurzbefehle als Notiz ins Gedächtnis (für Obsidian und Claude lesbar)."""
        rows = [r for r in self.learner.listing() if r["active"]]
        if not rows:
            return
        body = "\n".join(f"- „{r['phrase']}“: {r['does']}" for r in rows)
        try:
            self.memory.store.delete("gelerntes/kurzbefehle.md")
            self.memory.store.write(
                "Kurzbefehle",
                "Diese Formulierungen führt Cat sofort ohne Sprachmodell aus:\n" + body,
                "gelerntes",
                ["auto", "kurzbefehle"],
            )
            self.memory.index.sync()
        except Exception:
            log.warning("Kurzbefehle konnten nicht ins Gedächtnis geschrieben werden")

    def touch(self) -> None:
        """Der Nutzer tut etwas: Hintergrundaufgaben des Modells machen Platz."""
        self.last_activity = time.monotonic()
        self.activity_gen += 1

    async def save_fact(self, fact: Fact, speaker: str | None = None) -> bool:
        """Einen selbst erkannten Fakt als Notiz ablegen und dem Nutzer sagen, was gemerkt wurde."""
        tags = ["auto", *([speaker] if speaker else [])]
        if not await asyncio.to_thread(
            self.memory.learn_fact, fact.title, fact.text, fact.topic, tags
        ):
            return False  # wusste Cat schon
        note = ChatMessage(
            id=uuid.uuid4().hex,
            role="system",
            text=f'Gemerkt: {fact.text} Sag "vergiss {fact.title}", wenn das nicht stimmt.',
            ts=time.time(),
        )
        self.chat.append(note)
        await self.emit(note)
        return True

    async def learn_from(
        self,
        question: str,
        trace: list[ToolTrace],
        room: str | None = None,
        previous_device: str | None = None,
        context: list[tuple[str, str]] | None = None,
    ) -> None:
        """Nach einer vom Modell gelösten Anfrage: daraus lernen und es dem Nutzer sagen."""
        self.turn_tooled = bool(trace)
        try:
            learned = self.learner.observe(question, trace, room, previous_device, context)
        except Exception:
            log.exception("Lernen fehlgeschlagen")
            return
        if learned is None:
            return
        note = ChatMessage(
            id=uuid.uuid4().hex,
            role="system",
            text=f'Gemerkt: Auf "{learned.key}" antworte ich künftig sofort, ohne Sprachmodell. '
            'Im Widget "Gelernt" lässt sich das wieder löschen.',
            ts=time.time(),
        )
        self.chat.append(note)
        await self.emit(note)
        await asyncio.to_thread(self.export_learned)

    async def announce(self, text: str, room: str | None = None) -> None:
        """Sagt etwas von sich aus: im Raum oder auf allen Lautsprechern, dazu ein Hinweis im Chat.
        Kehrt sofort zurück, gesprochen wird im Hintergrund. Beachtet "Nicht stören"."""
        await self.assistant.house.announce(text, room)

    async def emit(self, event: ServerEvent) -> None:
        await self.hub.broadcast(event)

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.ensure_future(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
