"""Supertonic als Stimme: Zahlen, Ton, Ersatz durch Piper, Auswahl. Das Modell ist nachgestellt."""

import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, get_args

import numpy as np
import pytest

from cat.config import Settings, SupertonicVoice
from cat.settings_store import check
from cat.voice import supertonic
from cat.voice.setup import build_tts
from cat.voice.spoken import in_words
from cat.voice.supertonic import RATE, VOICES, SupertonicTts, to_pcm
from cat.voice.tts import PiperTts


class Piper:
    sample_rate = 16000
    voice_name = "thorsten"

    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def load(self) -> None: ...

    def close(self) -> None: ...

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        self.spoken.append(text)
        yield b"\x03\x00" * 1600


class Audio:
    sample_rate = 44100
    samples = [0.1, -0.1] * 2205 + [0.2] * 4410


class Model:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail = False

    def generate(self, text: str, options: Any) -> Audio:
        self.calls.append((text, options.sid))
        if self.fail:
            raise RuntimeError("kaputt")
        return Audio()


def make(tmp_path: Path, voice: dict[str, str] | None = None) -> tuple[SupertonicTts, Model, Piper]:
    piper, model, chosen = Piper(), Model(), voice or {"name": "mann-2"}
    tts = SupertonicTts(tmp_path, piper, lambda: chosen["name"])  # type: ignore[arg-type]
    tts._model = model
    return tts, model, piper


async def say(tts: Any, text: str) -> bytes:
    return b"".join([chunk async for chunk in tts.synthesize(text)])


async def test_the_chosen_voice_speaks_and_short_sentences_are_kept(tmp_path: Path) -> None:
    voice = {"name": "mann-2"}
    tts, model, piper = make(tmp_path, voice)
    audio = await say(tts, "Es sind **21,5 °C**.")
    assert len(audio) == 2 * 4410 and tts.sample_rate == RATE  # 0,2 s
    assert model.calls == [("Es sind einundzwanzig Komma fünf Grad.", 6)] and piper.spoken == []
    assert tts.voice_name == "supertonic-mann-2"
    assert await say(tts, "Es sind 21,5 °C.") == audio and len(model.calls) == 1
    voice["name"] = "frau-1"  # gilt sofort, die andere Stimme kommt nicht aus dem Speicher
    await say(tts, "Es sind 21,5 °C.")
    assert model.calls[-1][1] == 0


async def test_long_sentences_are_not_kept_and_the_memory_is_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts, model, _ = make(tmp_path)
    for _ in range(2):
        await say(tts, "Ein langer Satz. " * 10)
    assert len(model.calls) == 2 and not tts._cache
    monkeypatch.setattr(supertonic, "CACHE_BYTES", 20_000)
    for text in ("Eins.", "Zwei.", "Drei."):
        await say(tts, text)
    assert [t for _, t in tts._cache] == ["Zwei.", "Drei."]
    assert tts._cached == sum(map(len, tts._cache.values()))


async def test_piper_speaks_when_supertonic_fails(tmp_path: Path) -> None:
    tts, model, piper = make(tmp_path)
    model.fail = True
    audio = await say(tts, "Hallo.")
    assert piper.spoken == ["Hallo."] and len(audio) == 2 * 2205  # auf 22050 Hz umgerechnet
    model.fail = False
    await say(tts, "Hallo.")
    assert piper.spoken == ["Hallo."]


async def test_piper_speaks_when_the_model_cannot_be_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supertonic, "MODEL_URL", (tmp_path / "fehlt").as_uri())
    piper = Piper()
    tts = SupertonicTts(tmp_path, piper, lambda: "mann-2")  # type: ignore[arg-type]
    await tts.load()
    assert await say(tts, "Hallo.") and piper.spoken == ["Hallo."]
    assert tts.voice_name == "thorsten"


