"""Musik (cat/music): Wünsche verstehen, Treffer wählen, richtiger Lautsprecher, openHAB, Anmeldung.
Der Player-Container ist nachgestellt."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from cat.assistant.radio import Radio
from cat.assistant.words import flat
from cat.config import Settings
from cat.main import create_app
from cat.music import service as service_module
from cat.music import talk as talk_module
from cat.music.pick import pick
from cat.music.service import MusicService
from cat.music.store import MusicStore, parse_config
from cat.music.talk import MusicTalk
from cat.music.words import Wish, asks_now, parse_wish
from cat.state import AppState
from tests.test_assistant import FakeDevice

YAMAHA = {"name": "Yamaha", "host": "192.168.1.31", "room": "Wohnzimmer", "max_volume": 50}
ROWS = [
    {"id": "1", "kind": "songs", "title": "Bohemian Rhapsody", "artist": "Queen", "top": True},
    {"id": "2", "kind": "songs", "title": "Bohemian Rhapsody", "artist": "Panic!", "top": False},
    {"id": "3", "kind": "artists", "title": "Queen", "artist": "", "top": False},
    {"id": "4", "kind": "songs", "title": "Queen", "artist": "Loco Dice", "top": True},
    {"id": "5", "kind": "albums", "title": "A Night at the Opera", "artist": "Queen", "top": False},
    {"id": "6", "kind": "playlists", "title": "Reine Entspannung", "artist": "", "top": False},
]
MINE = [{"id": "p.1", "kind": "playlists", "title": "Sport", "artist": "", "library": True}]


@pytest.mark.parametrize(
    ("text", "wish"),
    [
        ("Spiel Musik", Wish()),
        ("Mach Musik an", Wish()),
        ("Spiel irgendwas auf der Anlage", Wish(place="anlage")),
        (
            "Spiele Bohemian Rhapsody von Queen auf dem Yamaha",
            Wish("Bohemian Rhapsody", artist="Queen", place="yamaha"),
        ),
        ("Spiel etwas von Die Ärzte", Wish("Die Ärzte", "artists")),
        ("Spiel was von den Ärzten", Wish("Ärzten", "artists")),
        ("Spiel mir das Lied Yesterday von den Beatles", Wish("Yesterday", "songs", "Beatles")),
        (
            "Spiel meine Playlist Sport gemischt in der Küche",
            Wish("Sport", "playlists", mine=True, shuffle=True, place="kuche"),
        ),
        ("Spiel meine Musik", Wish(mine=True, shuffle=True)),
        ("Spiel entspannte Musik", Wish("entspannte", "playlists")),
        ("Ich möchte Adele hören", Wish("Adele")),
        ("Spiel Haus am See von Peter Fox", Wish("Haus am See", artist="Peter Fox")),
        ("Spiel ein Quiz", None),
        ("Spiel mit mir", None),
        ("Spiel weiter", None),
        ("Spiel Regengeräusche", None),
        ("Mach das Licht an", None),
        ("Leg dich auf die Lauer", None),
    ],
)
def test_wishes(text: str, wish: Wish | None) -> None:
    assert parse_wish(text, ["Yamaha", "Wohnzimmer", "Küche"]) == wish


def test_asks_what_is_playing() -> None:
    assert asks_now(flat("Was läuft da gerade")) and asks_now(flat("Wie heißt das Lied"))
    assert not asks_now(flat("Was läuft im Fernsehen"))


@pytest.mark.parametrize(
    ("wish", "found"),
    [
        (Wish("Bohemian Rhapsody", artist="Queen"), "1"),
        (Wish("Bohemian Rhapsody", artist="Panic"), "2"),
        (Wish("Queen"), "3"),
        (Wish("Queen", "songs"), "4"),
        (Wish("Queen", "artists"), "3"),
        (Wish("Night at the Opera", "albums"), "5"),
        (Wish("Sport"), "p.1"),
        (Wish("Sport", "playlists", mine=True), "p.1"),
        (Wish("Kochen", "playlists", mine=True), None),
        (Wish("entspannte", "playlists"), "6"),
    ],
)
def test_picks_what_was_meant(wish: Wish, found: str | None) -> None:
    row = pick(wish, ROWS, MINE)
    assert (row["id"] if row else None) == found


class FakePlayer:
    """Der Container `music`: merkt sich Aufrufe und verhält sich wie eine laufende Anlage."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.status: dict[str, Any] = {"playing": False, "title": "", "volume": None}
        self.refuse = ""
        self.wait: asyncio.Event | None = None

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else dict(request.url.params)
        path = request.url.path
        assert len(request.headers["X-Cat-Token"]) > 30
        if path != "/status":
            self.calls.append((path, body))
        if self.refuse and path in ("/play", "/play-url"):
            return httpx.Response(409, json={"error": self.refuse})
        if path == "/search":
            return httpx.Response(200, json={"results": ROWS, "library": MINE})
        if path in ("/play", "/play-url"):
            if self.wait:
                await self.wait.wait()
            title = body.get("title") or "Bohemian Rhapsody"
            self.status = {
                "playing": True, "title": title, "artist": "Queen", "output": body["output"],
                "volume": 30.0 if body["output"]["kind"] == "airplay" else None,
            }  # fmt: skip
        if path == "/control":
            self.status["playing"] = body["action"] not in ("pause", "stop")
        if path == "/volume":
            self.status["volume"] = min(50.0, body["volume"])
            return httpx.Response(200, json={"volume": self.status["volume"]})
        if path == "/login/picture":
            return httpx.Response(200, content=b"\xff\xd8bild")
        return httpx.Response(200, json=self.status)

    def did(self, path: str) -> list[Any]:
        return [body for p, body in self.calls if p == path]


