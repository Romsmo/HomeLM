"""Schnelle Spracherkennung mit Gegenprobe (docs/voice.md).

Parakeet TDT 0.6B v3 ist auf dem Server schneller und genauer als Whisper small. Kommt nichts oder
kein Deutsch heraus, hört Whisper noch einmal hin.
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
from cat.voice.heard import foreign, tidy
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

# Was Cat mit einem Text anfangen kann. Bei UNDERSTOOD braucht es keine Gegenprobe.
NOT_ADDRESSED, UNCLEAR, UNDERSTOOD = 0, 1, 2
Rate = Callable[[str], Awaitable[int]]

# Ein gesprochener deutscher Satz vor jeder Äußerung: Ohne ihn hört das Modell kurze Wörter englisch
# ("Ja" als "Yeah"). Sein Text wird über die Zeitstempel wieder abgeschnitten.
LEAD_TEXT = "Ich spreche jetzt Deutsch."
GAP_S = 0.5
UNLOAD_AFTER_S = 600.0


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
        self._lead = np.zeros(0, dtype=np.float32)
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

    def set_lead(self, pcm: bytes) -> None:
        """`LEAD_TEXT` als 16-kHz-Aufnahme."""
        gap = np.zeros(int(GAP_S * SAMPLE_RATE), dtype=np.float32)
        self._lead = np.concatenate([np.asarray(pcm16_to_float32(pcm), dtype=np.float32), gap])

    def _transcribe(self, pcm: bytes) -> str:
        lead = self._lead
        tail = np.zeros(int(GAP_S * SAMPLE_RATE), dtype=np.float32)
        stream = self._model.create_stream()
        stream.accept_waveform(SAMPLE_RATE, np.concatenate([lead, pcm16_to_float32(pcm), tail]))
        self._model.decode_stream(stream)
        found = stream.result
        if not len(lead):
            return str(found.text).strip()
        start = len(lead) / SAMPLE_RATE - GAP_S / 2
        kept = [t for t, at in zip(found.tokens, found.timestamps, strict=False) if at >= start]
        return "".join(kept).replace("▁", " ").strip()

    async def transcribe(self, pcm: bytes, prompt: str = "") -> str:
        if self._model is None:
            raise RuntimeError("Das schnelle Erkennungsmodell ist noch nicht geladen")
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._transcribe, pcm)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


class CheckedStt:
    """Erst schnell. Whisper hört nur nach, wenn nichts oder kein Deutsch herauskam, und liegt nur
    dann im Speicher: In der Messung rettete er 1 von 114 Sätzen, kostet aber 600 MB."""

    def __init__(self, fast: Recognizer, careful: Recognizer) -> None:
        self._fast = fast
        self._careful = careful
        self._ready = False
        self._careful_used: float | None = None  # None: nicht geladen
        self._loading = asyncio.Lock()

    async def load(self) -> None:
        try:
            await self._fast.load()
            self._ready = True
        except Exception:
            log.exception("Schnelle Spracherkennung fehlt, Whisper hört allein zu")
            await self._check(b"", "", load_only=True)

    def set_lead(self, pcm: bytes) -> None:
        if isinstance(self._fast, ParakeetStt):
            self._fast.set_lead(pcm)

    async def _check(self, pcm: bytes, prompt: str, load_only: bool = False) -> str:
        async with self._loading:
            if self._careful_used is None:
                await self._careful.load()
            self._careful_used = time.monotonic()
            return "" if load_only else tidy(await self._careful.transcribe(pcm, prompt))

    async def transcribe(self, pcm: bytes, prompt: str = "", rate: Rate | None = None) -> str:
        fast = ""
        if self._ready:
            try:
                fast = tidy(await self._fast.transcribe(pcm))
                rating = await rate(fast) if fast and rate else UNCLEAR
                if fast and (rating == UNDERSTOOD or not foreign(fast)):
                    return fast
            except Exception:
                log.exception("Schnelle Spracherkennung fehlgeschlagen, Whisper übernimmt")
        try:
            careful = await self._check(pcm, prompt)
        except Exception:
            if not self._ready:
                raise
            log.exception("Gegenprobe mit Whisper nicht möglich")
            return fast
        if careful and rate is not None:
            await rate(careful)
        return careful or fast

    async def keep_warm(self) -> None:
        """Einmal kurz rechnen: Der Server lagert sonst aus, was länger niemand braucht, und der
        erste Befehl nach einer Pause dauert dann Sekunden. Whisper darf dagegen wieder gehen."""
        if not self._ready:
            return
        await self._fast.transcribe(bytes(SAMPLE_RATE))
        used = self._careful_used
        if used is not None and time.monotonic() - used > UNLOAD_AFTER_S:
            async with self._loading:
                self._careful_used = None
                if unload := getattr(self._careful, "unload", None):
                    await unload()

    def close(self) -> None:
        self._fast.close()
        self._careful.close()
