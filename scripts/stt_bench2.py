"""Zweiter Vergleich der Spracherkenner: drei Stimmen je Satz, kürzeres Whisper-Fenster und ein
deutscher Vorspann für Parakeet. Aufruf und Voraussetzungen wie `stt_bench.py` (beide Dateien
nebeneinander einhängen). Alle Texte landen in /bench/texts.json.
"""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from stt_bench import BENCH, MODELS, PROMPT, SENTENCES, distance, say, supertonic, words

SHORT = "Weiter.|Nein.|Danke.|Licht an.|Rollo runter.|Guten Morgen.|Etwas leiser.|Timer stoppen."
ALL = SENTENCES + SHORT.split("|")
LEAD = "Ich spreche jetzt Deutsch."


def sound(tts, text: str, voice: int, rng, decay) -> np.ndarray:  # noqa: ANN001
    from cat.voice.audio import float32_to_pcm16, resample

    pcm = resample(float32_to_pcm16(say(tts, text, voice)), 44100, 16000)
    dry = np.frombuffer(pcm, dtype=np.int16) / 32768
    if decay is None:
        return dry
    wet = np.convolve(dry, decay)[: len(dry) + 4000]
    wet = wet / max(np.abs(wet).max(), 1e-6) * 0.4
    noise = np.convolve(rng.standard_normal(len(wet)), np.ones(8) / 8, "same")
    return wet + noise * np.sqrt((wet**2).mean() / (noise**2).mean()) * 0.15


def make() -> None:
    rng = np.random.default_rng(2)
    tts = supertonic(3)
    decay = np.exp(-np.arange(8000) / 1600) * rng.standard_normal(8000) * 0.04
    decay[0] = 1.0
    data = {"lead": sound(tts, LEAD, 6, rng, None)}
    for i, sentence in enumerate(ALL):
        for k in range(3):
            data[f"{i}_{k}"] = sound(tts, sentence, (i + 3 * k) % 10, rng, decay)
    np.savez(BENCH / "v2.npz", **{k: v.astype(np.float32) for k, v in data.items()})


def whisper(seconds: int):  # noqa: ANN201
    import faster_whisper.transcribe as ft

    if seconds:  # faster-whisper füllt sonst jede Äußerung auf 30 Sekunden auf
        original = ft.pad_or_trim
        ft.pad_or_trim = lambda a, length=3000, *, axis=-1: original(a, seconds * 100, axis=axis)
    model = ft.WhisperModel(
        "small",
        device="cpu",
        compute_type="int8",
        cpu_threads=3,
        download_root=str(MODELS / "whisper"),
        local_files_only=True,
    )

    def hear(audio: np.ndarray) -> str:
        segments, _ = model.transcribe(
            audio,
            language="de",
            beam_size=1,
            condition_on_previous_text=False,
            initial_prompt=PROMPT,
            temperature=0.0,
            without_timestamps=bool(seconds),
        )
        return " ".join(s.text.strip() for s in segments)

    return hear


def parakeet(kind: str, lead: np.ndarray):  # noqa: ANN201
    import sherpa_onnx as so

    folder = BENCH / "parakeet"
    model = so.OfflineRecognizer.from_transducer(
        **{k: str(folder / f"{k}.int8.onnx") for k in ("encoder", "decoder", "joiner")},
        tokens=str(folder / "tokens.txt"),
        num_threads=3,
        model_type="nemo_transducer",
    )
    quiet = np.zeros(8000, dtype=np.float32)
    front = {"plain": quiet[:0], "pad": quiet, "lead": np.concatenate([lead, quiet])}[kind]

    def hear(audio: np.ndarray) -> str:
        stream = model.create_stream()
        tail = quiet[:0] if kind == "plain" else quiet
        stream.accept_waveform(16000, np.concatenate([front, audio, tail]))
        model.decode_stream(stream)
        found = stream.result
        start = len(front) / 16000 - 0.25 if kind == "lead" else -1.0
        kept = [t for t, at in zip(found.tokens, found.timestamps, strict=False) if at >= start]
        return "".join(kept).replace("▁", " ").strip()

    return hear


def run(engine: str) -> None:
    data = np.load(BENCH / "v2.npz")
    name, _, kind = engine.partition("-")
    hear = whisper(int(kind)) if name == "whisper" else parakeet(kind, data["lead"])
    hear(np.zeros(16000, dtype=np.float32))
    wrong = total = exact = 0
    times, texts = [], {}
    for i, sentence in enumerate(ALL):
        want = words(sentence)
        for k in range(3):
            started = time.perf_counter()
            text = hear(data[f"{i}_{k}"])
            times.append(time.perf_counter() - started)
            texts[f"{i}_{k}"] = text
            errors = distance(want, words(text))
            wrong, total, exact = wrong + errors, total + len(want), exact + (errors == 0)
    status = Path("/proc/self/status").read_text()
    row = {
        "engine": engine,
        "median_s": round(float(np.median(times)), 2),
        "max_s": round(max(times), 2),
        "word_errors_%": round(100 * wrong / total, 1),
        "exact": f"{exact}/{len(ALL) * 3}",
        "rss_mb": int(re.search(r"VmRSS:\s+(\d+)", status)[1]) // 1024,
    }
    print(json.dumps(row), flush=True)
    target = BENCH / "texts.json"
    known = json.loads(target.read_text()) if target.exists() else {}
    known[engine] = texts
    target.write_text(json.dumps(known, ensure_ascii=False, indent=0))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run(sys.argv[1])
    else:
        make()
        for name in ("whisper-0", "whisper-15", "whisper-10", "whisper-8") + (
            "parakeet-plain",
            "parakeet-pad",
            "parakeet-lead",
        ):
            subprocess.run([sys.executable, __file__, name], check=False)