class Home:
    def __init__(self, settings: Settings) -> None:
        self.player = FakePlayer()
        self.state = AppState(settings)
        self.music = self.state.music = MusicService(self.state, httpx.MockTransport(self.player))
        house = self.state.assistant.house
        talk = MusicTalk(self.music)
        house.music = talk
        house.echo._music = talk
        self.links: dict[str, Any] = {}
        self.state.esphome = type("Hub", (), {"links": self.links})()  # type: ignore[assignment]

    def echo(self, room: str) -> FakeDevice:
        device = self.links[room] = FakeDevice(f"echo-{room}", room)
        return device

    def setup(self, default: str = "yamaha", rooms: dict[str, str] | None = None) -> None:
        raw = {"amps": [YAMAHA], "default": default, "rooms": rooms or {}}
        self.music.store.config = parse_config(raw)

    async def say(self, text: str, room: str | None = "Wohnzimmer") -> str | None:
        assistant = self.state.assistant
        reply = await assistant.volume(text, "chat", room)
        reply = reply or await assistant.intercept(text, "chat", room)
        await asyncio.gather(*self.state.tasks)
        return reply


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        password="test-passwort",  # type: ignore[arg-type]
        responder="echo",
        plugins="",
        data_dir=tmp_path,
        music_url="http://music:8098",
        audio_base_url="http://192.168.0.10:8090",
    )


@pytest.fixture
async def home(settings: Settings) -> AsyncIterator[Home]:
    home = Home(settings)
    yield home
    await home.music.stop()
    await home.state.assistant.stop()


async def test_music_goes_to_the_amplifier_and_the_echo_only_talks(home: Home) -> None:
    home.setup()
    echo = home.echo("Wohnzimmer")
    assert await home.say("Spiel Bohemian Rhapsody von Queen") == (
        "Okay, Bohemian Rhapsody von Queen."
    )
    (body,) = home.player.did("/play")
    assert (body["kind"], body["id"]) == ("songs", "1")
    assert body["output"]["host"] == "192.168.1.31" and body["output"]["max_volume"] == 50
    assert echo.calls == []
    assert await home.say("Was läuft gerade?") == "Das ist Bohemian Rhapsody von Queen."

    assert await home.say("Lauter") == "Okay, Yamaha auf 34 Prozent."
    assert await home.say("Lautstärke 90 Prozent") == (
        "Mehr als 50 Prozent sind für Yamaha nicht erlaubt."
    )
    assert await home.say("Nächstes Lied") == "Okay."
    assert await home.say("Stopp") == "Okay."
    assert await home.say("Weiter") == "Okay."
    actions = [b["action"] for b in home.player.did("/control")]
    assert actions == ["next", "pause", "play"] and echo.calls == []

    # Die Stimme des Echos bleibt getrennt einstellbar.
    assert await home.say("Echo leiser") == "Okay, Lautstärke 4."
    assert echo.did("set_volume") == [(0.4,)]
    # Ist die Musik aus, meint "Lauter" wieder den Echo.
    await home.say("Pause")
    await home.say("Lauter")
    assert len(echo.did("set_volume")) == 2


