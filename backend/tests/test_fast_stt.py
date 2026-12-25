"""Schnelle Spracherkennung mit Gegenprobe (voice/fast_stt.py). Die Modelle sind nachgestellt."""

from pathlib import Path
from typing import Any

import pytest

from cat.voice.fast_stt import UNCLEAR, UNDERSTOOD, CheckedStt, ParakeetStt
from cat.voice.heard import tidy
from cat.voice.setup import build_stt
from cat.voice.stt import WhisperStt
from tests.test_quick import Env


class Heard:
    def __init__(self, text: str, broken: bool = False) -> None:
        self.text, self.broken, self.calls = text, broken, 0

    async def load(self) -> None:
        if self.broken:
            raise OSError("kein Modell")

    async def transcribe(self, pcm: bytes, prompt: str = "") -> str:
        self.calls += 1
        return self.text

    def close(self) -> None: ...


async def _rate(text: str) -> int:
    return UNDERSTOOD if text in ("Licht aus.", "Lauter.") else UNCLEAR


@pytest.mark.parametrize(
    ("fast", "expected", "checks"),
    [
        ("Licht aus.", "Licht aus.", 0),
        ("Lower.", "Lauter.", 1),
        ("", "Lauter.", 1),
        ("Wer bist du?", "Wer bist du?", 0),
    ],
)
async def test_only_doubtful_text_is_checked(fast: str, expected: str, checks: int) -> None:
    careful = Heard("Lauter.")
    stt = CheckedStt(Heard(fast), careful)
    await stt.load()
    assert await stt.transcribe(b"", "", _rate) == expected
    assert careful.calls == checks


async def test_whisper_works_alone_when_the_fast_model_is_missing() -> None:
    fast = Heard("Licht aus.", broken=True)
    stt = CheckedStt(fast, Heard("Lauter."))
    await stt.load()
    assert await stt.transcribe(b"", "", _rate) == "Lauter."
    assert fast.calls == 0


async def test_whisper_is_only_in_memory_when_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    class Careful(Heard):
        loaded = 0

        async def load(self) -> None:
            self.loaded += 1

        async def unload(self) -> None:
            self.loaded -= 1

    careful = Careful("Lauter.")
    stt = CheckedStt(Heard("Lower."), careful)
    await stt.load()
    assert careful.loaded == 0
    assert await stt.transcribe(b"", "", _rate) == "Lauter."
    await stt.keep_warm()
    assert careful.loaded == 1  # eben erst gebraucht
    monkeypatch.setattr("cat.voice.fast_stt.UNLOAD_AFTER_S", -1.0)
    await stt.keep_warm()
    assert careful.loaded == 0


async def test_missing_files_do_not_kill_the_process(tmp_path: Path) -> None:
    stt = ParakeetStt(tmp_path)
    stt._folder.mkdir(parents=True)
    with pytest.raises(FileNotFoundError):
        await stt.load()


def test_switch(tmp_path: Path) -> None:
    settings: Any = Env(tmp_path).state.settings
    assert isinstance(build_stt(settings.model_copy(update={"stt_fast": False})), WhisperStt)
    assert isinstance(build_stt(settings.model_copy(update={"stt_fast": True})), CheckedStt)


@pytest.mark.parametrize(
    ("text", "enough"),
    [
        ("Mach das Licht im Flur aus.", True),
        ("Wie wird das Wetter morgen?", True),
        ("Wie spät ist es?", True),
        ("Stell einen Timer auf 12 Minuten.", True),
        ("Stopp.", True),
        ("Setz Milch und Eier auf die Einkaufsliste.", True),
        # Verhört oder für das Modell
        ("Lower.", False),
        ("Holo Mario is of 50%.", False),
        ("Fall es davon bei Ruhren runter.", False),
        ("Was ist die Hauptstadt von Australien?", False),
    ],
)
async def test_what_the_first_stage_trusts(tmp_path: Path, text: str, enough: bool) -> None:
    env = Env(tmp_path)
    await env.state.devices.refresh_all()
    assert await env.state.reflex.understands(text, "voice:x", None) is enough
    assert not env.house.sent


async def test_free_speech_keeps_the_better_text() -> None:
    stt = CheckedStt(Heard("Was ist die Hauptstadt?"), Heard("Was ißt die Hauptstadt?"))
    await stt.load()
    assert await stt.transcribe(b"", "", _rate) == "Was ist die Hauptstadt?"
    foreign = CheckedStt(Heard("What is it."), Heard("Was ist es?"))
    await foreign.load()
    assert await foreign.transcribe(b"", "", _rate) == "Was ist es?"


@pytest.mark.parametrize(
    ("heard", "meant"),
    [
        ("Rolle runter.", "Rollo runter."),
        ("Hollow Marius auf 50%", "Rollo Marius auf 50%"),
        ("Fahre das Dach Hollo bei Roman runter.", "Fahre das Dachrollo bei Roman runter."),
        ("Schließe die Markese.", "Schließe die Markisen."),
        ("Mag diese Nord einfahren.", "Markise Nord einfahren."),
        ("Stell ein Thema auf 12 Minuten.", "Stell einen Timer auf 12 Minuten."),
        ("Thema stoppen.", "Timer stoppen."),
        (". Lauter.", "Lauter."),
        ("Schalte das Deckendicht Roman an.", "Schalte das Deckenlicht Roman an."),
        ("Schalte die Jammer aus.", "Schalte die Yamaha aus."),
    ],
)
def test_known_mishearings(heard: str, meant: str) -> None:
    assert tidy(heard) == meant


@pytest.mark.parametrize(
    "text",
    [
        "Hallo Cat, mach das Licht aus.",
        "Hallo Cat mach das Rollo runter.",
        "Hallo, wie geht es dir?",
        "Meine Rolle in dem Film war gut.",
        "Das Thema ist heute Musik.",
        "Was stellt ein Team auf?",
        "Wie viele Teams spielen in der Bundesliga?",
        "Schließe die Marke nicht aus.",
        "Mach das nicht an.",
        "Schließe die Terrassentür.",
        "Mark ist in Hamburg.",
    ],
)
def test_other_sentences_stay(text: str) -> None:
    assert tidy(text) == text
