import logging
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from catmusic import player as player_module
from catmusic.airplay import AirPlayError, alac_frame
from catmusic.audio import FRAME, RATE, LivePcm
from catmusic.browser import key_events
from catmusic.player import Output, Player, PlayerError
from catmusic.server import build_app, shared_token

YAMAHA = Output.parse({"kind": "airplay", "host": "127.0.0.1:18080", "max_volume": 60})


class FakeAirPlay:
    def __init__(self, works: str = "1") -> None:
        self.works, self.tried, self.shown, self.volumes = works, [], [], []
        self.connected, self.error, self.host = False, None, ""

    async def start(self, host, pcm, mode="1", volume=30.0):
        self.tried.append(mode)
        if mode != self.works:
            raise AirPlayError("geht nicht")
        self.connected, self.host = True, host

    async def stop(self):
        self.connected = False

    async def show(self, *row):
        self.shown.append(row)

    async def set_volume(self, percent):
        self.volumes.append(percent)


class FakeBrowser:
    def __init__(self) -> None:
        self.running, self.state, self.asked = False, "none", []

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = False

    async def ask(self, command, **args):
        self.asked.append((command, args))
        if command == "play" or args.get("action") == "play":
            self.state = "playing"
        if args.get("action") in ("pause", "stop"):
            self.state = "paused"
        return {"ready": True, "signed_in": True, "state": self.state, "title": "Lied"}


class Quiet:
    running = playing = False

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = self.playing = False


class FakeRadio(Quiet):
    url = title = ""

    async def play(self, url, title):
        self.url, self.title, self.playing = url, title, True


@pytest.fixture
async def amp():
    """Nachgebaute MusicCast-Anlage (nur die benutzten Aufrufe)."""
    state = SimpleNamespace(power="on", volume=62, input="airplay", sent=[])
    app = web.Application()

    async def status(_):
        return web.json_response(
            {"response_code": 0, "power": state.power, "input": state.input, "mute": False,
             "volume": state.volume, "max_volume": 161}
        )  # fmt: skip

    async def volume(request):
        state.volume = int(request.query["volume"])
        state.sent.append(state.volume)
        return web.json_response({"response_code": 0})

    async def power(request):
        state.power = request.query["power"]
        return web.json_response({"response_code": 0})

    base = "/YamahaExtendedControl/v1/main/"
    app.router.add_get(base + "getStatus", status)
    app.router.add_get(base + "setVolume", volume)
    app.router.add_get(base + "setPower", power)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 18080).start()
    yield state
    await runner.cleanup()


@pytest.fixture
async def player(tmp_path, monkeypatch):
    monkeypatch.setattr(player_module, "SETTLE_S", 0)
    monkeypatch.setattr(player_module, "WATCH_S", 3600)
    player = Player(tmp_path, tmp_path / "run", (0, 0))
    player.browser, player.airplay = FakeBrowser(), FakeAirPlay()
    player.pulse, player.radio = Quiet(), FakeRadio()
    player.tap.start = player.tap.stop = Quiet().start
    await player.start()
    yield player
    await player.stop()


async def test_keeps_the_amplifier_volume_and_respects_the_limit(player, amp):
    status = await player.play("songs", "1", False, YAMAHA)
    assert amp.sent == [62]  # AirPlay darf die Anlage nicht umstellen
    assert status["connected"] and status["volume"] == pytest.approx(38.5, abs=0.1)
    assert await player.set_volume(95) == 60
    assert amp.sent[-1] == round(161 * 0.6)


async def test_quiet_start_when_the_amplifier_was_off(player, amp):
    amp.power, amp.volume = "standby", 150
    await player.play("songs", "1", False, YAMAHA)
    assert amp.power == "on" and amp.volume == round(161 * 0.25)


async def test_loud_amplifier_is_turned_down_to_the_limit(player, amp):
    amp.volume = 150
    await player.play("songs", "1", False, YAMAHA)
    assert amp.volume == round(161 * 0.6)


async def test_finds_and_remembers_the_airplay_way(player, amp):
    player.airplay.works = "2"
    await player.play("songs", "1", False, YAMAHA)
    assert player.airplay.tried == ["1", "1auth", "2"]
    await player.control("stop")
    await player.play("songs", "1", False, YAMAHA)
    assert player.airplay.tried[3:] == ["2"]
    player.airplay.works = "nie"
    await player.control("stop")
    with pytest.raises(PlayerError):
        await player.play("songs", "1", False, YAMAHA)
    assert not player.playing or player.browser.asked[-1][1].get("action") == "stop"


