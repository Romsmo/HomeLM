"""ESPHome-Satelliten (Echo Dot mit techo5): Register, Audio, Gesprächsablauf, API."""

import asyncio
import base64
import stat
import struct
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aioesphomeapi import (
    APIVersion,
    BinarySensorInfo,
    BinarySensorState,
    ButtonInfo,
    DeviceInfo,
    InvalidEncryptionKeyAPIError,
    LightInfo,
    MediaPlayerCommand,
    MediaPlayerEntityState,
    MediaPlayerInfo,
    NumberInfo,
    NumberState,
    SelectInfo,
    SwitchInfo,
    SwitchState,
    UpdateInfo,
    VoiceAssistantConfigurationResponse,
    VoiceAssistantFeature,
    VoiceAssistantWakeWord,
)
from fastapi.testclient import TestClient

from cat.agent.loop import Agent
from cat.agent.prompt import COMPACT_HIDDEN
from cat.agent.tools import ToolContext, ToolRegistry
from cat.config import Settings
from cat.esphome import audio, link, setup
from cat.esphome.audio import AudioShelf, ReplyStream, paced_chunks
from cat.esphome.entities import entity_key
from cat.esphome.store import DeviceStore, EsphomeDevice, StoreError
from cat.llm.base import TextDelta
from cat.main import create_app
from cat.music.ducking import EchoDucking
from cat.voice.pipeline import VoiceEngine
from cat.ws.protocol import ChatMessage
from tests.conftest import PASSWORD
from tests.fakes import FakeProvider
from tests.test_voice import FakeStt, FakeVad, make_engine

KEY = base64.b64encode(bytes(range(1, 33))).decode()
OTHER_KEY = base64.b64encode(bytes(range(2, 34))).decode()
DOT = EsphomeDevice("kueche-dot", "Echo Dot", "Küche", "192.168.0.60")
SPEECH = b"\x01\x00" * 512
VOICE = VoiceAssistantFeature.VOICE_ASSISTANT | VoiceAssistantFeature.API_AUDIO


# --- Register ---


def test_store_keeps_the_key_out_of_the_list_and_private(tmp_path: Path) -> None:
    store = DeviceStore(tmp_path / "esphome.yaml", tmp_path / "keys")
    store.save(DOT, KEY)
    assert KEY not in (tmp_path / "esphome.yaml").read_text(encoding="utf-8")
    assert store.load() == {"kueche-dot": DOT} and store.key("kueche-dot") == KEY
    if sys.platform != "win32":
        assert stat.S_IMODE((tmp_path / "keys" / "kueche-dot.key").stat().st_mode) == 0o600
    store.save(EsphomeDevice("kueche-dot", "Neu", "Flur", "192.168.0.61"))  # Schlüssel bleibt
    assert store.load()["kueche-dot"].room == "Flur" and store.key("kueche-dot") == KEY
    assert store.remove("kueche-dot") and not store.remove("kueche-dot")
    assert store.load() == {} and store.key("kueche-dot") is None


@pytest.mark.parametrize(
    "device",
    [
        EsphomeDevice("../boese", "", "Küche", "192.168.0.60"),
        EsphomeDevice("dot", "", " ", "192.168.0.60"),
        EsphomeDevice("dot", "", "Küche", "8.8.8.8"),  # Audio verlässt das Haus nicht
        EsphomeDevice("dot", "", "Küche", "dot.example.com"),
        EsphomeDevice("dot", "", "Küche", "192.168.0.60", 0),
    ],
)
def test_store_rejects_bad_devices(tmp_path: Path, device: EsphomeDevice) -> None:
    store = DeviceStore(tmp_path / "esphome.yaml", tmp_path / "keys")
    with pytest.raises(StoreError):
        store.save(device, KEY)
    assert not (tmp_path / "esphome.yaml").exists() and not (tmp_path / "keys").exists()


