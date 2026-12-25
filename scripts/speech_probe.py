"""Spricht Sätze mit Cats Stimme und lässt sie von Cats Spracherkennung zurücklesen.

    cd /srv/homelm
    docker compose exec -T backend nice -n 19 python - < scripts/speech_probe.py

Es klingt nichts, die Aufnahmen bleiben im Speicher. Stimme und Erkennung werden nacheinander geladen.
Die längste Pause mitten im Satz soll unter etwa einer halben Sekunde liegen.
"""

import asyncio

import numpy as np

from cat.config import Settings
from cat.voice.audio import SAMPLE_RATE, resample
from cat.voice.fast_stt import ParakeetStt
from cat.voice.sentences import SentenceChunker
from cat.voice.setup import build_tts
from cat.voice.tts import speakable

TEXTS = (
    "Der Termin ist am 2. Oktober 1989 um 14:30 Uhr.",
    "Heute ist Freitag, der 25. Dezember 2026.",
    "Das nächste Spiel ist am 9. Januar zwischen HSV und BVB.",
    "Morgen werden es -3 bis 5 °C.",
    "Der DAX steht bei 26.305,62 Punkten.",
    "Dortmund steht mit 33 Punkten auf dem 2. Platz.",
)


def longest_pause(pcm: bytes, rate: int) -> float:
    """Sekunden Stille am Stück zwischen erstem und letztem Ton."""
    step = rate // 50
    samples = np.abs(np.frombuffer(pcm, "<i2").astype(np.float32))
    loud = samples[: len(samples) // step * step].reshape(-1, step).max(axis=1) > 500
    at = np.flatnonzero(loud)
    return float(np.diff(at).max() - 1) / 50 if len(at) > 1 else 0.0


async def main() -> None:
    settings = Settings()
    tts = build_tts(settings)
    await tts.load()
    recorded: list[tuple[str, str, bytes, list[float]]] = []
    for text in TEXTS:
        chunker = SentenceChunker()
        pieces = [*chunker.feed(text), *([rest] if (rest := chunker.flush()) else [])]
        pcm, pauses = b"", []
        for piece in pieces:
            part = b"".join([chunk async for chunk in tts.synthesize(piece)])
            pauses.append(longest_pause(part, tts.sample_rate))
            pcm += part
        spoken = " | ".join(speakable(p) for p in pieces)
        recorded.append((text, spoken, resample(pcm, tts.sample_rate, SAMPLE_RATE), pauses))
    tts.close()
    del tts
    stt = ParakeetStt(settings.models_dir, settings.stt_threads, settings.voice_nice)
    await stt.load()
    for text, spoken, pcm, pauses in recorded:
        print(f"{text}\n  gesprochen: {spoken}\n  gehört:     {await stt.transcribe(pcm)}")
        print(f"  längste Pause: {max(pauses):.2f} s", flush=True)
    stt.close()


asyncio.run(main())
