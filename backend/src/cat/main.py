import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from cat import (
    __version__,
    api_admin,
    api_assistant,
    api_doctor,
    api_esphome,
    api_files,
    api_fillers,
    api_learned,
    api_lexicon,
    api_memory,
    api_music,
    api_people,
    api_quick,
    api_scripts,
    api_skills,
    api_tls,
    auth,
)
from cat.agent.responder import build_local_provider, build_responder
from cat.config import Settings, get_settings
from cat.doctor.logfile import attach
from cat.esphome.hub import EsphomeHub
from cat.intents.fillers import FillerWorkshop
from cat.lan import LanOnlyMiddleware, LanPolicy, split_list
from cat.llm.base import LLMProvider, TextDelta
from cat.llm.litellm_provider import LiteLLMProvider
from cat.memory.sessions import summarize_old_sessions
from cat.plugins.manager import PluginManager
from cat.plugins.registry import PluginServices, build_plugins
from cat.quick.replies import Workshop
from cat.state import AppState
from cat.voice.setup import build_engine, load_engine
from cat.ws import endpoint
from cat.ws import voice as voice_ws
from cat.ws.protocol import WidgetUpdate

log = logging.getLogger("cat")


def _start_summaries(state: AppState) -> "asyncio.Task[int] | None":
    """Fasst alte Gespräche zusammen, wenn ein LLM konfiguriert ist (sonst nichts, nie Fehler)."""
    settings = state.settings
    if not (settings.summarize_sessions and settings.session_log and settings.responder == "agent"):
        return None
    provider: LLMProvider
    if settings.local_model:
        provider = build_local_provider(state)  # lokal, ohne Internet; Claude sieht das nie
    else:
        provider = LiteLLMProvider(
            settings.llm_model, settings.anthropic_api_key, settings.llm_max_tokens
        )
        if settings.anthropic_api_key is None and settings.llm_model.startswith(
            ("anthropic/", "claude")
        ):
            return None

    async def run() -> int:
        try:
            return await summarize_old_sessions(state.memory.sessions, state.memory.store, provider)
        except Exception:
            log.exception("Zusammenfassung alter Gespräche fehlgeschlagen")
            return 0

    return asyncio.create_task(run())


def _local_generate(state: AppState) -> "Callable[[str], Awaitable[str]]":
    """Kurze Texte vom lokalen Modell (für Hintergrundaufgaben, ohne Werkzeuge)."""
    provider = build_local_provider(state)

    async def generate(prompt: str) -> str:
        """Bricht ab, sobald der Nutzer etwas tut: Ollama beendet die Erzeugung, wenn die
        Verbindung schließt, und die CPU gehört wieder der Spracherkennung und der Antwort."""
        started = state.activity_gen
        parts = []
        stream = provider.stream(
            "Du schreibst kurze, genaue Texte auf Deutsch und hältst dich an das verlangte Format.",
            [{"role": "user", "content": prompt}],
            [],
        )
        try:
            async for event in stream:
                if state.activity_gen != started:
                    raise RuntimeError("unterbrochen: der Nutzer ist aktiv")
                if isinstance(event, TextDelta):
                    parts.append(event.text)
        finally:
            await stream.aclose()
            # Ollama hält nur EIN Gedächtnis des Prompt-Anfangs: Mein Text hat Cats Prompt
            # verdrängt. Im Leerlauf neu vorwärmen, damit die nächste Anfrage nicht 5 s
            # Prompt-Verarbeitung nachholen muss. Ist der Nutzer schon aktiv, entfällt das.
            warm = getattr(state.responder, "warm", None)
            if warm is not None and state.activity_gen == started:
                try:
                    await warm(idle_s=0)  # sofort: Cats Prompt ist gerade verdrängt worden
                except Exception:
                    log.info("Vorwärmen nach der Hintergrundaufgabe fehlgeschlagen")
        return "".join(parts)

    return generate


def _start_reflection(state: AppState) -> "asyncio.Task[None] | None":
    """Dauerhafte Fakten aus Gesprächen merken, wenn Cat untätig ist (nur mit lokalem Modell)."""
    settings = state.settings
    if not (settings.reflect and settings.local_model and settings.responder == "agent"):
        return None
    return asyncio.create_task(
        state.reflector.run(
            _local_generate(state),
            state.save_fact,
            lambda: state.last_activity,
            state.run_lock.locked,
        )
    )


def _start_fillers(state: AppState) -> "asyncio.Task[None] | None":
    """Füllsätze von selbst erweitern, wenn Cat untätig ist (nur mit lokalem Modell)."""
    settings = state.settings
    if not (settings.filler and settings.filler_generate and settings.local_model):
        return None
    if settings.responder != "agent":
        return None

    def idle() -> bool:
        return not state.run_lock.locked() and time.monotonic() - state.last_activity > 90

    return asyncio.create_task(FillerWorkshop(state.fillers, _local_generate(state), idle).run())


def _start_quick_variants(state: AppState) -> "asyncio.Task[None] | None":
    """Neue Formulierungen für Quick-Responses schreiben lassen, wenn Cat untätig ist."""
    settings = state.settings
    if not (settings.local_model and settings.responder == "agent"):
        return None

    def idle() -> bool:
        return not state.run_lock.locked() and time.monotonic() - state.last_activity > 90

    workshop = Workshop(state.quick.jobs, state.quick.store.save, _local_generate(state), idle)

    async def run() -> None:
        while True:
            await asyncio.sleep(840)
            try:
                await workshop.run_once()
            except Exception:
                log.exception("Neue Formulierungen für Quick-Responses fehlgeschlagen")

    return asyncio.create_task(run())


