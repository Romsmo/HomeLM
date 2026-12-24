"""Vergleicht Spracherkenner an künstlich gesprochenen Befehlen (Zeit, Fehlerquote, Speicher).

Eigener Wegwerf-Container, damit das laufende Cat unberührt bleibt (schaltet nichts):

    docker run --rm --cpus 5 --cpu-shares 256 --memory 1500m --network none \
        -v /srv/homelm/data/models:/models:ro -v /srv/homelm/bench:/bench \
        -v /srv/homelm/bench/stt_bench.py:/stt_bench.py:ro \
        homelm-backend:latest python /stt_bench.py

Erwartet unter /bench/parakeet das entpackte Modell sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.
Die Sätze sprechen zehn Supertonic-Stimmen, mit Rauschen und Hall wie aus ein paar Metern.
"""

import json
import re
import resource
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

MODELS, BENCH = Path("/models"), Path("/bench")
PROMPT = (
    "Smart Home: Büro, Flur, Garten, Küche, Marius Zimmer, Romans Zimmer, Terrasse, Wohnzimmer, "
    "Licht, Rollladen, Heizung. Lauter. Leiser. Stopp. Pause. Hey Cat. Hallo Cat. Okay Cat."
)
SENTENCES = """Mach das Licht aus.
Schalte das Deckenlicht Roman an.
Fahr das Dachrollo bei Roman runter.
Rollo Marius auf fünfzig Prozent.
Schließe die Markisen.
Markise Nord einfahren.
Mach die Terrassenlampen blau.
Lichterketten an.
Schalte die Yamaha aus.
Wie wird das Wetter morgen?
Wie wird das Wetter in Volksgarten?
Wie spät ist es?
Stell einen Timer auf zwölf Minuten.
Weck mich morgen um halb sieben.
Setz Milch und Eier auf die Einkaufsliste.
Was steht heute im Kalender?
Spiel meine Playlist.
Leiser.
Lauter.
Stopp.
Pause.
Ja.
Welche Lichter sind an?
Ist das Rollo in Romans Zimmer zu?
Mach alle Lichter im Haus aus.
Wie viele Tage sind es noch bis Ostern?
Erinnere mich in zwanzig Minuten an die Wäsche.
Mach das Licht im Flur etwas heller.
Welche Automationen sind aktiv?
Was ist die Hauptstadt von Australien?""".splitlines()


def words(text: str) -> list[str]:
    from cat.intents.text import number_word, tokenize

    found = tokenize(text.replace("%", " Prozent"))
    return [str(n) if (n := number_word(w)) is not None else w for w in found]


def distance(a: list[str], b: list[str]) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def supertonic(threads: int):  # noqa: ANN201
    import sherpa_onnx as so

    from cat.voice.supertonic import MODEL_FILES, model_dir

    folder = model_dir(MODELS)
    model = so.OfflineTtsModelConfig(num_threads=threads)
    model.supertonic = so.OfflineTtsSupertonicModelConfig(
        **{k: str(folder / v) for k, v in MODEL_FILES.items()}
    )
    return so.OfflineTts(so.OfflineTtsConfig(model=model))


def say(tts, text: str, voice: int, steps: int = 5) -> np.ndarray:  # noqa: ANN001
    import sherpa_onnx as so

    options = so.GenerationConfig()
    options.sid, options.num_steps, options.extra = voice, steps, {"lang": "de"}
    return np.asarray(tts.generate(text, options).samples, dtype=np.float32)


def make() -> None:
    from cat.voice.audio import float32_to_pcm16, resample

    rng = np.random.default_rng(1)
    tts = supertonic(3)
    decay = np.exp(-np.arange(8000) / 1600) * rng.standard_normal(8000) * 0.06
    decay[0] = 1.0
    for i, sentence in enumerate(SENTENCES):
        pcm = resample(float32_to_pcm16(say(tts, sentence, i % 10)), 44100, 16000)
        dry = np.frombuffer(pcm, dtype=np.int16) / 32768
        wet = np.convolve(dry, decay)[: len(dry) + 4000]
        wet = wet / max(np.abs(wet).max(), 1e-6) * 0.4
        noise = np.convolve(rng.standard_normal(len(wet)), np.ones(8) / 8, "same")
        wet = wet + noise * np.sqrt((wet**2).mean() / (noise**2).mean()) * 0.15
        (BENCH / f"{i:02}.pcm").write_bytes((wet * 32767).astype(np.int16).tobytes())
    print("Ton erzeugt", flush=True)


