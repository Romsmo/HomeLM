"""Ton im Container: ein stummes PulseAudio-Gerät, in das der Browser spielt, und seine Abnehmer.

Der Browser (oder ffmpeg bei Radiosendern) spielt in das gedachte Gerät `music`. `parec` liest dort
mit, und `Tap` verteilt die Stücke an AirPlay und an MP3-Hörer. Aufgezeichnet wird nichts.
"""

import asyncio
import logging
import os
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path

log = logging.getLogger("catmusic.audio")

RATE, CHANNELS, WIDTH = 44100, 2, 2
FRAME = CHANNELS * WIDTH
CHUNK = FRAME * RATE // 50  # 20 ms
SINK = "music"
STOP_TIMEOUT_S = 5.0


async def end(proc: asyncio.subprocess.Process | None) -> None:
    """Beendet einen eigenen Prozess, notfalls hart."""
    if proc is None or proc.returncode is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), STOP_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()


class LivePcm:
    """Puffer eines Abnehmers. Fehlt Ton, gibt es Stille: Der Takt darf nie stehen bleiben."""

    def __init__(self, start_s: float = 0.2, limit_s: float = 1.0) -> None:
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._start = int(start_s * RATE) * FRAME
        self._limit = int(limit_s * RATE) * FRAME
        self._filling = True

    def feed(self, data: bytes) -> None:
        self._chunks.append(data)
        self._size += len(data)
        while self._size > self._limit:  # Der Abnehmer hängt: Altes weg, sonst wächst der Verzug
            self._size -= len(self._chunks.popleft())

    def read(self, size: int) -> bytes:
        if self._filling and self._size < self._start:
            return bytes(size)
        self._filling = False
        out = bytearray()
        while self._chunks and len(out) < size:
            chunk = self._chunks.popleft()
            need = size - len(out)
            out += chunk[:need]
            if len(chunk) > need:
                self._chunks.appendleft(chunk[need:])
        self._size -= len(out)
        if len(out) < size:
            self._filling = True
            out += bytes(size - len(out))
        return bytes(out)


class Tap:
    """Liest das Gerät `music` mit und verteilt den Ton."""

    def __init__(self) -> None:
        self._listeners: set[LivePcm] = set()
        self._queues: set[asyncio.Queue[bytes]] = set()
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._proc = await asyncio.create_subprocess_exec(
            "parec", f"--device={SINK}.monitor", "--raw", "--format=s16le", f"--rate={RATE}",
            f"--channels={CHANNELS}", "--latency-msec=40", stdout=asyncio.subprocess.PIPE,
        )  # fmt: skip
        self._task = asyncio.create_task(self._pump(self._proc))

    async def stop(self) -> None:
        await end(self._proc)
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)
        self._proc = self._task = None

    async def _pump(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                self.push(await proc.stdout.readexactly(CHUNK))
        except asyncio.IncompleteReadError:
            log.info("Tonabnahme beendet")

    def push(self, data: bytes) -> None:
        for listener in self._listeners:
            listener.feed(data)
        for queue in self._queues:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(data)

    def listen(self) -> LivePcm:
        listener = LivePcm()
        self._listeners.add(listener)
        return listener

    def drop(self, listener: LivePcm) -> None:
        self._listeners.discard(listener)

    async def mp3(self) -> AsyncIterator[bytes]:
        """Endloser MP3-Strom für einen Hörer (Echo Dot)."""
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", str(RATE), "-ac", str(CHANNELS),
            "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", "256k", "-flush_packets", "1", "-f",
            "mp3", "pipe:1", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )  # fmt: skip
        queue: asyncio.Queue[bytes] = asyncio.Queue(100)
        self._queues.add(queue)

        async def feed() -> None:
            assert proc.stdin is not None
            try:
                while True:
                    proc.stdin.write(await queue.get())
                    await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                return

        feeder = asyncio.create_task(feed())
        try:
            assert proc.stdout is not None
            while chunk := await proc.stdout.read(4096):
                yield chunk
        finally:
            self._queues.discard(queue)
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)
            await end(proc)


class Pulse:
    """Eigener PulseAudio-Dienst nur für diesen Container."""

    def __init__(self, runtime: Path) -> None:
        self._runtime = runtime
        self._socket = runtime / "pulse.sock"
        self._proc: asyncio.subprocess.Process | None = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        if self.running:
            return
        self._runtime.mkdir(parents=True, exist_ok=True)
        self._socket.unlink(missing_ok=True)
        os.environ["PULSE_SERVER"] = f"unix:{self._socket}"
        self._proc = await asyncio.create_subprocess_exec(
            "pulseaudio", "-n", "--daemonize=no", "--exit-idle-time=-1", "--use-pid-file=no",
            "--log-level=warning", "--disallow-exit",
            "-L", f"module-native-protocol-unix socket={self._socket} auth-anonymous=1",
            "-L", f"module-null-sink sink_name={SINK} rate={RATE} channels={CHANNELS}",
            env={**os.environ, "HOME": str(self._runtime), "XDG_RUNTIME_DIR": str(self._runtime)},
        )  # fmt: skip
        for _ in range(100):
            if self._socket.exists():
                return
            if not self.running:
                break
            await asyncio.sleep(0.05)
        raise RuntimeError("PulseAudio startet nicht.")

    async def stop(self) -> None:
        await end(self._proc)
        self._proc = None


class UrlPlayer:
    """Spielt eine Adresse (Radiosender) in dasselbe Gerät wie der Browser."""

    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self.title = ""
        self.url = ""

    @property
    def playing(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def play(self, url: str, title: str) -> None:
        if not url.startswith(("http://", "https://")):
            raise ValueError("Nur http und https sind erlaubt.")
        await self.stop()
        self.url, self.title = url, title
        self._proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-loglevel", "error", "-nostdin",
            "-protocol_whitelist", "http,https,tcp,tls,crypto,hls,httpproxy",
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10",
            "-i", url, "-vn", "-ac", str(CHANNELS), "-ar", str(RATE), "-f", "pulse",
            "-device", SINK, "Cat Radio",
        )  # fmt: skip

    async def stop(self) -> None:
        await end(self._proc)
        self._proc = None
