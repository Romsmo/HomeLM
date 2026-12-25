"""Wie viele Rechenthreads sind für Stimme und Erkennung am schnellsten? (docs/voice.md)

Im Cat-Image starten, einmal mit --cpus 3 und einmal mit --cpus 5:
    python voice_threads_bench.py /data/models 3 4 5
"""

import asyncio
import statistics
import sys
import time
from pathlib import Path

from cat.voice.audio import resample
from cat.voice.fast_stt import ParakeetStt
from cat.voice.supertonic import RATE, SupertonicTts
from cat.voice.tts import PiperTts

SENTENCES = (
    "Bis Ostern sind es noch 93 Tage.",
    "Auf der Einkaufsliste stehen: Milch und Eier.",
    "Das Licht im Flur ist jetzt aus.",
)
ROUNDS = 4


async def main(folder: str, *threads: str) -> None:
    models = Path(folder)
    for count in map(int, threads):
        tts = SupertonicTts(models, PiperTts(models), lambda: "mann-2", count)
        stt = ParakeetStt(models, count)
        await tts.load()
        await asyncio.to_thread(stt._load)
        loop = asyncio.get_running_loop()
        spoken, heard = [], []
        for _ in range(ROUNDS):
            for text in SENTENCES:
                started = time.perf_counter()
                pcm = await loop.run_in_executor(tts._pool, tts._render, text, "mann-2")
                spoken.append(time.perf_counter() - started)
                sound = resample(pcm, RATE, 16000)
                started = time.perf_counter()
                await stt.transcribe(sound)
                heard.append(time.perf_counter() - started)
        print(
            f"{count} Threads: Stimme {statistics.median(spoken):.2f} s (max {max(spoken):.2f}), "
            f"Erkennung {statistics.median(heard):.2f} s (max {max(heard):.2f})",
            flush=True,
        )
        tts.close()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
