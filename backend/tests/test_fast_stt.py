"""Schnelle Spracherkennung mit Gegenprobe (voice/fast_stt.py). Die Modelle sind nachgestellt."""

from pathlib import Path
from typing import Any

import pytest

from cat.voice.fast_stt import CheckedStt, ParakeetStt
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


async def _is_command(text: str) -> bool:
    return text == "Licht aus."


@pytest.mark.parametrize(
    ("fast", "expected", "checks"),
    [("Licht aus.", "Licht aus.", 0), ("Lower.", "Lauter.", 1), ("", "Lauter.", 1)],
)
async def test_only_doubtful_text_is_checked(fast: str, expected: str, checks: int) -> None:
    careful = Heard("Lauter.")
    stt = CheckedStt(Heard(fast), careful)
    await stt.load()
    assert await stt.transcribe(b"", "", _is_command) == expected
    assert careful.calls == checks


async def test_whisper_works_alone_when_the_fast_model_is_missing() -> None:
    fast = Heard("Licht aus.", broken=True)
    stt = CheckedStt(fast, Heard("Lauter."))
    await stt.load()
    assert await stt.transcribe(b"", "", _is_command) == "Lauter."
    assert fast.calls == 0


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
        # Freier Text: Ob "Milch" stimmt, weiß die erste Stufe nicht
        ("Setz Milch und Eier auf die Einkaufsliste.", False),
        ("Erinnere mich in 20 Minuten an die Wäsche.", False),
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