async def test_ducks_while_someone_talks(player, amp):
    await player.play("songs", "1", False, YAMAHA)
    await player.duck(True)
    await player.duck(True)
    assert amp.volume == round(62 * 0.35)
    await player.duck(False)
    assert amp.volume == 62
    await player.duck(True)
    await player.set_volume(30)  # "Leiser" im Gespräch gilt, nicht der Wert von vorher
    await player.duck(False)
    assert amp.volume == round(161 * 0.3)


async def test_gives_way_when_the_amplifier_is_used_for_something_else(player, amp):
    await player.play("songs", "1", False, YAMAHA)
    amp.input = "hdmi1"
    await player._tick()
    assert player.playing
    await player._tick()
    assert not player.playing and not player.airplay.connected and amp.sent == [62]


async def test_lost_connection_stops_the_music_and_says_so(player, amp):
    await player.play("songs", "1", False, YAMAHA)
    player.airplay.connected, player.airplay.error = False, "abgebrochen"
    await player._tick()
    assert not player.playing and player.status()["error"] == "abgebrochen"


async def test_plain_airplay_box_without_musiccast(player):
    out = Output.parse({"kind": "airplay", "host": "127.0.0.1:1", "start_volume": 20})
    status = await player.play("songs", "1", False, out)
    assert status["volume"] == 20
    await player.set_volume(40)
    assert player.airplay.volumes == [40]


async def test_radio_and_music_take_turns(player):
    await player.play("songs", "1", False, Output())
    status = await player.play_url("https://sender/x.mp3", "Sender", Output())
    assert status["title"] == "Sender" and player.browser.state == "paused"
    assert (await player.control("pause"))["playing"] is False
    assert (await player.control("play"))["title"] == "Sender"
    with pytest.raises(PlayerError):
        await player.control("next")
    status = await player.play("songs", "1", False, Output())
    assert status["title"] == "Lied" and not player.radio.playing


async def test_browser_closes_when_idle_but_not_during_sign_in(player, monkeypatch):
    monkeypatch.setattr(player_module, "BROWSER_IDLE_S", -1)
    await player.login_open()
    await player._tick()
    assert player.browser.running
    player.login_close()
    await player._tick()
    assert not player.browser.running


def test_live_buffer_never_blocks():
    pcm = LivePcm(start_s=0.01, limit_s=0.1)
    assert pcm.read(8) == bytes(8)
    data = b"\1\2\3\4" * (RATE // 50)
    pcm.feed(data)
    assert pcm.read(len(data) + 40) == data + bytes(40)
    for _ in range(50):
        pcm.feed(data)
    assert pcm._size <= int(0.1 * RATE) * FRAME


def test_keys():
    assert [e["type"] for e in key_events("Enter")] == ["keyDown", "keyUp"]
    assert key_events("a")[0]["text"] == "a"
    assert key_events("F12") == []


def test_output_rejects_nonsense():
    for raw in ({}, {"kind": "airplay"}, {"kind": "airplay", "host": "x", "mode": "9"}):
        with pytest.raises(PlayerError):
            Output.parse(raw)


async def test_http_interface(player, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    token = shared_token(tmp_path / "api.token")
    assert token == shared_token(tmp_path / "api.token") and len(token) > 30
    typed = []

    async def remember(text):
        typed.append(text)

    player.browser.type = remember
    async with TestClient(TestServer(build_app(player, token))) as client:
        assert (await client.get("/health")).status == 200
        assert (await client.get("/status")).status == 401
        client.session.headers["X-Cat-Token"] = token
        assert (await client.get("/status")).status == 200
        good = {"kind": "songs", "id": "1", "output": {"kind": "stream"}}
        assert (await client.post("/play", json=good)).status == 200
        for bad in (good | {"kind": "x"}, good | {"id": "1/../2"}, {"kind": "songs"}, []):
            assert (await client.post("/play", json=bad)).status == 422
        assert (await client.post("/control", json={"action": "format"})).status == 422
        secret = {"type": "text", "text": "geheim123"}
        closed = await client.post("/login/input", json=secret)
        assert closed.status == 409
        await client.post("/login/open")
        assert (await client.post("/login/input", json=secret)).status == 200
    assert typed == ["geheim123"] and "geheim123" not in caplog.text


def test_alac_frame_holds_the_samples_bit_by_bit():
    pcm = bytes(range(256)) * 5 + bytes(128)  # 352 Werte je Kanal
    bits = "".join(f"{b:08b}" for b in alac_frame(pcm))
    assert bits[:23] == "001" + "0" * 19 + "1"
    assert int(bits[23 : 23 + len(pcm) * 8], 2).to_bytes(len(pcm)) == pcm
    assert bits[23 + len(pcm) * 8 :].startswith("111")