def test_a_download_with_a_wrong_checksum_is_thrown_away(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = tmp_path / "falsch.tar.bz2"
    wrong.write_bytes(b"etwas anderes")
    monkeypatch.setattr(supertonic, "MODEL_URL", wrong.as_uri())
    with pytest.raises(ValueError, match="Prüfsumme"):
        supertonic.ensure_model(tmp_path / "models")
    assert list((tmp_path / "models" / "supertonic").iterdir()) == []


def test_sound_is_halved_loud_and_without_aliasing() -> None:
    t = np.arange(44100) / 44100
    low = np.frombuffer(to_pcm(np.sin(2 * np.pi * 1000 * t).astype(np.float32) * 0.1), "<i2")
    assert len(low) == 22050 and 31000 < abs(low).max() <= 32767
    mixed = np.sin(2 * np.pi * 1000 * t) + np.sin(2 * np.pi * 15000 * t)
    spectrum = np.abs(np.fft.rfft(np.frombuffer(to_pcm(mixed.astype(np.float32)), "<i2")))
    assert spectrum[22050 - 15000] < spectrum[1000] / 100  # 15 kHz würde als 7050 Hz pfeifen
    assert to_pcm(np.zeros(1000, np.float32)) == b"" == to_pcm(np.zeros(0, np.float32))


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("Es ist 1 Uhr.", "Es ist ein Uhr."),
        ("Es ist 22 Uhr 44.", "Es ist zweiundzwanzig Uhr vierundvierzig."),
        ("Es sind -3 Grad.", "Es sind minus drei Grad."),
        ("Am 24. Dezember.", "Am vierundzwanzigsten Dezember."),
        ("Es sind 21. Danke.", "Es sind einundzwanzig. Danke."),
        ("Das macht 1.250 Watt.", "Das macht eintausendzweihundertfünfzig Watt."),
        ("Vorwahl 089.", "Vorwahl null acht neun."),
        ("Ohne Zahl.", "Ohne Zahl."),
    ],
)
def test_numbers_are_spelled_out(written: str, spoken: str) -> None:
    assert in_words(written) == spoken


def test_choice_and_default(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)  # type: ignore[call-arg]
    assert (settings.tts_engine, settings.supertonic_voice) == ("supertonic", "mann-2")
    assert isinstance(build_tts(settings), SupertonicTts)
    assert isinstance(build_tts(settings.model_copy(update={"tts_engine": "piper"})), PiperTts)
    assert set(get_args(SupertonicVoice)) == set(VOICES)
    for name in VOICES:
        assert check("supertonic_voice", name) == name
    with pytest.raises(ValueError):
        check("supertonic_voice", "mann-6")


MODELS = Path(os.environ.get("CAT_TEST_MODELS", "/nicht-da"))


@pytest.mark.skipif(not supertonic.model_dir(MODELS).is_dir(), reason="Modell nicht vorhanden")
async def test_real_model() -> None:
    piper = Piper()
    tts = SupertonicTts(MODELS, piper, lambda: "mann-2")  # type: ignore[arg-type]
    await tts.load()
    audio = await say(tts, "Okay, das Küchenlicht ist an.")
    assert 1.5 < len(audio) / 2 / RATE < 4 and piper.spoken == []


async def test_the_opening_word_is_its_own_piece(tmp_path: Path) -> None:
    """ "Okay" klingt schon, während der Rest entsteht, und der Rest gilt für jeden Anfang."""
    tts, model, _ = make(tmp_path)
    chunks = [c async for c in tts.synthesize("Okay, Flurlicht ist an.")]
    assert len(chunks) == 2
    await say(tts, "Alles klar, Flurlicht ist an.")
    assert [t for t, _ in model.calls] == ["Okay.", "Flurlicht ist an.", "Alles klar."]
    assert supertonic.split_lead("Gut.") == ["Gut."]
    assert supertonic.split_lead("Gute Nacht, schlaf gut.") == ["Gute Nacht, schlaf gut."]


async def test_prepared_sentences_need_no_computing(tmp_path: Path) -> None:
    voice = {"name": "mann-2"}
    tts, model, _ = make(tmp_path, voice)
    assert await tts.prepare("Okay, Flurlicht ist an.")
    assert not await tts.prepare("Flurlicht ist an.")
    fresh, other, _ = make(tmp_path, voice)  # nach einem Neustart
    assert await say(fresh, "Okay, Flurlicht ist an.")
    assert len(model.calls) == 2 and not other.calls
    await fresh.tidy(["Gern."])
    assert await fresh.prepare("Flurlicht ist an.")  # die Aufnahme war weg