@pytest.mark.parametrize("key", ["", "kurz", KEY[:-4], base64.b64encode(bytes(32)).decode()])
def test_store_rejects_bad_keys(tmp_path: Path, key: str) -> None:
    with pytest.raises(StoreError):
        DeviceStore(tmp_path / "esphome.yaml", tmp_path / "keys").save(DOT, key)


@pytest.mark.parametrize("text", ["devices: 5", "{kaputt: [", "devices:\n  - {id: dot}", "- a"])
def test_broken_list_is_an_error_and_not_an_empty_list(tmp_path: Path, text: str) -> None:
    path = tmp_path / "esphome.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(StoreError):
        DeviceStore(path, tmp_path / "keys").load()


def test_setup_command_asks_for_the_key_without_showing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)  # type: ignore[call-arg]
    monkeypatch.setattr(setup, "get_settings", lambda: settings)
    monkeypatch.setattr(setup.getpass, "getpass", lambda prompt: KEY)
    setup.main(["kueche-dot", "Küche", "192.168.0.60"])
    out = capsys.readouterr()
    assert "kueche-dot" in out.out and KEY not in out.out + out.err
    assert DeviceStore(settings.esphome_file, settings.esphome_keys_dir).key("kueche-dot") == KEY
    with pytest.raises(SystemExit):
        setup.main(["kueche-dot", "Küche", "8.8.8.8"])


@pytest.mark.parametrize(
    ("values", "url"),
    [
        ({"bind_addr": "192.168.0.10", "host_port": 8090}, "http://192.168.0.10:8090"),
        ({"bind_addr": "127.0.0.1"}, ""),
        ({"audio_base_url": "http://cat.lan/", "bind_addr": "192.168.0.10"}, "http://cat.lan"),
    ],
)
def test_audio_url_comes_from_the_compose_settings(values: dict[str, Any], url: str) -> None:
    assert Settings(_env_file=None, **values).audio_url == url  # type: ignore[call-arg]


# --- Audio ---


async def _read(stream: ReplyStream) -> bytes:
    return b"".join([chunk async for chunk in stream.wav()])


async def test_wav_stream_has_a_valid_header_and_all_samples() -> None:
    stream = ReplyStream(22050)
    stream.write(b"\x05\x00" * 30000)
    stream.close()
    stream.write(b"zu spaet")
    data = await _read(stream)
    assert data[:4] == b"RIFF" and data[8:16] == b"WAVEfmt " and data[36:40] == b"data"
    assert struct.unpack("<HHIIHH", data[20:36]) == (1, 1, 22050, 44100, 2, 16)
    assert data[44:] == b"\x05\x00" * 30000


async def test_short_filler_is_padded_and_long_waits_are_kept_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audio, "PAD_AFTER_S", 0.02)
    monkeypatch.setattr(audio, "KEEPALIVE_S", 0.03)
    stream = ReplyStream(16000)
    chunks = stream.chunks()
    stream.write(b"\x05\x00" * 1600)  # 0,1 s: allein finge das Gerät nicht an zu spielen
    assert len(await anext(chunks)) == 3200
    padding = await anext(chunks)
    assert not any(padding) and len(padding) / 32000 == pytest.approx(0.7, abs=0.01)
    keepalive = await anext(chunks)
    assert not any(keepalive) and len(keepalive) == 640
    stream.close()
    assert [c async for c in chunks] == []


async def test_paced_chunks_resample_and_do_not_run_far_ahead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audio, "API_LEAD_S", 0.1)
    stream = ReplyStream(22050)
    stream.write(b"\x05\x00" * 11025)  # 0,5 s
    stream.close()
    started = time.monotonic()
    pieces = [piece async for piece in paced_chunks(stream)]
    assert time.monotonic() - started > 0.3
    assert all(len(p) <= 1024 for p in pieces)
    assert sum(map(len, pieces)) == pytest.approx(16000, abs=4)


