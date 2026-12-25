import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

from cat.claude.text import is_explicit_request, needs_claude
from cat.intents.fillers import category_for
from cat.intents.smalltalk import is_cancelled, self_repair
from cat.intents.text import awning_terms
from cat.people.echo import QuestionFilter
from cat.people.service import NONE, Identity
from cat.state import AppState
from cat.voice.pipeline import Reply
from cat.ws.protocol import (
    ChatDelta,
    ChatDone,
    ChatFiller,
    ChatMessage,
    ErrorEvent,
    VoiceState,
)

log = logging.getLogger("cat.dialog")

OnDelta = Callable[[str], Awaitable[None]]
LOCK_WAIT_S = 30.0
LOCK_GRACE_S = 0.5
PREPARE_AFTER_S = 4.0  # dann ist auch eine längere Antwort meist gesprochen


class EchoResponder:
    """Phase 1: gibt die Nutzernachricht wortweise zurück (kein LLM)."""

    async def reply(
        self, history: list[ChatMessage], spoken: bool = False, room: str | None = None
    ) -> AsyncIterator[str]:
        last = history[-1].text
        words = f"Echo: {last}".split(" ")
        for i, word in enumerate(words):
            await asyncio.sleep(0.02)
            yield word if i == 0 else f" {word}"


def _now() -> float:
    return time.time()


async def _fillers(
    state: AppState,
    text: str,
    assistant_id: str,
    answered: asyncio.Event,
    on_filler: OnDelta | None,
) -> None:
    """Sagt einen passenden Füllsatz, wenn die Antwort nach `filler_delay_s` noch fehlt, und bei
    langem Warten noch bis zu zweimal einen weiteren (andere Art, damit es nicht doppelt klingt)."""
    settings = state.settings
    try:
        await asyncio.wait_for(answered.wait(), settings.filler_delay_s)
        return
    except TimeoutError:
        pass
    claude = bool(settings.claude_url) and (is_explicit_request(text) or needs_claude(text))
    category = category_for(text, device_related=state.devices.mentions_device(text), claude=claude)
    # Laut nur, was fertig aufgenommen ist: Ein Gerätename müsste erst gesprochen werden, während
    # das Modell schon rechnet.
    topic = None if on_filler else state.devices.topic_words(text)
    for attempt in range(3):
        phrase = state.fillers.pick(category if attempt == 0 else "think", topic)
        if phrase:
            log.info("Füllsatz (%s, Versuch %d): %s", category, attempt + 1, phrase)
            await state.emit(ChatFiller(id=assistant_id, text=phrase))
            if on_filler:
                await on_filler(phrase)
        try:
            await asyncio.wait_for(answered.wait(), settings.filler_repeat_s)
            return
        except TimeoutError:
            continue


