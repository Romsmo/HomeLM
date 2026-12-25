"""Musik (cat/music): Wünsche verstehen, richtiger Lautsprecher, Fernsteuern. Der Musik-Player ist
nachgestellt."""

import asyncio
import json
from collections.abc import AsyncIterator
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
from cat.music.client import PlayerClient
from cat.music.service import MusicService
from cat.music.talk import MusicTalk
from cat.music.words import Wish, asks_now, parse_ducking, parse_search, parse_wish
from cat.settings_store import SettingsStore
from cat.state import AppState
from tests.test_assistant import FakeDevice

YAMAHA = {"id": "yamaha", "name": "Yamaha", "room": "Wohnzimmer"}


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


FOUND = [
    {"kind": "songs", "id": "1", "title": "Innuendo", "artist": "Queen"},
    {"kind": "albums", "id": "2", "title": "Innuendo", "artist": "Queen"},
    {"kind": "playlists", "id": "p.3", "title": "Queen Essentials", "artist": "Apple Music"},
]
MINE = [{"kind": "playlists", "id": f"p.{t}", "title": t, "artist": ""} for t in ("Sport", "Zug")]


class FakePlayer:
    """Der Musik-Player: merkt sich Aufrufe und verhält sich wie der echte."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.status: dict[str, Any] = {
            "playing": False, "title": "", "volume": None, "output": "echo", "place": "",
            "stream": "", "default": "yamaha", "outputs": [YAMAHA],
        }  # fmt: skip
        self.starts = 0
        self.refuse = ""
        self.wait: asyncio.Event | None = None

    def play(self, title: str = "Bohemian Rhapsody", output: str = "") -> None:
        """Auch jemand anders kann starten: seine eigene Seite oder openHAB."""
        output = output or self.status["output"]
        self.starts += 1
        self.status |= {
            "playing": True, "title": title, "artist": "Queen", "output": output,
            "place": "Yamaha" if output != "echo" else "Echo",
            "volume": 30.0 if output != "echo" else None,
            "stream": f"/stream/{self.starts}.mp3" if output == "echo" else "",
        }  # fmt: skip

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        path = request.url.path.removeprefix("/api/")
        if path.startswith("/stream/"):
            return httpx.Response(200, content=b"ton")
        if path != "status":
            self.calls.append((path, body))
        if self.refuse and path in ("wish", "play-url"):
            return httpx.Response(409, json={"error": self.refuse})
        if path in ("search", "playlists"):
            return httpx.Response(200, json={"rows": FOUND if path == "search" else MINE})
        extra = {}
        if path == "play":
            self.play(next(r["title"] for r in FOUND if r["id"] == body["id"]), body["output"])
        if path in ("wish", "play-url"):
            if self.wait:
                await self.wait.wait()
            self.play(body.get("title") or "Bohemian Rhapsody", body["output"])
            extra = {"label": body.get("term", "")}
        if path == "control":
            if body["action"] == "pause":
                self.status |= {"playing": False, "stream": ""}
            elif body["action"] == "play":
                self.play()
        if path == "volume":
            self.status["volume"] = min(50.0, body["volume"])
            return httpx.Response(200, json={"volume": self.status["volume"]})
        return httpx.Response(200, json=self.status | extra)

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
        music_url="http://musik-player:8098",
        audio_base_url="http://192.168.0.10:8090",
    )


@pytest.fixture
async def home(settings: Settings) -> AsyncIterator[Home]:
    home = Home(settings)
    yield home
    await home.music.stop()
    await home.state.assistant.stop()


async def test_music_goes_to_the_amplifier_and_the_echo_only_talks(home: Home) -> None:
    echo = home.echo("Wohnzimmer")
    assert await home.say("Spiel Bohemian Rhapsody von Queen") == "Okay, Bohemian Rhapsody."
    (body,) = home.player.did("wish")
    assert body == {
        "term": "Bohemian Rhapsody", "kind": None, "artist": "Queen", "mine": False,
        "shuffle": False, "output": "yamaha",
    }  # fmt: skip
    assert echo.calls == []
    assert await home.say("Was läuft gerade?") == "Das ist Bohemian Rhapsody von Queen."

    assert await home.say("Lauter") == "Okay, Yamaha auf 34 Prozent."
    assert await home.say("Lautstärke 90 Prozent") == (
        "Mehr als 50 Prozent sind für Yamaha nicht erlaubt."
    )
    assert await home.say("Nächstes Lied") == "Okay."
    assert await home.say("Stopp") == "Okay."
    assert await home.say("Weiter") == "Okay."
    actions = [b["action"] for b in home.player.did("control")]
    assert actions == ["next", "pause", "play"] and echo.calls == []

    # Die Stimme des Echos bleibt getrennt einstellbar.
    assert await home.say("Echo leiser") == "Okay, Lautstärke 4."
    assert echo.did("set_volume") == [(0.4,)]
    # Ist die Musik aus, meint "Lauter" wieder den Echo.
    await home.say("Pause")
    await home.say("Lauter")
    assert len(echo.did("set_volume")) == 2


async def test_music_on_the_echo_itself(home: Home) -> None:
    home.player.status["default"] = "echo"
    echo = home.echo("Wohnzimmer")
    assert await home.say("Spiel Queen") == "Okay, Queen."
    assert home.player.did("wish")[0]["output"] == "echo"
    assert echo.did("play_url") == [("http://192.168.0.10:8090/api/music/stream/1.mp3",)]
    assert home.music.serves("1") and not home.music.serves("2")
    await home.say("Leiser")
    assert echo.did("set_volume") == [(0.4,)] and not home.player.did("volume")
    await home.say("Pause")
    assert echo.did("media") == [("stop",)]
    await home.say("Weiter")
    assert echo.did("play_url")[1:] == [("http://192.168.0.10:8090/api/music/stream/2.mp3",)]


async def test_echo_follows_what_others_start_in_the_player(home: Home) -> None:
    echo = home.echo("Wohnzimmer")
    home.player.play(output="echo")
    await home.music.refresh()
    await home.music.refresh()
    assert echo.did("play_url") == [("http://192.168.0.10:8090/api/music/stream/1.mp3",)]
    home.player.play(output="yamaha")
    await home.music.refresh()
    assert echo.did("media") == [("stop",)] and home.music.place == "Yamaha"


async def test_an_older_answer_does_not_undo_a_command(home: Home) -> None:
    home.echo("Wohnzimmer")
    old = dict(home.player.status)
    slow = asyncio.Event()

    async def late() -> dict[str, Any]:
        await slow.wait()
        return old

    await home.music.refresh()
    home.music.client.status = late  # type: ignore[method-assign]
    poll = asyncio.create_task(home.music.refresh())
    await asyncio.sleep(0)
    await home.say("Spiel Queen")
    slow.set()
    await poll
    assert home.music.playing


async def test_spoken_place_beats_the_default(home: Home) -> None:
    home.echo("Wohnzimmer")
    kitchen = home.echo("Küche")
    await home.say("Spiel Musik auf dem Echo", room="Küche")
    assert home.player.did("wish")[-1]["term"] == "" and kitchen.did("play_url")
    assert await home.say("Spiel Queen auf dem Yamaha", room="Küche") == (
        "Okay, Queen, über Yamaha."
    )
    assert kitchen.did("media") == [("stop",)]  # umgezogen, nicht doppelt
    await home.say("Spiel Queen auf dem Echo", room="Wohnzimmer")
    assert home.player.did("wish")[-1]["output"] == "echo"
    await home.say("Spiel Queen in der Küche", room="Wohnzimmer")
    assert len(kitchen.did("play_url")) == 2
    assert home.links["Wohnzimmer"].did("media") == [("stop",)]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Such Lieder von Queen", ("Queen", "songs")),
        ("Suche nach Queen bei Apple Music", ("Queen", None)),
        ("Such mir die Playlist Reine Entspannung", ("Reine Entspannung", "playlists")),
        ("Finde Musik zum Kochen", ("Kochen", None)),
        ("Such das Album Thriller", ("Thriller", "albums")),
        ("Such im Internet nach Rezepten", None),
        ("Such mir ein Rezept für Lasagne", None),
        ("Finde heraus, wer Queen ist", None),
    ],
)
def test_parse_search(text: str, found: Any) -> None:
    assert parse_search(text) == found


async def test_search_reads_hits_and_plays_the_chosen_one(home: Home) -> None:
    assert await home.say("Spiel Nummer zwei") != "Okay, das Album Innuendo von Queen."
    assert await home.say("Such Queen bei Apple Music") == (
        "Eins: Innuendo von Queen. Zwei: das Album Innuendo von Queen. "
        "Drei: die Playlist Queen Essentials. Sag zum Beispiel: Spiel Nummer eins."
    )
    assert await home.say("Spiel das zweite") == "Okay, das Album Innuendo von Queen."
    assert home.player.did("play") == [{"kind": "albums", "id": "2", "output": "yamaha"}]
    assert await home.say("Nummer drei") == "Okay, die Playlist Queen Essentials."
    assert await home.say("Such Songs von Queen") == (
        "Eins: Innuendo von Queen. Sag zum Beispiel: Spiel Nummer eins."
    )
    # In einem anderen Raum hat niemand gesucht.
    assert await home.say("Nummer eins", room="Küche") is None
    assert await home.say("Welche Playlists habe ich?") == "Du hast 2 Playlists: Sport und Zug."


async def test_problems_are_said_in_plain_words(home: Home) -> None:
    home.player.refuse = "Du bist noch nicht angemeldet."
    assert await home.say("Spiel Queen") == "Du bist noch nicht angemeldet."
    assert not home.music.playing


async def test_slow_first_start_answers_early_and_reports_failure(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    echo = home.echo("Wohnzimmer")
    monkeypatch.setattr(talk_module, "PATIENCE_S", 0.02)
    home.player.wait = asyncio.Event()
    asyncio.get_running_loop().call_later(0.1, home.player.wait.set)
    assert await home.say("Spiel Queen") == "Einen Moment, ich starte Apple Music."
    assert home.music.playing and echo.said == []


async def test_radio_uses_the_same_speaker(home: Home, tmp_path: Path) -> None:
    echo = home.echo("Wohnzimmer")
    path = tmp_path / "radio.yaml"
    path.write_text("Bremen: https://sender/live.mp3\n", encoding="utf-8")
    home.state.assistant.house.radio = Radio(path, "http://suche", httpx.AsyncClient())
    await home.music.refresh()
    assert await home.say("Spiel Radio Bremen") == "Okay, Bremen."
    assert home.player.did("play-url")[0]["url"] == "https://sender/live.mp3"
    assert not echo.did("play_url")
    home.player.status["default"] = "echo"
    await home.music.refresh()
    await home.say("Spiel Radio Bremen")
    assert echo.did("play_url") == [("https://sender/live.mp3",)]


async def test_quieter_while_someone_talks(home: Home) -> None:
    home.music.talking(True)  # ohne Musik passiert nichts
    home.echo("Wohnzimmer")
    await home.say("Spiel Queen")
    home.music.talking(True)
    home.music.talking(False, 0.02)
    await asyncio.sleep(0.06)
    assert home.player.did("duck") == [{"on": True}, {"on": False}]


async def test_music_survives_a_restart_of_cat(home: Home) -> None:
    home.player.play(output="yamaha")
    home.music.start()
    await asyncio.sleep(0.05)
    assert home.music.on_amp and home.state.widgets["music"].data["place"] == "Yamaha"


async def test_skill_check_never_plays(home: Home) -> None:
    assert await home.state.assistant.check("Spiel Queen auf dem Yamaha") is None
    assert home.player.calls == []


async def test_without_music_nothing_changes(tmp_path: Path) -> None:
    state = AppState(Settings(_env_file=None, data_dir=tmp_path))  # type: ignore[call-arg]
    assert await state.assistant.intercept("Spiel Queen", "chat", None) is None
    await state.assistant.stop()


def test_card_controls_the_player_after_login(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    player = FakePlayer()
    monkeypatch.setattr(
        service_module,
        "PlayerClient",
        lambda url, _: PlayerClient(url, httpx.MockTransport(player)),
    )
    with TestClient(create_app(settings), base_url="https://cat.test") as client:
        assert client.post("/api/music/control", json={"action": "pause"}).status_code == 401
        assert client.get("/api/music/stream/1.mp3").status_code == 404
        client.app.state.cat.music._stream = "/stream/1.mp3"  # type: ignore[attr-defined]
        assert client.get("/api/music/stream/1.mp3").content == b"ton"
        client.post("/api/login", json={"password": "test-passwort"})
        player.play(output="yamaha")
        assert client.post("/api/music/control", json={"action": "play"}).status_code == 200
        assert client.post("/api/music/volume", json={"volume": 80}).json() == {"volume": 50}
        assert player.did("control") == [{"action": "play"}]
        found = client.get("/api/music/search", params={"term": "Queen & Co"}).json()
        assert found[1]["title"] == "Innuendo"
        assert [r["title"] for r in client.get("/api/music/playlists").json()] == ["Sport", "Zug"]
        choice = {"kind": "playlists", "id": "p.3", "title": "Queen Essentials"}
        assert client.post("/api/music/play", json=choice).status_code == 200
        assert player.did("play") == [{"kind": "playlists", "id": "p.3", "output": "yamaha"}]
        assert client.post("/api/music/play", json=choice | {"id": "../x"}).status_code == 422


# --- Leiser beim Sprechen, abschaltbar ---


@pytest.mark.parametrize(
    ("text", "on"),
    [
        ("Mach die Musik beim Sprechen nicht mehr leiser", False),
        ("Schalte aus, dass die Musik leiser wird, wenn ich mit dir rede", False),
        ("Lass die Musik laut, wenn du sprichst", False),
        ("Schalte das Leiserstellen der Musik aus", False),
        ("Mach die Musik beim Sprechen wieder leiser", True),
        ("Schalte das Leiserstellen ein", True),
        ("Warum wird die Musik beim Sprechen leiser", None),
        ("Mach die Musik leiser", None),
        ("Mach das Licht aus wenn wir reden", None),
    ],
)
def test_words_for_the_ducking_switch(text: str, on: bool | None) -> None:
    assert parse_ducking(flat(text)) is on


async def test_ducking_can_be_switched_off_by_voice(home: Home) -> None:
    home.echo("Wohnzimmer")
    await home.say("Spiel Queen")
    home.music.talking(True)
    reply = await home.say("Mach die Musik beim Sprechen nicht mehr leiser")
    assert reply == "Okay, beim Sprechen bleibt die Musik gleich laut."
    await asyncio.sleep(0.02)
    assert home.player.did("duck") == [{"on": True}, {"on": False}]  # gleich wieder laut
    home.music.talking(True)
    home.music.talking(False)
    await asyncio.sleep(0.02)
    assert len(home.player.did("duck")) == 2
    assert SettingsStore(home.state.settings_store.base).running.music_duck is False
    await home.say("Mach die Musik beim Sprechen wieder leiser")
    home.music.talking(True)
    await asyncio.sleep(0.02)
    assert len(home.player.did("duck")) == 3
    assert home.player.did("volume") == [] and home.links["Wohnzimmer"].did("set_volume") == []


async def test_second_talk_is_not_cut_short_by_the_first(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "DUCK_MAX_S", 0.05)
    home.echo("Wohnzimmer")
    await home.say("Spiel Queen")
    home.music.talking(True)
    home.music.talking(False)
    await asyncio.sleep(0.03)
    home.music.talking(True)
    await asyncio.sleep(0.035)  # jetzt liefe die Frist des ersten Gesprächs ab
    assert home.player.did("duck") == [{"on": True}, {"on": False}, {"on": True}]


async def test_the_music_can_have_any_name(home: Home) -> None:
    """ "Macht die Weihnachtsmusik viel lauter" ging am 25.12. ans Modell."""
    echo = home.echo("Wohnzimmer")
    await home.say("Spiel Queen")
    assert await home.say("Macht die Weihnachtsmusik viel lauter") == "Okay, Yamaha auf 42 Prozent."
    assert await home.say("Mach die Yamaha leiser") == "Okay, Yamaha auf 38 Prozent."
    assert await home.say("Mach die Musik auf der Yamaha lauter") == "Okay, Yamaha auf 42 Prozent."
    assert await home.say("Stell die Yamaha auf 30 Prozent") == "Okay, Yamaha auf 30 Prozent."
    assert echo.calls == []


async def test_from_the_top_shuffled_and_on_repeat(home: Home) -> None:
    home.echo("Wohnzimmer")
    assert await home.say("Zufallswiedergabe an") == "Gerade läuft keine Musik."
    await home.say("Spiel Queen")
    for text, answer in (
        ("Spiel das Lied noch mal", "Okay, von vorn."),
        ("Zufallswiedergabe an", "Okay, gemischt."),
        ("Zufallswiedergabe aus", "Okay, der Reihe nach."),
        ("Spiel das Lied in Dauerschleife", "Okay, das Lied läuft in Dauerschleife."),
        ("Wiederholung aus", "Okay, ohne Wiederholung."),
    ):
        assert await home.say(text) == answer


def test_a_little_music() -> None:
    assert parse_wish("Mach die Musik wieder an", []) is None  # heißt "weiter"
    assert parse_wish("Spiel mal ein bisschen Weihnachtsmusik", []) == Wish("Weihnachtsmusik")