def test_shelf_hands_out_once_and_only_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    shelf, stream = AudioShelf(), ReplyStream(16000)
    token = shelf.put(stream)
    assert len(token) >= 43
    assert shelf.take("falsch") is None and shelf.take(token) is stream
    assert shelf.take(token) is None
    monkeypatch.setattr(audio, "URL_TTL_S", -1.0)
    assert shelf.take(shelf.put(stream)) is None


# --- Verbindung und Gespräch (mit einem nachgebauten Gerät) ---


class FakeDevice:
    """Steht für APIClient und das Gerät dahinter: merkt sich, was Cat schickt."""

    features = VOICE
    connect_error: Exception | None = None
    instances: list["FakeDevice"] = []

    def __init__(self, host: str, port: int, **options: Any) -> None:
        self.host, self.port, self.options = host, port, options
        self.api_version = APIVersion(1, 15)
        self.events: list[tuple[str, dict[str, str]]] = []
        self.audio: list[bytes] = []
        self.commands: list[tuple[Any, ...]] = []
        self.timers: list[tuple[Any, ...]] = []
        self.active = ["okay_nabu"]
        self.closed = False
        FakeDevice.instances.append(self)

    async def connect(self, on_stop: Callable[..., Any], log_errors: bool) -> None:
        if self.connect_error:
            raise self.connect_error
        self.on_stop = on_stop

    async def device_info_and_list_entities(self) -> Any:
        info = DeviceInfo(
            manufacturer="Amazon",
            model="Echo Dot 5",
            project_version="1.0.112",
            voice_assistant_feature_flags=int(self.features),
        )
        entities = [
            SwitchInfo(key=1, name="Mute"),
            NumberInfo(key=2, name="End pause", min_value=0.6, max_value=2.0, step=0.1),
            SelectInfo(key=3, name="Ring", options=["Pulse", "None"]),
            MediaPlayerInfo(key=4, name="Speaker"),
            UpdateInfo(key=5, name="Firmware"),
            ButtonInfo(key=6, name="Restart"),
            ButtonInfo(key=6, name="Find", device_id=9),  # gleicher Schlüssel, andere Abteilung
            LightInfo(key=7, name="Light"),
        ]
        return info, entities, []

    def subscribe_states(self, on_state: Callable[[Any], None]) -> None:
        self.on_state = on_state
        on_state(SwitchState(key=1, state=False))
        on_state(NumberState(key=2, state=0.6))
        on_state(MediaPlayerEntityState(key=4, state=1, volume=0.5))

    def subscribe_voice_assistant(self, **handlers: Any) -> None:
        self.start, self.stop = handlers["handle_start"], handlers["handle_stop"]
        self.hear = handlers["handle_audio"]

    async def get_voice_assistant_configuration(self, timeout: float) -> Any:  # noqa: ASYNC109
        words = [("okay_nabu", "Okay Nabu"), ("hey_jarvis", "Hey Jarvis")]
        return VoiceAssistantConfigurationResponse(
            available_wake_words=[
                VoiceAssistantWakeWord(id=i, wake_word=p, trained_languages=[]) for i, p in words
            ],
            active_wake_words=list(self.active),
            max_active_wake_words=1,
        )

    async def set_voice_assistant_configuration(self, active: list[str]) -> None:
        self.active = active

    def send_voice_assistant_event(self, event: Any, data: dict[str, str]) -> None:
        self.events.append((event.name.removeprefix("VOICE_ASSISTANT_"), data))

    def send_voice_assistant_audio(self, data: bytes) -> None:
        self.audio.append(data)

    async def send_voice_assistant_announcement_await_response(
        self,
        url: str,
        timeout: float,  # noqa: ASYNC109
        text: str,
    ) -> Any:
        self.announced = (url, text)
        return SimpleNamespace(success=True)

    def switch_command(self, *args: Any, **kwargs: Any) -> None:
        self.commands.append(("switch", *args))

    def number_command(self, *args: Any, **kwargs: Any) -> None:
        self.commands.append(("number", *args))

    def button_command(self, key: int, device_id: int = 0) -> None:
        self.commands.append(("button", key, device_id))

    def update_command(self, key: int, command: Any, device_id: int = 0) -> None:
        self.commands.append(("update", key, command.name))

    def media_player_command(self, key: int, **kwargs: Any) -> None:
        self.commands.append(("media", kwargs.get("volume"), kwargs.get("command")))
        self.played = kwargs.get("media_url")

    def select_command(self, key: int, value: str, device_id: int = 0) -> None:
        self.commands.append(("select", key, value))

    def send_voice_assistant_timer_event(self, kind: Any, *args: Any) -> None:
        self.timers.append((kind.name.removeprefix("VOICE_ASSISTANT_TIMER_"), *args))

    def force_disconnect(self) -> None:
        self.closed = True

    # --- Hilfen für die Tests ---

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.events]

    def data(self, name: str) -> dict[str, str]:
        return next(data for event, data in self.events if event == name)

    async def speak(self, blocks: int = 12) -> None:
        """Wake-Word, ein Satz, und das Gerät erkennt das Sprachende selbst."""
        await self.start("", 0, None, "Okay Nabu")
        for _ in range(blocks):
            await self.hear(SPEECH)
        await self.stop(False)


