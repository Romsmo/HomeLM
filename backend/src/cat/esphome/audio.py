"""Sprachausgabe für ESPHome-Satelliten.

Üblich ist der Weg über HTTP: Das Gerät bekommt über die verschlüsselte Verbindung eine Adresse und
spielt die WAV-Datei ab, während Cat sie noch erzeugt. Kann das Gerät die Adresse nicht erreichen,
bittet es um Audio über die bestehende Verbindung (`paced_chunks`).
"""

import asyncio
import secrets
import struct
import time
from collections.abc import AsyncIterator

from cat.voice.audio import BYTES_PER_SAMPLE, resample, silence

# So viel Ton sammelt techo5, bevor es anfängt (AnnounceBuffer, 750 ms). Kürzere Sätze werden mit
# Stille aufgefüllt, sonst käme "Moment." erst zusammen mit der Antwort aus dem Lautsprecher.
START_S = 0.8
PAD_AFTER_S = 0.3
# techo5 bricht nach 20 s ohne Daten ab. Beim Nachdenken hält ein Hauch Stille die Leitung offen.
KEEPALIVE_S = 5.0
KEEPALIVE_LEN_S = 0.02

API_RATE = 16000
API_CHUNK = 1024
API_LEAD_S = 1.0  # so weit darf das Senden dem Abspielen voraus sein (Puffer im Gerät: ca. 2 s)
URL_TTL_S = 60.0


def wav_header(rate: int) -> bytes:
    """WAV-Kopf für einen Strom unbekannter Länge (16 Bit, mono)."""
    endless = 0xFFFFFFFF
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * BYTES_PER_SAMPLE, BYTES_PER_SAMPLE, 16)
    return b"".join(
        [b"RIFF", struct.pack("<I", endless), b"WAVE", b"fmt ", struct.pack("<I", len(fmt)), fmt]
        + [b"data", struct.pack("<I", endless)]
    )


class ReplyStream:
    """Eine Antwort, die entsteht, während sie schon abgespielt wird. Ein Leser."""

    def __init__(self, rate: int) -> None:
        self.rate = rate
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._closed = False

    def write(self, pcm: bytes) -> None:
        if pcm and not self._closed:
            self._queue.put_nowait(pcm)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.put_nowait(None)

    async def chunks(self) -> AsyncIterator[bytes]:
        """PCM-Stücke, in Sprechpausen mit etwas Stille."""
        # In ganzen Bytes: Mit Sekunden als Kommazahl bliebe ein Rundungsrest, der nie voll würde.
        start = len(silence(START_S, self.rate))
        sent = 0
        while True:
            padding = 0 < sent < start
            try:
                chunk = await asyncio.wait_for(
                    self._queue.get(), PAD_AFTER_S if padding else KEEPALIVE_S
                )
            except TimeoutError:
                chunk = bytes(start - sent) if padding else silence(KEEPALIVE_LEN_S, self.rate)
            if chunk is None:
                return
            sent += len(chunk)
            yield chunk

    async def wav(self) -> AsyncIterator[bytes]:
        yield wav_header(self.rate)
        async for chunk in self.chunks():
            yield chunk


async def paced_chunks(stream: ReplyStream) -> AsyncIterator[bytes]:
    """Dieselbe Antwort als 16-kHz-Blöcke, höchstens `API_LEAD_S` schneller als Echtzeit."""
    ends = time.monotonic()
    async for chunk in stream.chunks():
        pcm = resample(chunk, stream.rate, API_RATE)
        for i in range(0, len(pcm), API_CHUNK):
            piece = pcm[i : i + API_CHUNK]
            now = time.monotonic()
            ends = max(ends, now) + len(piece) / (BYTES_PER_SAMPLE * API_RATE)
            if (ahead := ends - now - API_LEAD_S) > 0:
                await asyncio.sleep(ahead)
            yield piece


class AudioShelf:
    """Gibt Antworten unter einer nicht erratbaren Adresse aus: genau einmal und nur kurz.

    Das Gerät kann sich nicht anmelden. Die Zufallszahl in der Adresse (256 Bit) ist die Anmeldung,
    sie geht nur über die verschlüsselte Geräteverbindung."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[ReplyStream, float]] = {}

    def put(self, stream: ReplyStream) -> str:
        now = time.monotonic()
        self._items = {k: v for k, v in self._items.items() if v[1] > now}
        token = secrets.token_urlsafe(32)
        self._items[token] = (stream, now + URL_TTL_S)
        return token

    def take(self, token: str) -> ReplyStream | None:
        stream, expires = self._items.pop(token, (None, 0.0))
        return stream if expires > time.monotonic() else None
