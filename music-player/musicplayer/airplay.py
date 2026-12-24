"""AirPlay-Sender: schickt den laufenden Ton an einen Empfänger, z. B. einen Yamaha.

Das Protokoll kommt aus pyatv. Dessen fertige Funktion `stream_file` ist für Dateien gebaut, hier
läuft aber ein endloser Strom, bei dem die Titelanzeige mitten im Spiel wechselt. Darum benutzt
diese Datei die inneren Klassen (Version festgenagelt in pyproject.toml).
"""

import asyncio
import logging
import socket
from array import array
from collections.abc import Mapping
from typing import Any

from pyatv import exceptions
from pyatv.auth.hap_pairing import NO_CREDENTIALS
from pyatv.const import Protocol
from pyatv.core import MutableService
from pyatv.core.mdns import unicast
from pyatv.protocols.airplay.auth import extract_credentials
from pyatv.protocols.airplay.utils import pct_to_dbfs
from pyatv.protocols.raop.audio_source import AudioSource
from pyatv.protocols.raop.parsers import MetadataType
from pyatv.protocols.raop.protocols import StreamContext, airplayv1, airplayv2
from pyatv.protocols.raop.stream_client import StreamClient
from pyatv.settings import Settings
from pyatv.support.http import http_connect
from pyatv.support.metadata import EMPTY_METADATA, MediaMetadata
from pyatv.support.rtsp import RtspSession

from musicplayer.audio import CHANNELS, FRAME, RATE, WIDTH, LivePcm

log = logging.getLogger("musicplayer.airplay")

RAOP_PORT = 7000
CONNECT_TIMEOUT_S = 15.0
SCAN_TIMEOUT_S = 3.0
# Was fast jeder Empfänger kann, falls er auf die Suche nicht antwortet.
FALLBACK = {"et": "0,4", "cn": "0,1", "md": "0,1,2", "tp": "UDP", "sr": "44100", "ch": "2"}
MODES = ("1", "1auth", "2")
ERRORS = (
    OSError,  # auch TimeoutError und ConnectionError
    RuntimeError,  # pyatv: "not connected to remote"
    exceptions.ProtocolError,
    exceptions.AuthenticationError,
    exceptions.ConnectionFailedError,
    exceptions.ConnectionLostError,
    exceptions.HttpError,
    exceptions.InvalidResponseError,
    exceptions.OperationTimeoutError,
    exceptions.NotSupportedError,
    exceptions.InvalidStateError,
)


class AirPlayError(RuntimeError):
    """Text für den Nutzer."""


class LiveSource(AudioSource):
    def __init__(self, pcm: LivePcm) -> None:
        self._pcm = pcm

    async def readframes(self, nframes: int) -> bytes:
        samples = array("h", self._pcm.read(nframes * FRAME))
        samples.byteswap()  # AirPlay erwartet das höchstwertige Byte zuerst
        return samples.tobytes()

    async def get_metadata(self) -> MediaMetadata:
        return EMPTY_METADATA

    @property
    def sample_rate(self) -> int:
        return RATE

    @property
    def channels(self) -> int:
        return CHANNELS

    @property
    def sample_size(self) -> int:
        return WIDTH

    @property
    def duration(self) -> int:
        return 0


def alac_frame(pcm: bytes) -> bytes:
    """Verpackt 16-Bit-Stereo (höchstwertiges Byte zuerst) als ALAC-Rahmen ohne Kompression.

    Kopf: 001 (Stereo), 4 Bit Nummer, 12 Bit frei, 1 Bit "Länge folgt nicht", 2 Bit 0, 1 (roh).
    Danach die Werte und 111 als Ende, aufgefüllt auf ganze Bytes.
    """
    bits = (0b001 << 20 | 1) << len(pcm) * 8 | int.from_bytes(pcm)
    return ((bits << 3 | 0b111) << 6).to_bytes(len(pcm) + 4)


class _Rtsp(RtspSession):
    """Kündigt ALAC an. pyatv nennt rohes PCM und beschreibt es zugleich wie ALAC, daraus macht
    zum Beispiel shairport-sync Rauschen. ALAC senden auch Apples eigene Geräte."""

    async def exchange(self, method: str, *args: Any, **kwargs: Any) -> Any:
        if method == "ANNOUNCE":
            kwargs["body"] = kwargs["body"].replace("L16/44100/2", "AppleLossless")
        return await super().exchange(method, *args, **kwargs)


class _AirPlayV1(airplayv1.AirPlayV1):
    async def send_audio_packet(
        self, transport: asyncio.DatagramTransport, rtp_header: bytes, audio: bytes
    ) -> tuple[int, bytes]:
        return await super().send_audio_packet(transport, rtp_header, alac_frame(audio))


class _Client(StreamClient):
    force_auth = False

    @property
    def _requires_auth_setup(self) -> bool:
        return self.force_auth or bool(super()._requires_auth_setup)