async def until(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5.0
    while not check():
        assert time.monotonic() < deadline, "Zeitüberschreitung"
        await asyncio.sleep(0.01)


class Script:
    """Antwortet nach Drehbuch und merkt sich, aus welchem Raum gefragt wurde."""

    def __init__(self, *parts: str, wait: float = 0.0) -> None:
        self.parts, self.wait = parts, wait
        self.rooms: list[str | None] = []

    async def reply(
        self, history: list[ChatMessage], spoken: bool = False, room: str | None = None
    ) -> AsyncIterator[str]:
        self.rooms.append(room)
        await asyncio.sleep(self.wait)
        for part in self.parts:
            yield part


def _engine(probs: list[float] | None = None) -> VoiceEngine:
    engine = make_engine(FakeStt("Was gibt es zu essen"))
    speech = [1.0] * 12 if probs is None else probs
    engine._vad_factory = lambda: FakeVad(list(speech))  # je Gespräch frisch
    return engine


@pytest.fixture(autouse=True)
def fake_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeDevice, "instances", [])
    monkeypatch.setattr(link, "APIClient", FakeDevice)
    monkeypatch.setattr(link, "RETRY_MIN_S", 0.05)


@pytest.fixture
def esphome_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        password=PASSWORD,  # type: ignore[arg-type]
        session_secret="x" * 32,  # type: ignore[arg-type]
        static_dir=None,
        responder="echo",
        plugins="",
        data_dir=tmp_path,
        audio_base_url="http://192.168.0.10:8090",
        filler=False,
    )


@pytest.fixture
async def hub(esphome_settings: Settings) -> AsyncIterator[Any]:
    app = create_app(esphome_settings)
    app.state.cat.voice = _engine()
    app.state.esphome.store.save(DOT, KEY)
    async with app.router.lifespan_context(app):
        await until(lambda: app.state.esphome.links["kueche-dot"].since is not None)
        yield app.state.esphome


async def test_conversation_events_audio_and_room(hub: Any) -> None:
    script = hub._state.responder = Script("Es ist zwölf Uhr.")
    device = FakeDevice.instances[0]
    assert device.options["noise_psk"] == KEY
    await device.speak()
    await until(lambda: "RUN_END" in device.names)
    assert device.names == [
        "RUN_START",
        "STT_START",
        "STT_VAD_START",
        "STT_VAD_END",
        "STT_END",
        "INTENT_START",
        "TTS_START",
        "TTS_END",
        "INTENT_END",
        "RUN_END",
    ]
    assert device.data("STT_END") == {"text": "Was gibt es zu essen"}
    assert device.data("INTENT_END") == {"continue_conversation": "0"}
    assert script.rooms == ["Küche"]
    url = device.data("TTS_END")["url"]
    assert url.startswith("http://192.168.0.10:8090/api/esphome/audio/") and url.endswith(".wav")
    stream = hub.shelf.take(url.rsplit("/", 1)[1].removesuffix(".wav"))
    assert (await _read(stream))[44:] == b"\x01\x00" * 100 + b"\x02\x00" * 100


