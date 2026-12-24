"""Sprachausgabe mit Supertonic 3 (docs/voice.md): natürlicher als Piper, ohne Grafikkarte.

Gerechnet wird mit sherpa-onnx und dem verkleinerten Modell (int8). Piper bleibt geladen und
spricht, wenn Supertonic fehlt oder einen Fehler macht.
"""

import asyncio
import hashlib
import logging
import re
import shutil
import tarfile
import urllib.request
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from cat.voice.audio import float32_to_pcm16, resample
from cat.voice.stt import lower_priority
from cat.voice.tts import PiperTts, speakable

log = logging.getLogger("cat.voice")

MODEL_NAME = "sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
MODEL_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{MODEL_NAME}.tar.bz2"
)
MODEL_SHA256 = "82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427"
MODEL_FILES = {
    "duration_predictor": "duration_predictor.int8.onnx",
    "text_encoder": "text_encoder.int8.onnx",
    "vector_estimator": "vector_estimator.int8.onnx",
    "vocoder": "vocoder.int8.onnx",
    "tts_json": "tts.json",
    "unicode_indexer": "unicode_indexer.bin",
    "voice_style": "voice.bin",
}
# Reihenfolge der Stimmen im Modell: erst fünf Frauen-, dann fünf Männerstimmen.
VOICES = {
    f"{kind}-{n}": first + n - 1 for kind, first in (("frau", 0), ("mann", 5)) for n in range(1, 6)
}
STEPS = 5  # Rechenschritte: mehr klingt kaum anders, dauert aber länger
RATE = 22050  # wie Piper. Das Modell liefert 44100 Hz.
CACHE_BYTES = 6_000_000  # gut 2 Minuten Sprache, nur im Arbeitsspeicher
CACHE_TEXT = 80  # nur kurze Sätze wiederholen sich ("Okay, Küchenlicht ist an.")

# Wird als eigenes Stück gesprochen: Es liegt immer bereit und klingt schon, während der Rest noch
# entsteht. Außerdem braucht "Flurlicht ist an." so nur eine Aufnahme für alle Anfänge.
_LEAD = re.compile(r"^(Okay|Alles klar|Mach ich|Gut|Ja|Nein)[,.] (?=\S.{5,})")
LEADS = ("Okay.", "Alles klar.", "Mach ich.", "Gut.", "Ja.", "Nein.")

_MONTHS = "Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember"
_DATE = re.compile(rf"\b(\d{{1,2}})\.(?=\s+(?:{_MONTHS})\b)")
_NUMBER = re.compile(r"\d+(?:\.\d{3})*(?:,\d+)?")
MAX_DIGITS = 12  # längere Zahlen sind keine Mengen (Kennungen): Ziffer für Ziffer


def spell_numbers(text: str) -> str:
    """Zahlen auf Deutsch ausschreiben: Supertonic verschluckt sonst Minuszeichen und Stellen."""
    from num2words import num2words

    def digits(number: str) -> str:
        return " ".join(num2words(int(d), lang="de") for d in number)

    def word(match: re.Match[str]) -> str:
        whole, _, decimals = match[0].replace(".", "").partition(",")
        if len(whole) > MAX_DIGITS or (len(whole) > 1 and whole[0] == "0"):
            spoken = digits(whole)
        else:
            spoken = num2words(int(whole), lang="de")
        return f"{spoken} Komma {digits(decimals)}" if decimals else spoken

    text = _DATE.sub(lambda m: num2words(int(m[1]), lang="de", to="ordinal") + "n", text)
    text = re.sub(r"(?<![\w,.])[-−](?=\d)", "minus ", text)
    text = re.sub(r"\b1(?= Uhr\b)", "ein", text)
    return _NUMBER.sub(word, text)


def split_lead(text: str) -> list[str]:
    """ "Okay, Flurlicht ist an." -> ["Okay.", "Flurlicht ist an."]"""
    if found := _LEAD.match(text):
        rest = text[found.end() :]
        return [f"{found[1]}.", rest[:1].upper() + rest[1:]]
    return [text]


def _lowpass() -> np.ndarray:
    """Tiefpass bei 10 kHz für 44100 Hz (gefensterter Sinc), damit beim Halbieren nichts zischt."""
    n = np.arange(63) - 31
    taps = np.sinc(2 * 10000 / 44100 * n) * np.hamming(63)
    return (taps / taps.sum()).astype(np.float32)


_TAPS = _lowpass()


def to_pcm(samples: np.ndarray) -> bytes:
    """44100 Hz -> 22050 Hz, auf volle Lautstärke gebracht (macht Piper genauso)."""
    if len(samples) < len(_TAPS):
        return b""
    halved = np.convolve(samples, _TAPS, mode="same")[::2]
    peak = float(np.abs(halved).max())
    return float32_to_pcm16(halved * (0.97 / peak)) if peak > 1e-3 else b""


def model_dir(models_dir: Path) -> Path:
    return models_dir / "supertonic" / MODEL_NAME