async def lookup(host: str) -> tuple[int, dict[str, str]]:
    """Port und Eigenschaften des Empfängers, direkt bei ihm erfragt (kein Multicast nötig)."""
    try:
        answer = await asyncio.wait_for(
            unicast(asyncio.get_running_loop(), host, ["_raop._tcp.local"]), SCAN_TIMEOUT_S
        )
        for service in answer.services:
            if service.type.startswith("_raop.") and service.port:
                return service.port, dict(service.properties)
    except ERRORS as exc:
        log.info("AirPlay-Suche bei %s ohne Antwort (%s)", host, type(exc).__name__)
    return RAOP_PORT, dict(FALLBACK)


class AirPlaySender:
    def __init__(self, control_port: int = 0, timing_port: int = 0) -> None:
        self._ports = control_port, timing_port
        self._client: _Client | None = None
        self._connection: Any = None
        self._rtsp: RtspSession | None = None
        self._context: StreamContext | None = None
        self._task: asyncio.Task[None] | None = None
        self.host = ""
        self.error: str | None = None
        self._stopping = False

    @property
    def connected(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, host: str, pcm: LivePcm, mode: str = "1", volume: float = 30) -> None:
        """Verbindet und beginnt zu senden. `volume` (0 bis 100) gilt ab dem ersten Ton."""
        await self.stop()
        self.host, self.error, self._stopping = host, None, False
        try:
            port, properties = await lookup(host)
            async with asyncio.timeout(CONNECT_TIMEOUT_S):
                await self._connect(host, port, properties, mode)
                assert self._client is not None
                try:
                    await self._client.set_volume(pct_to_dbfs(volume))
                    late = None
                except ERRORS:
                    late = volume  # Manche nehmen die Lautstärke erst an, wenn Ton läuft
        except (*ERRORS, KeyError, ValueError) as exc:
            log.warning("AirPlay zu %s (Weg %s): %s: %s", host, mode, type(exc).__name__, exc)
            await self.stop()
            raise AirPlayError("Die Anlage nimmt die AirPlay-Verbindung nicht an.") from exc
        self._task = asyncio.create_task(self._send(self._client, LiveSource(pcm), late))

    async def _connect(
        self, host: str, port: int, properties: Mapping[str, str], mode: str
    ) -> None:
        settings = Settings()
        settings.protocols.raop.control_port, settings.protocols.raop.timing_port = self._ports
        # pyatv verbindet sich nur mit Adressen, nicht mit Namen.
        found = await asyncio.get_running_loop().getaddrinfo(host, port, family=socket.AF_INET)
        self._connection = await http_connect(str(found[0][4][0]), port)
        self._rtsp = (RtspSession if mode == "2" else _Rtsp)(self._connection)
        self._context = StreamContext()
        service = MutableService(None, Protocol.RAOP, port, properties)
        self._context.credentials = extract_credentials(service) if mode == "2" else NO_CREDENTIALS
        kind = airplayv2.AirPlayV2 if mode == "2" else _AirPlayV1
        self._client = _Client(self._rtsp, self._context, kind(self._context, self._rtsp), settings)
        self._client.force_auth = mode == "1auth"
        await self._client.initialize(properties)

    async def _send(self, client: _Client, source: LiveSource, volume: float | None) -> None:
        try:
            await client.send_audio(source, EMPTY_METADATA, volume=volume)
            if not self._stopping:
                self.error = "Die Anlage hat die Verbindung beendet."
        except ERRORS as exc:
            log.warning("AirPlay unterbrochen: %s", exc.__cause__ or exc)
            self.error = "Die Verbindung zur Anlage ist abgebrochen."
        finally:
            self._close()

    async def show(self, title: str, artist: str, album: str) -> None:
        """Titelanzeige am Empfänger. Klappt das nicht, spielt die Musik trotzdem weiter."""
        client, rtsp, context = self._client, self._rtsp, self._context
        if not (self.connected and client and rtsp and context):
            return
        if MetadataType.Text not in client._metadata_types:
            return
        try:
            await rtsp.set_metadata(
                context.rtsp_session, context.rtpseq, context.rtptime,
                MediaMetadata(title=title, artist=artist, album=album, duration=0.0),
            )  # fmt: skip
        except ERRORS as exc:
            log.info("Titelanzeige nicht gesetzt: %s", exc)

    async def set_volume(self, percent: float) -> None:
        if not (self.connected and self._client):
            raise AirPlayError("Die Anlage ist gerade nicht verbunden.")
        try:
            await self._client.set_volume(pct_to_dbfs(percent))
        except ERRORS as exc:
            raise AirPlayError("Die Anlage nimmt die Lautstärke nicht an.") from exc

    def _close(self) -> None:
        if self._client:
            self._client.close()
        if self._connection:
            self._connection.close()
        self._client = self._connection = self._rtsp = self._context = None

    async def stop(self) -> None:
        if self._task:
            if self._client:
                self._stopping = True
                self._client.stop()  # verlässt die Sendeschleife und meldet sich ab
            _, pending = await asyncio.wait({self._task}, timeout=3)
            if pending:
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
        self._task = None
        self._close()