async def test_question_keeps_the_microphone_open(hub: Any) -> None:
    hub._state.responder = Script("Welches Licht meinst du?")
    device = FakeDevice.instances[0]
    await device.speak()
    await until(lambda: "RUN_END" in device.names)
    assert device.data("INTENT_END") == {"continue_conversation": "1"}


async def test_timer_rings_on_the_device_and_ends_there(hub: Any) -> None:
    """Der Weg eines Timers durch die echte Verbindung (cat/assistant)."""
    state = hub._state
    state.esphome, clock = hub, state.assistant.clock
    device, link = FakeDevice.instances[0], next(iter(hub.links.values()))
    for info in (
        BinarySensorInfo(key=20, object_id="sounding", name="Sounding"),
        ButtonInfo(key=21, object_id="alarm_stop", name="Alarm stop"),
        SelectInfo(key=22, object_id="noise_layer_1", name="Noise", options=["None", "Rain"]),
    ):
        link._entities[entity_key(info)] = info
    say = state.assistant.intercept
    assert await say("Stell einen Timer auf 5 Minuten", "dot", "Küche") == (
        "Timer läuft, 5 Minuten."
    )
    entry = clock.entries[0]
    assert device.timers == [("STARTED", entry.id, "", 300, 300, True)]
    entry.due = time.time() - 1
    await clock.tick()
    await until(lambda: device.timers[-1] == ("FINISHED", entry.id, "Timer", 0, 0, False))
    device.on_state(BinarySensorState(key=20, state=True))
    assert clock.listing()["ringing"]
    device.on_state(BinarySensorState(key=20, state=False))  # "Stopp" am Gerät
    await until(lambda: not clock.listing()["ringing"])
    entry = await clock.add("timer", "", "Küche", time.time() - 1, total=1)
    await clock.tick()
    await until(lambda: device.timers[-1][1] == entry.id and device.timers[-1][0] == "FINISHED")
    assert await clock.silence()
    assert device.commands[-1] == ("button", 21, 0)
    await say("Lauter", "dot", "Küche")
    assert device.commands[-1] == ("media", 0.6, None)
    await say("Spiel Regengeräusche", "dot", "Küche")
    assert device.commands[-1] == ("select", 22, "Rain")
    link.play_url("http://sender/live.mp3")
    assert device.played == "http://sender/live.mp3"


@pytest.mark.parametrize("windows", [12, 5])  # 5 Fenster sind 0,16 s: ein kurzes "Aus"
async def test_command_for_the_echo_never_reaches_the_model(hub: Any, windows: int) -> None:
    state = hub._state
    state.esphome = hub
    script = state.responder = Script("Damit kann ich nichts anfangen.")
    device = FakeDevice.instances[0]
    for text, command in (
        ("Alexa, leiser.", ("media", 0.4, None)),
        ("Stopp!", ("media", None, MediaPlayerCommand.STOP)),
        ("Pause.", ("media", None, MediaPlayerCommand.PAUSE)),
        ("Aus.", ("media", None, MediaPlayerCommand.STOP)),
    ):
        state.voice = _engine([1.0] * windows)
        state.voice.stt = FakeStt(text)
        device.events.clear()
        await device.speak()
        await until(lambda: "RUN_END" in device.names)
        assert device.commands[-1] == command and "TTS_END" in device.names
    assert not script.rooms


