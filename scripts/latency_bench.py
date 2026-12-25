"""Misst die ganze Strecke in Echtzeit: vom letzten gesprochenen Wort bis zum ersten Ton.

Eigener Wegwerf-Container mit leerem Datenordner: keine Zugangsdaten, keine Geräte, kein Claude.
Läuft mit altem und neuem Stand, für den Vergleich nacheinander starten:

    docker run --rm --name cat-bench --cpus 3 --memory 1900m --user 1000:1000 \
        --network homelm_default -e CAT_LOCAL_MODEL=... \
        -v /srv/homelm/data/models:/models:ro -v /srv/homelm/bench:/bench \
        homelm-backend:latest python /bench/latency_bench.py
"""

import asyncio
import inspect
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

from cat.agent.responder import build_responder
from cat.config import Settings
from cat.dialog import handle_user_text
from cat.state import AppState
from cat.voice.audio import SAMPLE_RATE, resample
from cat.voice.pipeline import VoiceSession
from cat.voice.setup import build_engine, load_engine

SENTENCES = (
    "Wie spät ist es?",
    "Stell einen Timer auf zwölf Minuten.",
    "Wie viele Tage sind es noch bis Ostern?",
    "Lauter.",
    "Danke.",
    "Setz Milch und Eier auf die Einkaufsliste.",
    "Was steht auf der Einkaufsliste?",
    "Was ist die Hauptstadt von Australien?",
    "Warum ist der Himmel blau?",
    "Wer hat das Telefon erfunden?",
    "Was kann ich heute Abend kochen?",
)
FRAME_S = 0.032


async def one(state: AppState, pcm: bytes) -> None:
    first: list[float] = []
    heard: list[str] = []
    done = asyncio.Event()

    async def send_json(event: dict) -> None:
        if event["type"] in ("voice.transcript", "voice.reply"):
            heard.append(event["text"])
        if event["type"] == "voice.latency":
            done.set()

    async def send_audio(_: bytes) -> None:
        first.append(time.perf_counter())

    async def handle(text: str, room: str | None, on_delta):  # noqa: ANN001, ANN202
        return await handle_user_text(
            state, text, room, spoken=True, on_delta=on_delta, manage_voice_state=False
        )

    more = {
        "complete": lambda t: state.reflex.complete(t, "bench", None),
        "understands": lambda t: state.reflex.understands(t, "bench", None),
    }
    known = inspect.signature(VoiceSession).parameters
    session = VoiceSession(
        state.voice, handle, send_json, send_audio, **{k: v for k, v in more.items() if k in known}
    )
    size = int(FRAME_S * SAMPLE_RATE) * 2
    ended = 0.0
    start = time.perf_counter()
    for i in range(0, len(pcm) + 4 * SAMPLE_RATE * 2, size):
        if not ended and i >= len(pcm):
            ended = time.perf_counter()
        await session.feed(pcm[i : i + size].ljust(size, b"\0"))
        await asyncio.sleep(max(0, start + (i // size + 1) * FRAME_S - time.perf_counter()))
    if session.busy:
        await asyncio.wait_for(done.wait(), 90)
    wait = f"{first[0] - ended:5.2f} s" if first else "kein Ton"
    print(f"{wait}  {' => '.join(heard)[:150]}", flush=True)
    await session.close()


async def main() -> None:
    for name in ("cat.llm", "cat.voice"):
        logging.getLogger(name).setLevel(logging.INFO)
        logging.getLogger(name).addHandler(logging.StreamHandler(sys.stdout))
    data = Path(tempfile.mkdtemp())
    os.symlink("/models", data / "models")
    settings = Settings(data_dir=data, voice=True)  # type: ignore[call-arg]
    state = AppState(settings)
    state.responder = build_responder(state)
    state.voice = build_engine(settings, state.devices)
    await load_engine(state.voice, settings)
    if warm := getattr(state.responder, "warm", None):
        await warm()
    tts = state.voice.tts
    spoken = []
    for sentence in SENTENCES:
        raw = b"".join([part async for part in tts.synthesize(sentence)])
        spoken.append(resample(raw, tts.sample_rate, SAMPLE_RATE).rstrip(b"\0"))
    for phrase in ("Hey Cat, mach das Licht aus.", "Hallo Cat.", "Okay Cat, wie spät ist es?"):
        raw = b"".join([part async for part in tts.synthesize(phrase)])
        heard = await state.voice.stt.transcribe(resample(raw, tts.sample_rate, SAMPLE_RATE))
        print(f"Aktivierung: {phrase} => {heard}", flush=True)
    for pcm in spoken:
        await one(state, bytes(SAMPLE_RATE) + pcm)
        await asyncio.sleep(9)  # so lange dauert auch im Alltag mindestens die nächste Frage


if __name__ == "__main__":
    asyncio.run(main())