async def test_music_on_the_echo_itself(home: Home) -> None:
    home.setup(default="echo")
    echo = home.echo("Wohnzimmer")
    assert await home.say("Spiel Queen") == "Okay, Queen."
    assert home.player.did("/play")[0]["output"] == {"kind": "stream"}
    ((url,),) = echo.did("play_url")
    token = url.removeprefix("http://192.168.0.10:8090/api/music/stream/").removesuffix(".mp3")
    assert home.music.stream(token) is not None and home.music.stream("falsch") is None
    await home.say("Leiser")
    assert echo.did("set_volume") == [(0.4,)] and not home.player.did("/volume")
    await home.say("Pause")
    assert echo.did("media") == [("stop",)] and home.music.stream(token) is None
    await home.say("Weiter")
    assert len(echo.did("play_url")) == 2


async def test_room_setting_and_spoken_place_beat_the_default(home: Home) -> None:
    home.setup(rooms={"Küche": "echo"})
    home.echo("Wohnzimmer")
    kitchen = home.echo("Küche")
    await home.say("Spiel Musik", room="Küche")
    assert home.player.did("/play")[-1]["kind"] == "personal" and kitchen.did("play_url")
    assert await home.say("Spiel Queen auf dem Yamaha", room="Küche") == (
        "Okay, Queen, über Yamaha."
    )
    assert kitchen.did("media") == [("stop",)]  # umgezogen, nicht doppelt
    await home.say("Spiel Queen auf dem Echo", room="Wohnzimmer")
    assert home.player.did("/play")[-1]["output"] == {"kind": "stream"}
    await home.say("Spiel Queen in der Küche", room="Wohnzimmer")
    assert len(kitchen.did("play_url")) == 2


async def test_problems_are_said_in_plain_words(home: Home) -> None:
    home.setup()
    home.player.refuse = "Du bist noch nicht angemeldet."
    assert await home.say("Spiel Queen") == "Du bist noch nicht angemeldet."
    assert await home.say("Spiel meine Playlist Kochen") == (
        "„Kochen“ finde ich in deiner Mediathek nicht."
    )
    assert not home.music.playing


async def test_slow_first_start_answers_early_and_reports_failure(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    home.setup()
    echo = home.echo("Wohnzimmer")
    monkeypatch.setattr(talk_module, "PATIENCE_S", 0.02)
    home.player.wait = asyncio.Event()
    asyncio.get_running_loop().call_later(0.1, home.player.wait.set)
    assert await home.say("Spiel Queen") == "Einen Moment, ich starte Apple Music."
    assert home.music.playing and echo.said == []


async def test_radio_uses_the_same_speaker(home: Home, tmp_path: Path) -> None:
    home.setup()
    echo = home.echo("Wohnzimmer")
    path = tmp_path / "radio.yaml"
    path.write_text("Bremen: https://sender/live.mp3\n", encoding="utf-8")
    home.state.assistant.house.radio = Radio(path, "http://suche", httpx.AsyncClient())
    assert await home.say("Spiel Radio Bremen") == "Okay, Bremen."
    assert home.player.did("/play-url")[0]["url"] == "https://sender/live.mp3"
    assert not echo.did("play_url")
    home.setup(default="echo")
    await home.say("Spiel Radio Bremen")
    assert echo.did("play_url") == [("https://sender/live.mp3",)]


async def test_quieter_while_someone_talks(home: Home) -> None:
    home.setup()
    home.music.talking(True)  # ohne Musik passiert nichts
    home.echo("Wohnzimmer")
    await home.say("Spiel Queen")
    home.music.talking(True)
    home.music.talking(False, 0.02)
    await asyncio.sleep(0.06)
    assert home.player.did("/duck") == [{"on": True}, {"on": False}]


async def test_music_survives_a_restart_of_cat(home: Home) -> None:
    home.setup()
    home.player.status = {"playing": True, "title": "X", "output": {"host": "192.168.1.31"}}
    home.music.start()
    await asyncio.sleep(0.05)
    assert home.music.on_amp and home.state.widgets["music"].data["place"] == "Yamaha"


async def test_skill_check_never_plays(home: Home) -> None:
    home.setup()
    assert await home.state.assistant.check("Spiel Queen auf dem Yamaha") is None
    assert home.player.calls == []


async def test_without_music_nothing_changes(tmp_path: Path) -> None:
    state = AppState(Settings(_env_file=None, data_dir=tmp_path))  # type: ignore[call-arg]
    assert await state.assistant.intercept("Spiel Queen", "chat", None) is None
    await state.assistant.stop()


def test_config_is_checked(tmp_path: Path) -> None:
    config = parse_config({"amps": [YAMAHA], "default": "yamaha"})
    assert config.amps[0].id == "yamaha"
    for bad in (
        {"amps": [YAMAHA | {"host": "http://x/"}]},
        {"amps": [YAMAHA, YAMAHA]},
        {"amps": [YAMAHA | {"start_volume": 60}]},
        {"default": "gibtsnicht"},
        {"amps": [YAMAHA], "rooms": {"Küche": "x"}},
    ):
        with pytest.raises(ValueError):
            parse_config(bad)
    path = tmp_path / "music.json"
    MusicStore(path).save(config)
    assert MusicStore(path).config == config
    path.write_text("kaputt", encoding="utf-8")
    assert MusicStore(path).error


# --- HTTP ---


@pytest.fixture
def web(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, FakePlayer]]:
    player = FakePlayer()
    real = service_module.PlayerClient
    monkeypatch.setattr(
        service_module,
        "PlayerClient",
        lambda url, file, _: real(url, file, httpx.MockTransport(player)),
    )
    with TestClient(create_app(settings), base_url="https://cat.test") as client:
        yield client, player