async def test_model_turns_a_free_sentence_into_an_echo_command(hub: Any) -> None:
    state = hub._state
    state.esphome = hub
    registry = ToolRegistry()
    registry.register(state.assistant.echo_tool())
    provider = FakeProvider([TextDelta("E|"), TextDelta("leiser")])
    agent = Agent(provider, registry, lambda: "SYSTEM", hidden_tools=COMPACT_HIDDEN)

    class Local:
        async def reply(self, history: list[ChatMessage], **_: Any) -> AsyncIterator[str]:
            ctx = ToolContext(emit=state.emit, stage=state.stage)
            async for part in agent.run([{"role": "user", "content": history[-1].text}], ctx):
                yield part

    state.responder = Local()
    state.voice = _engine()
    state.voice.stt = FakeStt("Das dröhnt ja in den Ohren.")
    device = FakeDevice.instances[0]
    await device.speak()
    await until(lambda: "RUN_END" in device.names)
    assert device.commands[-1] == ("media", 0.4, None)
    assert state.chat[-1].text == "Okay, Lautstärke 4." and len(provider.calls) == 1


async def test_echo_settings_are_read_and_limited(hub: Any) -> None:
    state = hub._state
    state.esphome = hub
    device, link = FakeDevice.instances[0], next(iter(hub.links.values()))
    bass = NumberInfo(key=30, object_id="bass", name="Bass", min_value=-6, max_value=6, step=1)
    link._entities[entity_key(bass)] = bass
    say = state.assistant.intercept
    assert "nicht" in await say("Mehr Bass", "dot", "Küche")  # Wert noch nicht gemeldet
    device.on_state(NumberState(key=30, state=5.0))
    assert await say("Mehr Bass", "dot", "Küche") == "Okay, Bass 6."
    assert device.commands[-1] == ("number", 30, 6.0)
    assert await say("Mehr Höhen", "dot", "Küche") == "Das kann dieses Gerät nicht."


async def test_silence_ends_quietly(hub: Any) -> None:
    hub._state.voice = _engine(probs=[])
    device = FakeDevice.instances[0]
    await device.speak()
    await until(lambda: "RUN_END" in device.names)
    assert device.names[-2:] == ["ERROR", "RUN_END"]
    assert device.data("ERROR")["code"] == "stt-no-text-recognized"


async def test_voice_models_not_loaded_is_reported(hub: Any) -> None:
    hub._state.voice.ready = False
    device = FakeDevice.instances[0]
    await device.start("", 0, None, "Okay Nabu")
    assert device.names == ["ERROR", "RUN_END"]


async def test_interrupting_stops_the_answer_and_the_next_turn_works(hub: Any) -> None:
    hub._state.responder = Script("darf nie kommen", wait=30)
    device = FakeDevice.instances[0]
    await device.speak()
    await until(lambda: "INTENT_START" in device.names)
    await device.stop(True)
    assert device.names[-1] == "RUN_END"
    device.events.clear()
    hub._state.responder = Script("Gern.")
    await device.speak()
    await until(lambda: "RUN_END" in device.names)
    assert "TTS_END" in device.names and "ERROR" not in device.names


async def test_device_that_cannot_fetch_gets_audio_over_the_connection(
    monkeypatch: pytest.MonkeyPatch, esphome_settings: Settings
) -> None:
    monkeypatch.setattr(FakeDevice, "features", VOICE | VoiceAssistantFeature.SPEAKER)
    app = create_app(esphome_settings)
    app.state.cat.voice = _engine()
    app.state.cat.responder = Script("Gern.")
    app.state.esphome.store.save(DOT, KEY)
    async with app.router.lifespan_context(app):
        await until(lambda: app.state.esphome.links["kueche-dot"].since is not None)
        device = FakeDevice.instances[0]
        await device.speak()
        await until(lambda: "TTS_STREAM_END" in device.names)
        assert "TTS_END" not in device.names and device.audio


async def test_reconnects_after_the_connection_drops(hub: Any) -> None:
    first = FakeDevice.instances[0]
    await first.on_stop(False)
    await until(lambda: len(FakeDevice.instances) == 2 and hub.links["kueche-dot"].since)
    assert first.closed