def _start_voice(state: AppState) -> "asyncio.Task[None] | None":
    """Lädt die Sprachmodelle im Hintergrund (Cat ist sofort erreichbar, Sprache folgt)."""
    if not state.settings.voice or state.voice is None:
        return None

    async def start() -> None:
        assert state.voice is not None
        await load_engine(state.voice, state.settings)
        if getattr(state.voice, "speaker", None) is not None:
            state.people.encoder = state.voice.speaker

    return asyncio.create_task(start())


def _room_speaker(state: AppState) -> Callable[[str, str | None], Awaitable[None]]:
    """Spricht auf allen Satelliten eines Raums, auch wenn gerade niemand mit Cat redet."""

    async def speak(text: str, room: str | None) -> None:
        if room is None or state.assistant.house.is_quiet(room):
            return  # im Browser beschrieben oder "Nicht stören": die Nachricht steht im Chat
        speakers = state.assistant.speakers
        await speakers.say(text, speakers.in_room(room))

    return speak


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    state = AppState(settings)
    settings = state.settings  # mit den Werten aus der Verwaltung
    if settings.voice:
        state.voice = build_engine(settings, state.devices)

    hub = state.esphome = EsphomeHub(state) if settings.esphome else None

    state.skills.speak = _room_speaker(state)

    async def publish(update: WidgetUpdate) -> None:
        state.widgets[update.id] = update
        await state.emit(update)

    plugins = PluginManager(
        build_plugins(settings, PluginServices(devices=state.devices)), settings, publish
    )
    state.widget_refresher = plugins.refresh
    state.plugins = plugins
    if settings.responder == "agent":
        extra = [*plugins.tools(), *(state.assistant.tools() if settings.assistant else [])]
        state.responder = build_responder(state, extra_tools=extra)

    lan_policy = (
        LanPolicy(split_list(settings.lan_trusted_hosts), split_list(settings.lan_trusted_ips))
        if settings.lan_only
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        detach_log = attach(settings.log_file)
        lan_task = (
            asyncio.create_task(lan_policy.run()) if lan_policy and lan_policy.hosts else None
        )
        await plugins.start()
        state.music.start()
        await state.assistant.start()  # vor den Satelliten: Sie bekommen beim Verbinden die Timer
        if hub:
            await hub.start()
        summary_task = _start_summaries(state)
        voice_task = _start_voice(state)
        filler_task = _start_fillers(state)
        variants_task = _start_quick_variants(state)
        await asyncio.to_thread(state.export_learned)
        reflect_task = _start_reflection(state)
        await state.skills.start()
        warm = getattr(state.responder, "warm", None)  # lokales Modell vorladen
        warm_task = asyncio.create_task(warm()) if warm else None
        try:
            yield
        finally:
            if lan_task:
                lan_task.cancel()
            if warm_task:
                warm_task.cancel()
            if summary_task:
                summary_task.cancel()
            if voice_task:
                voice_task.cancel()
            if filler_task:
                filler_task.cancel()
            if variants_task:
                variants_task.cancel()
            if reflect_task:
                reflect_task.cancel()
            await state.coach.stop()
            await state.doctor.stop()
            await state.skills.stop()
            if hub:
                await hub.stop()
            await state.music.stop()
            await state.assistant.stop()
            await plugins.stop()
            detach_log()

    app = FastAPI(title="Cat", version=__version__, lifespan=lifespan)
    app.state.cat = state
    app.state.auth = state.auth
    app.state.esphome = hub

    if lan_policy is not None:
        app.add_middleware(LanOnlyMiddleware, policy=lan_policy)
        app.state.lan_policy = lan_policy
        if not settings.trusted_proxies.strip():
            log.info("CAT_LAN_ONLY ohne CAT_TRUSTED_PROXIES: gilt für die direkte Verbindung")

    if not state.auth.configured:
        log.warning("CAT_PASSWORD ist nicht gesetzt: Login ist deaktiviert")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(auth.router)
    app.include_router(api_esphome.audio_router)
    app.include_router(api_esphome.router)
    app.include_router(api_files.router)
    app.include_router(api_assistant.router)
    app.include_router(api_doctor.router)
    app.include_router(api_learned.router)
    app.include_router(api_fillers.router)
    app.include_router(api_memory.router)
    app.include_router(api_music.device_router)
    app.include_router(api_music.router)
    app.include_router(api_people.router)
    app.include_router(api_quick.router)
    app.include_router(api_scripts.router)
    app.include_router(api_skills.router)
    app.include_router(api_tls.router)
    app.include_router(api_lexicon.router)
    app.include_router(api_admin.router)
    app.include_router(endpoint.router)
    app.include_router(voice_ws.router)

    # Muss zuletzt eingehängt werden, damit API-Routen Vorrang haben.
    static_dir = settings.static_dir
    if static_dir is not None and static_dir.is_dir():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="frontend")
    else:
        log.info("Kein Frontend unter %s, nur API aktiv", static_dir)

    return app


app = create_app()