async def handle_user_text(
    state: AppState,
    text: str,
    room: str | None = None,
    *,
    spoken: bool = False,
    on_delta: OnDelta | None = None,
    on_filler: OnDelta | None = None,
    channel: str = "chat",
    voice_pcm: bytes | None = None,
    manage_voice_state: bool = True,
    wait: bool = False,
) -> Reply:
    """Nimmt eine Nutzernachricht an, streamt die Antwort und pflegt den Verlauf.

    Zuerst versucht es Stufe 1 ohne Sprachmodell (`reflex/service.py`). `room` ist der Raum des
    Satelliten (er gilt für alle Stufen).
    `spoken=True`: Die Antwort wird vorgelesen (kurz, ohne Markdown). `on_delta` bekommt die
    Textteile der Antwort (für die satzweise Sprachausgabe). Gibt den Antworttext zurück.
    """
    started = time.perf_counter()
    state.touch()
    heard, text = text, self_repair(text)  # "Licht an, äh nein, aus": das Letzte gilt
    if heard != text:
        log.info("Selbstkorrektur: %r -> %r", heard, text)
    text = awning_terms(text)
    try:
        # Sprache wartet, bis ein laufendes Gespräch (z. B. ein anderer Satellit) fertig ist.
        # Der Chat hat eine kurze Gnadenfrist: Ein gelernter Kurzbefehl meldet "fertig", bevor er
        # die Sperre löst, und die nächste Nachricht kommt oft sofort.
        await asyncio.wait_for(
            state.run_lock.acquire(), timeout=LOCK_WAIT_S if wait else LOCK_GRACE_S
        )
    except TimeoutError:
        if not wait:
            await state.emit(ErrorEvent(message="Cat antwortet noch, bitte kurz warten."))
            return Reply("")
        await state.emit(ErrorEvent(message="Cat ist gerade beschäftigt, bitte noch einmal."))
        return Reply("")
    try:
        user = ChatMessage(id=uuid.uuid4().hex, role="user", text=heard, ts=_now())
        state.chat.append(user)
        state.memory.sessions.append("user", heard)
        await state.emit(user)
        if manage_voice_state:
            await state.emit(VoiceState(state="thinking"))

        state.devices.turn += 1  # was dieser Satz schaltet, gehört beim Rückgängigmachen zusammen
        checked = time.perf_counter()
        hushed = await state.assistant.hush(text)
        if hushed is not None:  # Es klingelt gerade: "Stopp" oder "Schlummern"
            user.tooled = True
            return await _say_directly(state, hushed, on_delta, started, manage_voice_state)
        loudness = await state.assistant.volume(text, channel, room)
        if loudness is not None:  # "Lauter" ist auch mitten in einer Rückfrage eindeutig
            user.tooled = True
            return await _say_directly(state, loudness, on_delta, started, manage_voice_state)
        identity: Identity = NONE
        if voice_pcm:
            voice = state.people.identify_voice(channel, voice_pcm)
            if state.reflex.complete(text, channel, room):
                state.spawn(voice)  # Wer spricht, ändert an "Licht aus" nichts: nicht warten
            else:
                identity = await voice
        if state.people.enabled:
            reply = await state.people.intercept(channel, text)
            if reply is not None:  # Vorstellung, Ja/Nein auf eine Frage oder "vergiss meine Stimme"
                user.tooled = True
                return await _say_directly(state, reply, on_delta, started, manage_voice_state)
        state.current_speaker = state.people.speaker_for(channel)
        if is_cancelled(text):  # "Mach das Licht an, ach, doch nicht"
            user.tooled = True
            return await _say_directly(
                state, "Okay, dann nicht.", on_delta, started, manage_voice_state
            )
        # Stufe 1: alles, was ohne Modell geht (docs/reflex.md). Gibt sie None zurück, sind das
        # lokale Modell und danach Claude dran.
        fixed = await state.reflex.answer(
            text, channel, room, lambda note: _say_progress(state, note, on_filler)
        )
        if fixed is not None:
            user.tooled = True
            log.info("Stufe 1 (%s): %.0f ms", fixed.reader, (time.perf_counter() - checked) * 1000)
            return await _say_directly(state, fixed.text, on_delta, started, manage_voice_state)

        responding = time.perf_counter()
        state.turn_tooled = False
        state.turn_stage = "local"
        assistant_id = uuid.uuid4().hex
        assistant = ChatMessage(id=assistant_id, role="assistant", text="", ts=_now())
        # Leere Nachricht anlegen, damit das Frontend die Blase sofort zeigt.
        await state.emit(assistant)
        parts: list[str] = []
        first_output: float | None = None
        answered = asyncio.Event()
        greeting = state.people.greeting(channel, identity)
        core: list[str] = []  # nur, was das Modell gesagt hat
        if greeting:
            parts.append(greeting)
            await state.emit(ChatDelta(id=assistant_id, delta=greeting))
            if on_delta:
                await on_delta(greeting)
        filler_task = (
            asyncio.create_task(_fillers(state, text, assistant_id, answered, on_filler))
            if state.fillers.enabled
            else None
        )
        try:
            responder = state.responder or EchoResponder()
            questions = QuestionFilter(p.name for p in state.people.store.all())

            async def say(delta: str) -> None:
                if on_delta and not core:
                    delta = state.acknowledger.vary(delta)
                core.append(delta)
                parts.append(delta)
                await state.emit(ChatDelta(id=assistant_id, delta=delta))
                if on_delta:
                    await on_delta(delta)

            async for delta in responder.reply(_history(state, text), spoken=spoken, room=room):
                if first_output is None:
                    first_output = time.perf_counter() - started
                    answered.set()
                if delta := questions.feed(delta):
                    await say(delta)
            if rest := questions.flush():
                await say(rest)
            # Nicht mitten im Befehl nach dem Namen fragen: nur nach Antworten ohne Werkzeug.
            question = (
                state.people.follow_up(channel, identity)
                if parts and not state.turn_tooled
                else None
            )
            if question:
                extra = f"\n\n{question}" if not on_delta else f" {question}"
                parts.append(extra)
                await state.emit(ChatDelta(id=assistant_id, delta=extra))
                if on_delta:
                    await on_delta(extra)
        except Exception:
            log.exception("Antwort fehlgeschlagen")
            await state.emit(ErrorEvent(message="Die Antwort ist fehlgeschlagen. Details im Log."))
        finally:
            answered.set()
            if filler_task is not None:
                filler_task.cancel()
                await asyncio.gather(filler_task, return_exceptions=True)
            assistant.text = "".join(parts)
            if len(core) != len(parts):
                assistant.model_text = "".join(core)
            if state.settings.reflect and parts and not state.turn_tooled:
                who = state.current_speaker
                state.reflector.observe(
                    text, who.name if who else None, state.devices.mentions_device(text)
                )
            assistant.tooled = user.tooled = state.turn_tooled
            assistant.stage = state.turn_stage
            log.info(
                "Dialog: vorher %.2f s, Lernprüfung %.2f s, Antwort %.1f s (erste Ausgabe %s)",
                checked - started,
                responding - checked,
                time.perf_counter() - responding,
                f"{first_output:.1f} s" if first_output is not None else "-",
            )
            if assistant.text:
                state.chat.append(assistant)
                state.memory.sessions.append("assistant", assistant.text)
            await state.emit(ChatDone(id=assistant_id))
            if manage_voice_state:
                await state.emit(VoiceState(state="idle"))
        return Reply(assistant.text, first_output)
    finally:
        state.run_lock.release()
        if spoken:
            state.spawn(_prepare_next(state, room))


