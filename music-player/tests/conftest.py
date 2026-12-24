from types import SimpleNamespace

import pytest
from aiohttp import web

from musicplayer import player as player_module
from musicplayer.airplay import AirPlayError
from musicplayer.player import Player

ROWS = [
    {"id": "1", "kind": "songs", "title": "Bohemian Rhapsody", "artist": "Queen", "top": True},
    {"id": "2", "kind": "songs", "title": "Bohemian Rhapsody", "artist": "Panic!", "top": False},
    {"id": "3", "kind": "artists", "title": "Queen", "artist": "", "top": False},
    {"id": "4", "kind": "songs", "title": "Queen", "artist": "Loco Dice", "top": True},
    {"id": "5", "kind": "albums", "title": "A Night at the Opera", "artist": "Queen", "top": False},
    {"id": "6", "kind": "playlists", "title": "Reine Entspannung", "artist": "", "top": False},
]
MINE = [{"id": "p.1", "kind": "playlists", "title": "Sport", "artist": "", "library": True}]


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
        self.signed_in = True
        self.running, self.state, self.asked = False, "none", []

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = False

    async def ask(self, command, **args):
        self.asked.append((command, args))
        if command == "search":
            return {"results": ROWS, "library": MINE}
        if command == "playlists":
            return {"results": [MINE[0] | {"id": "p.2", "title": "Zug"}, *MINE]}
        if command == "play" or args.get("action") == "play":
            self.state = "playing"
        if args.get("action") in ("pause", "stop"):
            self.state = "paused"
        return {"ready": True, "signed_in": self.signed_in, "state": self.state, "title": "Lied"}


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