def vocab(folder: Path) -> str:
    """bpe.vocab aus tokens.txt: Die Reihenfolge ist zugleich der Rang der Wortstücke."""
    out = BENCH / "bpe.vocab"
    rows = [r.rsplit(" ", 1) for r in (folder / "tokens.txt").read_text("utf-8").splitlines()]
    out.write_text("".join(f"{piece}\t{-int(rank)}\n" for piece, rank in rows))
    return str(out)


def run(engine: str, threads: int) -> None:
    if engine == "whisper":
        from faster_whisper import WhisperModel

        model = WhisperModel(
            "small",
            device="cpu",
            compute_type="int8",
            cpu_threads=threads,
            download_root=str(MODELS / "whisper"),
            local_files_only=True,
        )

        def hear(audio: np.ndarray) -> str:
            segments, _ = model.transcribe(
                audio,
                language="de",
                beam_size=1,
                vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=PROMPT,
                temperature=0.0,
            )
            return " ".join(s.text.strip() for s in segments)

    else:
        import sherpa_onnx as so

        folder = BENCH / "parakeet"
        more: dict[str, object] = {}
        if engine == "parakeet-names":
            names = BENCH / "names.txt"
            names.write_text(
                "Deckenlicht\nDachrollo\nRollo\nRomans\nMarius\nMarkise Nord\nMarkisen\nYamaha\n"
                "Lichterketten\nTerrassenlampen\nTimer\nPlaylist\n"
            )
            more = {
                "decoding_method": "modified_beam_search",
                "hotwords_file": str(names),
                "hotwords_score": 1.5,
                "modeling_unit": "bpe",
                "bpe_vocab": vocab(folder),
            }
        model = so.OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder.int8.onnx"),
            decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"),
            tokens=str(folder / "tokens.txt"),
            num_threads=threads,
            model_type="nemo_transducer",
            **more,
        )

        def hear(audio: np.ndarray) -> str:
            stream = model.create_stream()
            stream.accept_waveform(16000, audio)
            model.decode_stream(stream)
            return str(stream.result.text)

    hear(np.zeros(16000, dtype=np.float32))
    wrong = total = exact = 0
    times, misses = [], []
    for i, sentence in enumerate(SENTENCES):
        audio = np.frombuffer((BENCH / f"{i:02}.pcm").read_bytes(), dtype=np.int16) / 32768
        started = time.perf_counter()
        text = hear(audio.astype(np.float32))
        times.append(time.perf_counter() - started)
        want, got = words(sentence), words(text)
        errors = distance(want, got)
        wrong, total, exact = wrong + errors, total + len(want), exact + (errors == 0)
        if errors:
            misses.append(f"{sentence} => {text}")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    now = int(re.search(r"VmRSS:\s+(\d+)", Path("/proc/self/status").read_text())[1]) // 1024
    print(
        json.dumps(
            {
                "engine": engine,
                "threads": threads,
                "median_s": round(float(np.median(times)), 2),
                "max_s": round(max(times), 2),
                "word_errors_%": round(100 * wrong / total, 1),
                "exact": f"{exact}/{len(SENTENCES)}",
                "rss_mb": now,
                "peak_mb": rss,
            }
        ),
        flush=True,
    )
    print("\n".join("   " + m for m in misses), flush=True)


def speak() -> None:
    for threads in (3, 5):
        tts = supertonic(threads)
        say(tts, "Hallo.", 6)
        for steps in (2, 3, 5):
            row = []
            for text in (
                "Okay.",
                "Okay, Deckenlicht Roman ist an.",
                "Morgen wird es wolkig bei höchstens acht Grad, am Nachmittag regnet es.",
            ):
                started = time.perf_counter()
                samples = say(tts, text, 6, steps)
                row.append(f"{time.perf_counter() - started:.2f}s/{len(samples) / 44100:.1f}s")
            print(f"Stimme: {threads} Threads, {steps} Schritte: {row}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "one":
        run(sys.argv[2], int(sys.argv[3]))
    else:
        make()
        speak()
        for engine, threads in (
            ("whisper", 3),
            ("parakeet", 3),
            ("parakeet", 5),
            ("parakeet-names", 3),
        ):
            subprocess.run([sys.executable, __file__, "one", engine, str(threads)], check=False)