def ensure_model(models_dir: Path) -> Path:
    """Das Modell bereitstellen (einmal herunterladen, ca. 130 MB, Prüfsumme kontrollieren)."""
    target = model_dir(models_dir)
    if target.is_dir():
        return target
    root = target.parent
    root.mkdir(parents=True, exist_ok=True)
    log.info("Supertonic: lade das Modell einmalig herunter")
    archive, unpacked = root / "model.part", root / "unpacked.part"
    try:
        digest = hashlib.sha256()
        with urllib.request.urlopen(MODEL_URL, timeout=60) as resp, archive.open("wb") as out:
            while block := resp.read(1 << 20):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != MODEL_SHA256:
            raise ValueError("Prüfsumme des Modells stimmt nicht")
        shutil.rmtree(unpacked, ignore_errors=True)
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(unpacked, filter="data")
        (unpacked / MODEL_NAME).rename(target)  # erst jetzt gilt das Modell als vorhanden
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(unpacked, ignore_errors=True)
    return target


def _store(target: Path, pcm: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    part.write_bytes(pcm)
    part.replace(target)


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _drop_others(folder: Path, keep: set[Path]) -> None:
    for path in folder.glob("*.pcm"):
        if path not in keep:
            path.unlink(missing_ok=True)


class SupertonicTts:
    sample_rate = RATE

    def __init__(
        self,
        models_dir: Path,
        fallback: PiperTts,
        voice: Callable[[], str],
        threads: int = 3,
        nice: int = 10,
    ) -> None:
        self._models_dir = models_dir
        self._fallback = fallback
        self._voice = voice  # wirkt sofort, wenn sie in der Verwaltung geändert wird
        self._threads = threads
        self._model: Any = None
        self._pool = ThreadPoolExecutor(1, "tts", lower_priority, (nice,))
        self._cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._cached = 0

    @property
    def voice_name(self) -> str:
        return f"supertonic-{self._voice()}" if self._model else self._fallback.voice_name

    def _load(self) -> None:
        import sherpa_onnx as so

        folder = ensure_model(self._models_dir)
        files = {key: str(folder / name) for key, name in MODEL_FILES.items()}
        model = so.OfflineTtsModelConfig(num_threads=self._threads)
        model.supertonic = so.OfflineTtsSupertonicModelConfig(**files)
        config = so.OfflineTtsConfig(model=model)
        if not config.validate():  # sonst beendet sherpa-onnx den ganzen Prozess
            raise ValueError("Modelldateien sind unvollständig")
        self._model = so.OfflineTts(config)
        if not self._render("Hallo.", self._voice()):  # Warmlauf
            self._model = None
            raise ValueError("Das Modell liefert keinen Ton")

    async def load(self) -> None:
        await self._fallback.load()
        try:
            await asyncio.get_running_loop().run_in_executor(self._pool, self._load)
        except Exception:
            log.exception("Supertonic konnte nicht geladen werden, Piper spricht")

    def _render(self, text: str, voice: str) -> bytes:
        import sherpa_onnx as so

        options = so.GenerationConfig()
        options.sid = VOICES[voice]
        options.num_steps = STEPS
        options.extra = {"lang": "de"}
        audio = self._model.generate(spell_numbers(text), options)
        return to_pcm(np.asarray(audio.samples, dtype=np.float32))

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        """PCM16, ein Stück je Satz."""
        for part in split_lead(speakable(text)):
            if not part:
                return
            if pcm := await self._speak(part) if self._model else b"":
                yield pcm
                continue
            async for chunk in self._fallback.synthesize(part):
                yield resample(chunk, self._fallback.sample_rate, RATE)

    # --- Vorbereitete Sätze (voice/prepare.py) ---

    def _file(self, voice: str, text: str) -> Path:
        name = hashlib.sha256(f"{MODEL_NAME}|{STEPS}|{voice}|{text}".encode()).hexdigest()[:32]
        return self._models_dir / "supertonic" / "ready" / f"{name}.pcm"

    async def prepare(self, text: str) -> bool:
        """Einen festen Satz schon jetzt sprechen und auf der Platte ablegen. True, wenn dafür
        gerechnet wurde. Nur für Sätze ohne persönlichen Inhalt."""
        if self._model is None:
            return False
        voice, made = self._voice(), False
        for part in split_lead(speakable(text)):
            target = self._file(voice, part)
            if not part or await asyncio.to_thread(target.exists):
                continue
            loop = asyncio.get_running_loop()
            pcm = await loop.run_in_executor(self._pool, self._render, part, voice)
            if pcm:
                await asyncio.to_thread(_store, target, pcm)
                made = True
        return made

    async def tidy(self, texts: Iterable[str]) -> None:
        """Aufnahmen löschen, die zu keinem der Sätze mehr gehören (Gerät umbenannt, andere
        Stimme)."""
        voice = self._voice()
        keep = {self._file(voice, p) for t in texts for p in split_lead(speakable(t))}
        await asyncio.to_thread(_drop_others, self._file(voice, "").parent, keep)

    async def _speak(self, text: str) -> bytes:
        voice = self._voice()
        key = (voice, text)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        if len(text) <= CACHE_TEXT and (ready := await asyncio.to_thread(_read, self._file(*key))):
            return ready
        try:
            loop = asyncio.get_running_loop()
            pcm = await loop.run_in_executor(self._pool, self._render, text, voice)
        except Exception:
            log.exception("Supertonic ist ausgefallen, Piper spricht diesen Satz")
            return b""
        if pcm and len(text) <= CACHE_TEXT and key not in self._cache:
            self._cache[key] = pcm
            self._cached += len(pcm)
            while self._cached > CACHE_BYTES:
                self._cached -= len(self._cache.popitem(last=False)[1])
        return pcm

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._fallback.close()