async def _prepare_next(state: AppState, room: str | None) -> None:
    """Das Gespräch nach der Antwort in Ruhe vorlesen, damit die nächste Frage schneller dran ist.
    Spricht inzwischen wieder jemand, gehört ihm die Rechenzeit."""
    prepare = getattr(state.responder, "prepare", None)
    if prepare is None:
        return
    now = state.activity_gen
    await asyncio.sleep(PREPARE_AFTER_S)
    if state.activity_gen == now and not state.run_lock.locked():
        await prepare(room)


def _history(state: AppState, text: str) -> list[ChatMessage]:
    """Der Verlauf für das Modell: ohne Cats eigene Fragen nach der Person, der letzte Satz so,
    wie er gemeint war (nach einer Selbstkorrektur)."""
    rows = [m.model_copy(update={"text": m.model_text}) if m.model_text else m for m in state.chat]
    if rows and rows[-1].role == "user" and rows[-1].text != text:
        rows[-1] = rows[-1].model_copy(update={"text": text})
    return rows


async def _say_progress(state: AppState, text: str, on_filler: OnDelta | None) -> None:
    """Zwischenmeldung, während etwas Längeres läuft: im Chat und gesprochen."""
    note = ChatMessage(id=uuid.uuid4().hex, role="assistant", text=text, ts=_now(), tooled=True)
    state.chat.append(note)
    await state.emit(note)
    if on_filler:
        await on_filler(text)


async def _say_directly(
    state: AppState,
    text: str,
    on_delta: OnDelta | None,
    started: float,
    manage_voice_state: bool,
) -> Reply:
    """Eine feste Antwort ohne Sprachmodell (Vorstellung, Rückfragen, Vergessen)."""
    if on_delta:
        text = state.acknowledger.vary(text)
    answer = ChatMessage(
        id=uuid.uuid4().hex,
        role="assistant",
        text=text,
        ts=_now(),
        tooled=True,
        stage="reflex",
    )
    state.chat.append(answer)
    state.memory.sessions.append("assistant", text)
    await state.emit(answer)
    await state.emit(ChatDone(id=answer.id))
    if on_delta:
        await on_delta(text)
    if manage_voice_state:
        await state.emit(VoiceState(state="idle"))
    return Reply(text, time.perf_counter() - started, fastpath=True)