def test_api_needs_a_login_and_a_secure_connection(web: tuple[TestClient, FakePlayer]) -> None:
    client, player = web
    for path in ("", "/login/picture", "/openhab-files", "/openhab/player"):
        assert client.get(f"/api/music{path}").status_code == 401
    assert client.get("/api/music/stream/x.mp3").status_code == 404
    client.post("/api/login", json={"password": "test-passwort"})
    assert client.get("/api/music").json()["secure"] is True
    assert client.get("/api/music/login/picture").content == b"\xff\xd8bild"
    cookies = {"cookie": "; ".join(f"{k}={v}" for k, v in client.cookies.items())}
    plain = client.get("http://cat.test/api/music/login/picture", headers=cookies)
    assert plain.status_code == 403


def test_password_is_passed_on_but_never_recorded(
    web: tuple[TestClient, FakePlayer], settings: Settings
) -> None:
    client, player = web
    client.post("/api/login", json={"password": "test-passwort"})
    client.post("/api/music/login/open")
    sent = client.post("/api/music/login/input", json={"type": "text", "text": "geheim123"})
    assert sent.status_code == 200
    assert player.did("/login/input")[0]["text"] == "geheim123"
    assert "geheim123" not in settings.audit_file.read_text(encoding="utf-8")


def test_openhab_reads_and_controls(web: tuple[TestClient, FakePlayer]) -> None:
    client, player = web
    client.post("/api/login", json={"password": "test-passwort"})
    raw = {"amps": [YAMAHA], "default": "yamaha", "rooms": {}}
    assert client.put("/api/music/config", json=raw).status_code == 200
    bad = client.put("/api/music/config", json={"amps": [YAMAHA | {"host": "?"}]})
    assert bad.status_code == 422 and "Yamaha" in bad.json()["detail"]
    files = client.get("/api/music/openhab-files").json()
    token = files["things"].split("Bearer ")[1].split('"')[0]
    assert "http://192.168.0.10:8090/api/music/openhab" in files["things"]
    assert 'options="echo=Echo, yamaha=Yamaha"' in files["items"]
    client.cookies.clear()

    base, headers = "/api/music/openhab", {"Authorization": f"Bearer {token}"}

    def send(path: str) -> int:
        return client.post(base + path, headers=headers).status_code

    assert client.post(base + "/player?value=PLAY").status_code == 401
    assert send("/wish?value=Queen") == 200
    assert client.get(base + "/player", headers=headers).text == "PLAY"
    assert client.get(base + "/title", headers=headers).text == "Bohemian Rhapsody"
    assert client.get(base + "/output", headers=headers).text == "Yamaha"
    assert send("/volume?value=20") == 200 and send("/volume?value=INCREASE") == 200
    assert client.get(base + "/volume", headers=headers).text == "24"
    assert send("/player?value=NEXT") == 200 and send("/player?value=FORMAT") == 422
    assert send("/volume?value=laut") == 422
    assert client.get(base + "/x", headers=headers).status_code == 404