async def test_wrong_key_is_explained(
    monkeypatch: pytest.MonkeyPatch, esphome_settings: Settings
) -> None:
    monkeypatch.setattr(FakeDevice, "connect_error", InvalidEncryptionKeyAPIError("nein"))
    app = create_app(esphome_settings)
    app.state.esphome.store.save(DOT, KEY)
    async with app.router.lifespan_context(app):
        found = app.state.esphome.links["kueche-dot"]
        await until(lambda: found.error is not None)
        assert "Geräteschlüssel" in found.error and found.since is None


# --- API ---


@pytest.fixture
def api(esphome_settings: Settings) -> Iterator[TestClient]:
    app = create_app(esphome_settings)
    app.state.cat.voice = _engine()
    with TestClient(app) as client:
        yield client


@pytest.fixture
def signed_in(api: TestClient) -> TestClient:
    assert api.post("/api/login", json={"password": PASSWORD}).status_code == 200
    return api


NEW = {"id": "kueche-dot", "name": "Echo Dot", "room": "Küche", "host": "192.168.0.60", "key": KEY}


def _create(client: TestClient) -> dict[str, Any]:
    assert client.post("/api/esphome", json=NEW).status_code == 201
    for _ in range(200):
        device: dict[str, Any] = client.get("/api/esphome").json()["devices"][0]
        if device["connected"]:
            return device
        time.sleep(0.01)
    raise AssertionError("nicht verbunden")


def test_api_needs_a_login(api: TestClient) -> None:
    assert api.get("/api/esphome").status_code == 401
    assert api.post("/api/esphome", json=NEW).status_code == 401
    assert api.get("/api/esphome/audio/geraten.wav").status_code == 404


