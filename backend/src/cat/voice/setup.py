"""Sprachmodule zusammenbauen und laden (Modelle liegen in data/models)."""

import asyncio
import logging
import time
from pathlib import Path

from cat.config import Settings
from cat.devices.service import DeviceService
from cat.voice.audio import SAMPLE_RATE, resample
from cat.voice.fast_stt import LEAD_TEXT, CheckedStt, ParakeetStt
from cat.voice.pipeline import VoiceEngine
from cat.voice.speaker import SpeakerEncoder, ensure_model
from cat.voice.stt import WhisperStt
from cat.voice.supertonic import SupertonicTts
from cat.voice.tts import PiperTts
from cat.voice.vad import EARLY_S, SileroVad, VadConfig

log = logging.getLogger("cat.voice")

PROMPT_LIMIT = 220


def recognition_prompt(devices: DeviceService) -> str:
    """Hinweistext für Whisper: Raum- und Gerätenamen verbessern die Erkennung ("Küche" statt
    "Kiche"). Whisper nutzt nur die letzten ~220 Zeichen, daher kurz halten."""
    rooms = sorted({s.room for s in devices.listed_specs})[:12]
    names = [s.name for s in devices.listed_specs][:12]
    wake = " Lauter. Leiser. Stopp. Pause. Hey Cat. Hallo Cat. Okay Cat."
    if not rooms:
        return wake.strip()
    text = "Smart Home: " + ", ".join([*rooms, *names, "Licht", "Rollladen", "Heizung"]) + "."
    return (text[-(PROMPT_LIMIT - len(wake)) :] + wake)[-PROMPT_LIMIT:]


def voice_file(settings: Settings) -> Path:
    return settings.models_dir / "piper" / f"{settings.tts_voice}.onnx"


def build_tts(settings: Settings) -> SupertonicTts | PiperTts:
    piper = PiperTts(voice_file(settings), nice=settings.voice_nice)
    if settings.tts_engine == "piper":
        return piper
    return SupertonicTts(
        settings.models_dir,
        piper,
        lambda: settings.supertonic_voice,
        settings.tts_threads,
        settings.voice_nice,
    )


def build_stt(settings: Settings) -> WhisperStt | CheckedStt:
    whisper = WhisperStt(
        settings.stt_model,
        settings.models_dir / "whisper",
        settings.stt_compute,
        settings.stt_threads,
        nice=settings.voice_nice,
    )
    if not settings.stt_fast:
        return whisper
    fast = ParakeetStt(settings.models_dir, settings.stt_threads, settings.voice_nice)
    return CheckedStt(fast, whisper)


def build_engine(settings: Settings, devices: DeviceService) -> VoiceEngine:
    return VoiceEngine(
        stt=build_stt(settings),
        tts=build_tts(settings),
        vad_factory=SileroVad,
        vad_config=VadConfig(
            silence_s=settings.vad_silence_s, early_s=EARLY_S if settings.voice_early else 0.0
        ),
        prompt=lambda: recognition_prompt(devices),
    )


def _download_voice(settings: Settings) -> None:
    from piper.download_voices import download_voice

    target = voice_file(settings).parent
    target.mkdir(parents=True, exist_ok=True)
    download_voice(settings.tts_voice, target)


async def load_engine(engine: VoiceEngine, settings: Settings) -> None:
    """Lädt STT und TTS (einmal beim Start, danach bleiben sie warm im Speicher)."""
    started = time.perf_counter()
    try:
        if not voice_file(settings).exists():
            log.info("Stimme %s fehlt, lade sie herunter", settings.tts_voice)
            await asyncio.to_thread(_download_voice, settings)
        await asyncio.gather(engine.stt.load(), engine.tts.load())  # type: ignore[attr-defined]
        if isinstance(engine.stt, CheckedStt):
            spoken = b"".join([part async for part in engine.tts.synthesize(LEAD_TEXT)])
            engine.stt.set_lead(resample(spoken, engine.tts.sample_rate, SAMPLE_RATE))
    except Exception as exc:
        engine.error = f"Sprachmodelle konnten nicht geladen werden: {type(exc).__name__}"
        log.exception("Sprachmodelle konnten nicht geladen werden")
        return
    engine.ready = True
    log.info(
        "Sprachmodelle bereit (STT %s, Stimme %s) in %.1f s",
        settings.stt_model,
        engine.tts.voice_name,  # type: ignore[attr-defined]
        time.perf_counter() - started,
    )
    if settings.speaker and settings.people:
        await _load_speaker(engine, settings)


async def _load_speaker(engine: VoiceEngine, settings: Settings) -> None:
    """Stimmerkennung nachladen (einmaliger Download). Fehler sind nicht schlimm."""
    try:
        path = await asyncio.to_thread(ensure_model, settings.models_dir)
        if path is not None:
            engine.speaker = await asyncio.to_thread(SpeakerEncoder, path)
            log.info("Sprechererkennung bereit")
    except Exception:
        log.warning("Sprechererkennung konnte nicht geladen werden", exc_info=True)
