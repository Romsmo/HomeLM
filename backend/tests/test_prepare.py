"""Vorgesprochene Antworten: nur feste Sätze und Gerätenamen, nur im Leerlauf."""

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cat.voice.prepare import Preparer, usual_sentences
from tests.test_reflex import make
from tests.test_supertonic import make as make_tts


async def test_only_fixed_sentences_and_only_when_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cat.voice.prepare.PAUSE_S", 0.0)
    state = (await make(tmp_path / "cat")).state
    sentences = usual_sentences(state)
    assert "Okay, Flurlicht ist aus." in sentences and "Okay, Rollo Roman fährt hoch." in sentences
    assert not any("Haustür" in s or "{" in s for s in sentences)

    tts, model, _ = make_tts(tmp_path)
    state.voice = SimpleNamespace(ready=True, tts=tts)  # type: ignore[assignment]
    state.last_activity = time.monotonic()
    preparer = Preparer(state)
    assert await preparer.run_once() == 0 and not model.calls

    state.last_activity = -1e6
    assert await preparer.run_once() > 10
    done = len(model.calls)
    assert await preparer.run_once() == 0 and len(model.calls) == done
