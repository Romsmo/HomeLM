"""Schnelle Spracherkennung mit Gegenprobe (docs/voice.md).

Parakeet TDT 0.6B v3 schreibt einen Satz auf dem Server rund neunmal so schnell mit wie Whisper
small. Kurze Wörter hört es manchmal englisch. Deshalb gilt sein Text nur, wenn die erste Stufe
darin einen fertigen deutschen Befehl erkennt. Alles andere hört sich Whisper noch einmal an.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from cat.voice.audio import SAMPLE_RATE, pcm16_to_float32
from cat.voice.models import fetch_model
from cat.voice.stt import lower_priority

log = logging.getLogger("cat.voice")

MODEL_NAME = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8"
MODEL_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL_NAME}.tar.bz2"
)
MODEL_SHA256 = "daf34ca320386195087cf4a8fe1080b50cc3da2a5648a6a06291f69be5ca18e8"
MODEL_FILES = {
    "encoder": "encoder.int8.onnx",
    "decoder": "decoder.int8.onnx",
    "joiner": "joiner.int8.onnx",
    "tokens": "tokens.txt",
}

# Versteht Cat diesen Text sicher? Dann braucht es keine Gegenprobe.
Accept = Callable[[str], Awaitable[bool]]


class Recognizer(Protocol):
    async def load(self) -> None: ...

    async def transcribe(self, pcm: bytes, prompt: str = "") -> str: ...

    def close(self) -> None: ...


class ParakeetStt:
    """Erkennt die Sprache selbst und nimmt keinen Hinweistext an (`prompt` bleibt ungenutzt)."""

    def __init__(self, models_dir: Path, threads: int = 3, nice: int = 10) -> None:
        self._folder = models_dir / "parakeet" / MODEL_NAME
        self._threads = threads
        self._model: Any = None
        self._pool = ThreadPoolExecutor(1, "stt-fast", lower_priority, (nice,))

    def _load(self) -> None:
        import sherpa_onnx as so

        folder = fetch_model(self._folder, MODEL_URL, MODEL_SHA256)
        files = {key: str(folder / name) for key, name in MODEL_FILES.items()}
        if missing := [f for f in files.values() if not Path(f).is_file()]:
            raise FileNotFoundError(missing[0])  # sonst beendet sherpa-onnx den ganzen Prozess
        self._model = so.OfflineRecognizer.from_transducer(
            **files, num_threads=self._threads, model_type="nemo_transducer"
        )
        self._transcribe(bytes(SAMPLE_RATE * 2))  # Warmlauf

    async def load(self) -> None:
        await asyncio.get_running_loop().run_in_executor(self._pool, self._load)

    def _transcribe(self, pcm: bytes) -> str:
        stream = self._model.create_stream()
        stream.accept_waveform(SAMPLE_RATE, np.asarray(pcm16_to_float32(pcm), dtype=np.float32))
        self._model.decode_stream(stream)
        return str(stream.result.text).strip()

    async def transcribe(self, pcm: bytes, prompt: str = "") -> str:
        if self._model is None:
            raise RuntimeError("Das schnelle Erkennungsmodell ist noch nicht geladen")
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._transcribe, pcm)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


class CheckedStt:
    """Erst schnell, dann bei Bedarf gründlich."""

    def __init__(self, fast: Recognizer, careful: Recognizer) -> None:
        self._fast = fast
        self._careful = careful
        self._ready = False

    async def load(self) -> None:
        await self._careful.load()
        try:
            await self._fast.load()
            self._ready = True
        except Exception:
            log.exception("Schnelle Spracherkennung fehlt, Whisper hört allein zu")

    async def transcribe(self, pcm: bytes, prompt: str = "", accept: Accept | None = None) -> str:
        if self._ready and accept is not None:
            started = time.perf_counter()
            try:
                text = await self._fast.transcribe(pcm)
                if text and await accept(text):
                    log.info("Schnell erkannt in %.2f s", time.perf_counter() - started)
                    return text
            except Exception:
                log.exception("Schnelle Spracherkennung fehlgeschlagen, Whisper übernimmt")
        return await self._careful.transcribe(pcm, prompt)

    async def keep_warm(self) -> None:
        """Einmal kurz rechnen: Der Server lagert sonst aus, was länger niemand braucht, und der
        erste Befehl nach einer Pause dauert dann Sekunden."""
        if self._ready:
            await self._fast.transcribe(bytes(SAMPLE_RATE))

    def close(self) -> None:
        self._fast.close()
        self._careful.close()