def test_api_lifecycle_never_reveals_the_key(signed_in: TestClient, tmp_path: Path) -> None:
    device = _create(signed_in)
    assert device["model"] == "Amazon Echo Dot 5" and device["firmware"] == "1.0.112"
    assert device["has_key"] and device["active_wake_words"] == ["okay_nabu"]
    assert signed_in.post("/api/esphome", json=NEW).status_code == 422  # ID vergeben
    changed = signed_in.patch("/api/esphome/kueche-dot", json={"room": "Flur", "key": OTHER_KEY})
    assert changed.json()["room"] == "Flur" and changed.json()["name"] == "Echo Dot"
    bad = signed_in.patch("/api/esphome/kueche-dot", json={"key": "geheim-aber-falsch"})
    assert bad.status_code == 422
    texts = [signed_in.get("/api/esphome").text, changed.text, bad.text]
    texts += [p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.jsonl")]
    assert not any(k in t for t in texts for k in (KEY, OTHER_KEY, "geheim-aber-falsch"))
    assert signed_in.delete("/api/esphome/kueche-dot").json() == {"ok": True}
    assert signed_in.get("/api/esphome").json()["devices"] == []
    assert signed_in.delete("/api/esphome/kueche-dot").status_code == 404


def test_renaming_a_room_moves_its_devices(signed_in: TestClient, tmp_path: Path) -> None:
    _create(signed_in)
    signed_in.post("/api/esphome", json={**NEW, "id": "bad-dot", "room": "Bad"})

    def rename(old: str, new: str) -> int:
        body = {"room": old, "name": new}
        return signed_in.post("/api/admin/rooms/rename", json=body).status_code

    assert rename("Küche", "Kochecke") == 200  # den Raum gibt es nur durch den Echo Dot
    rooms = {d["id"]: d["room"] for d in signed_in.get("/api/esphome").json()["devices"]}
    assert rooms == {"kueche-dot": "Kochecke", "bad-dot": "Bad"}
    store = DeviceStore(tmp_path / "config" / "esphome.yaml", tmp_path / "config" / "esphome-keys")
    assert store.load()["kueche-dot"].room == "Kochecke" and store.key("kueche-dot") == KEY
    assert rename("Küche", "Flur") == 404


def test_api_rejects_foreign_origins(signed_in: TestClient) -> None:
    headers = {"origin": "http://boese.example"}
    assert signed_in.post("/api/esphome", json=NEW, headers=headers).status_code == 403


def test_api_entities_and_wake_words(signed_in: TestClient) -> None:
    _create(signed_in)
    base = "/api/esphome/kueche-dot"
    entities = {e["name"]: e for e in signed_in.get(f"{base}/entities").json()["entities"]}
    assert "Light" not in entities
    assert entities["Mute"]["state"] is False and entities["Speaker"]["volume"] == 0.5
    assert entities["End pause"]["max"] == 2.0 and entities["Ring"]["options"] == ["Pulse", "None"]

    def send(name: str, value: Any) -> int:
        url = f"{base}/entities/{entities[name]['key']}"
        return signed_in.post(url, json={"value": value}).status_code

    for name, value in (("Mute", True), ("End pause", 1.5), ("Speaker", {"volume": 0.3})):
        assert send(name, value) == 200
    assert send("Firmware", "install") == 200 and send("Find", None) == 200
    for name, value in (("Mute", "an"), ("End pause", 9), ("Ring", "Disco"), ("Speaker", {})):
        assert send(name, value) == 422
    device = FakeDevice.instances[0]
    assert device.commands == [
        ("switch", 1, True),
        ("number", 2, 1.5),
        ("media", 0.3, None),
        ("update", 5, "INSTALL"),
        ("button", 6, 9),
    ]
    words = signed_in.put(f"{base}/wake-words", json={"active": ["hey_jarvis"]})
    assert words.json()["active_wake_words"] == ["hey_jarvis"]
    for active in ([], ["gibtsnicht"], ["okay_nabu", "hey_jarvis"]):
        assert signed_in.put(f"{base}/wake-words", json={"active": active}).status_code == 422


def test_api_announcement_is_fetched_once_without_a_login(signed_in: TestClient) -> None:
    _create(signed_in)
    done = signed_in.post(
        "/api/esphome/kueche-dot/announce", json={"text": "Das Essen ist fertig."}
    )
    assert done.json() == {"ok": True}
    url, text = FakeDevice.instances[0].announced
    assert text == "Das Essen ist fertig."
    signed_in.cookies.clear()
    path = url.removeprefix("http://192.168.0.10:8090")
    audio_file = signed_in.get(path)
    assert audio_file.content[44:] == b"\x01\x00" * 100 + b"\x02\x00" * 100
    assert audio_file.headers["cache-control"] == "no-store"
    assert signed_in.get(path).status_code == 404


async def test_music_on_the_echo_stays_loud_when_ducking_is_off(hub: Any) -> None:
    state, link = hub._state, next(iter(hub.links.values()))
    state.esphome, device = hub, FakeDevice.instances[0]
    level = NumberInfo(
        key=31, object_id="media_duck_level", name="Music ducking", min_value=-40, max_value=-3,
        step=1,
    )  # fmt: skip
    link._entities[entity_key(level)] = level
    device.on_state(NumberState(key=31, state=-15))
    assert device.commands == []  # eingeschaltet: Cat rührt den Regler nicht an

    state.music.set_ducking(False)
    device.on_state(NumberState(key=31, state=-3))
    device.on_state(NumberState(key=31, state=0))
    device.on_state(NumberState(key=31, state=-20))  # am Gerät verstellt: bleibt aus
    device.on_state(NumberState(key=31, state=-3))  # hier lehnt das Gerät die 0 ab: kein Dauerlauf
    # Auch nach einem Neustart von Cat weiß es den alten Wert.
    state.music.echo_ducking = EchoDucking(state)
    state.music.duck_changed()  # es bittet einmal neu um die 0 und merkt sich dabei nicht die -3
    state.music.duck_changed()
    state.music.set_ducking(True)
    device.on_state(NumberState(key=31, state=-20))
    state.music.duck_changed()
    assert [c[2] for c in device.commands] == [-3, 0, -3, 0, -3, 0, -20]
