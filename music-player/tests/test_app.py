"""Die Anwendung von außen: Zugang, Webseite, Cat, openHAB. Browser und Anlage sind nachgestellt."""

import asyncio
import json
import logging
from ipaddress import ip_address
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import aiohttp
import pytest
from aiohttp import web
from conftest import MINE, ROWS
from yarl import URL

from musicplayer.pick import pick
from musicplayer.server import create
from musicplayer.store import MusicStore, first_amp, parse_config
from musicplayer.wish import Wish, from_text

YAMAHA = {"name": "Yamaha", "host": "127.0.0.1:18080", "room": "Wohnzimmer", "max_volume": 50}
HTTP = "http://127.0.0.1:18098"


@pytest.fixture
async def app(player, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    store = MusicStore(tmp_path / "config.json")
    # Der Port steckt nur im Test in der Adresse.
    monkeypatch.setattr("musicplayer.store._HOST", SimpleNamespace(fullmatch=lambda _: True))
    store.save(parse_config({"amps": [YAMAHA], "default": "yamaha"}))
    runner = web.AppRunner(create(tmp_path, player, "127.0.0.1:18098"))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 18098).start()
    async with aiohttp.ClientSession() as http:

        async def fetch(method, path, headers=None, **kwargs):
            async with http.request(method, HTTP + path, headers=headers, **kwargs) as resp:
                return resp, await (resp.json() if "json" in resp.content_type else resp.text())

        async def call(*args, **kwargs):
            resp, body = await fetch(*args, **kwargs)
            return resp.status, body

        yield SimpleNamespace(call=call, fetch=fetch, player=player, data=tmp_path)
    await runner.cleanup()


async def test_only_the_own_page_at_home_may_use_it(app, monkeypatch):
    resp, _ = await app.fetch("GET", "/")
    assert resp.status == 200 and "default-src 'self'" in resp.headers["Content-Security-Policy"]
    assert (await app.call("GET", "/api/config"))[0] == 200
    pause = {"json": {"action": "pause"}}

    async def control(**headers):
        return (await app.call("POST", "/api/control", headers, **pause))[0]

    assert await control() == await control(Origin=HTTP) == 200
    # Fremde Webseite im Browser eines Geräts zu Hause, auch mit umgebogenem Namen
    assert await control(Origin="http://boese.test") == await control(Origin="null") == 403
    assert await control(Host="boese.test", Origin="http://boese.test") == 403
    assert (await app.call("GET", "/", {"Host": "musik.test"}))[0] == 403
    assert await control(Host="musik-player:8098") == 200  # Cat
    monkeypatch.setattr("musicplayer.server.ip_address", lambda _: ip_address("8.8.8.8"))
    assert (await app.call("GET", "/"))[0] == 403


async def test_apple_sign_in_is_passed_on_but_never_logged(app, caplog):
    typed = []

    async def remember(text):
        typed.append(text)

    app.player.browser.type = remember
    secret = {"type": "text", "text": "geheim123"}
    assert (await app.call("POST", "/api/login/input", json=secret))[0] == 409  # noch zu
    app.player.browser.signed_in = False
    assert (await app.call("POST", "/api/login/open"))[0] == 200
    assert (await app.call("POST", "/api/login/input", json=secret))[0] == 200
    assert typed == ["geheim123"] and "geheim123" not in caplog.text
    # Ist das Konto angemeldet, sieht und bedient es niemand mehr über das Bild.
    app.player._page = {"signed_in": True}
    assert (await app.call("POST", "/api/login/input", json=secret))[0] == 409
    assert (await app.call("GET", "/api/login/picture"))[0] == 409


async def test_cat_sends_a_wish_and_keeps_to_the_limits(app, amp):
    wish = {"term": "Bohemian Rhapsody", "kind": None, "artist": "Queen", "output": None}
    code, status = await app.call("POST", "/api/wish", json=wish)
    assert code == 200 and status["label"] == "Bohemian Rhapsody von Queen"
    assert (status["output"], status["place"], status["stream"]) == ("yamaha", "Yamaha", "")
    assert status["outputs"] == [{"id": "yamaha", "name": "Yamaha", "room": "Wohnzimmer"}]
    assert (await app.call("POST", "/api/volume", json={"volume": 90}))[1]["volume"] == 50
    assert (await app.call("POST", "/api/control", json={"action": "format"}))[0] == 422
    assert (await app.call("POST", "/api/wish", json=wish | {"output": "x"}))[0] == 409


async def test_echo_gets_a_fresh_address_each_time(app):
    _, first = await app.call("POST", "/api/wish", json={"text": "Queen", "output": "echo"})
    assert first["output"] == "echo" and first["stream"].endswith(".mp3")
    assert (await app.call("GET", "/stream/falsch.mp3"))[0] == 404
    _, paused = await app.call("POST", "/api/control", json={"action": "pause"})
    assert paused["stream"] == ""
    _, again = await app.call("POST", "/api/control", json={"action": "play"})
    assert again["stream"] not in ("", first["stream"])
    assert (await app.call("GET", first["stream"]))[0] == 404


async def test_openhab_works_without_cat(app, amp):
    _, files = await app.call("GET", "/api/connections")
    assert 'baseURL="http://127.0.0.1:8098/openhab"' in files["things"]
    assert files["things"].count("{") == files["things"].count("}") == 1
    assert files["cat"] == "CAT_MUSIC_URL=http://musik-player:8098\n"
    assert 'options="echo=Echo, yamaha=Yamaha"' in files["items"]

    assert (await app.call("GET", "/openhab/output"))[1] == "yamaha"  # Standard, bevor etwas läuft

    async def send(field, value):
        # So schreibt openHAB die Adresse: Leerzeichen verschlüsselt, "&" nicht.
        url = URL(f"/openhab/{field}?value={quote(value, safe='&')}", encoded=True)
        return (await app.call("POST", str(url)))[0]

    async def read(field):
        return (await app.call("GET", f"/openhab/{field}"))[1]

    async def results():
        await asyncio.sleep(0.05)  # läuft im Hintergrund, openHAB fragt später nach
        listing = json.loads(await read("results"))
        return listing["text"], listing["rows"]

    assert await send("wish", "Queen") == 200
    await results()
    assert app.player.browser.asked[-1][1]["id"] == "3"
    assert [await read(f) for f in ("player", "title", "output")] == ["PLAY", "Lied", "yamaha"]
    assert await send("volume", "20") == 200 and await send("volume", "INCREASE") == 200
    assert await read("volume") == "24"
    assert await send("player", "PAUSE") == 200 and await read("player") == "PAUSE"
    assert await send("player", "FORMAT") == 422 and await send("volume", "laut") == 422
    assert (await app.call("GET", "/openhab/x"))[0] == 404

    assert await send("search", "Simon & Garfunkel") == 200
    assert (await results())[0] == "7 Treffer für „Simon & Garfunkel“"
    # Suchen, auswählen, eigene Playlists
    assert await send("search", "Bohemian Rhapsody") == 200
    text, rows = await results()
    assert text == "7 Treffer für „Bohemian Rhapsody“"
    # Apples beste Treffer, dann Eigenes, dann der Rest
    assert [r["pick"] for r in rows[:4]] == ["songs:1", "songs:4", "playlists:p.1", "songs:2"]
    assert rows[0] == {"pick": "songs:1", "title": "Bohemian Rhapsody", "sub": "Titel, Queen"}
    assert await send("search", "Meine Playlists") == 200
    text, rows = await results()
    assert text == "2 eigene Playlists" and [r["title"] for r in rows] == ["Sport", "Zug"]
    assert await send("pick", rows[1]["pick"]) == 200
    assert (await results())[0] == text
    assert app.player.browser.asked[-1] == (
        "play", {"kind": "playlists", "id": "p.2", "shuffle": False},
    )  # fmt: skip
    assert await send("pick", "../x") == 422 and await send("pick", "songs:a/b") == 422
    app.player.browser.signed_in = False
    app.player._page = {}
    assert await send("pick", "songs:1") == 200
    assert "noch nicht angemeldet" in (await results())[0]


async def test_wish_knows_every_own_playlist(app, amp):
    """Apples Suche liefert "Zug" nicht, in der Mediathek gibt es die Playlist aber."""
    _, status = await app.call("POST", "/api/wish", json={"text": "Playlist Zug"})
    assert status["label"] == "Zug"


async def test_settings_are_checked_and_kept(app):
    amp = YAMAHA | {"start_volume": 60}
    code, answer = await app.call("PUT", "/api/config", json={"amps": [amp]})
    assert code == 409 and "Startlautstärke" in answer["error"]
    _, saved = await app.call("PUT", "/api/config", json={"amps": [YAMAHA], "default": "echo"})
    assert saved["default"] == "echo"
    assert MusicStore(app.data / "config.json").config.default == "echo"


def test_config_rejects_nonsense(tmp_path):
    amp = YAMAHA | {"host": "192.168.1.31"}
    assert parse_config({"amps": [amp]}).amps[0].id == "yamaha"
    for bad in (
        {"amps": [amp | {"host": "http://x/"}]},
        {"amps": [amp, amp]},
        {"default": "gibtsnicht"},
        {"amps": [amp | {"mode": "9"}]},
    ):
        with pytest.raises(ValueError):
            parse_config(bad)
    (tmp_path / "c.json").write_text("kaputt")
    assert MusicStore(tmp_path / "c.json").error


@pytest.mark.parametrize(
    ("text", "wish"),
    [
        ("Queen", Wish("Queen")),
        ("spiel Bohemian Rhapsody von Queen", Wish("Bohemian Rhapsody", None, "Queen")),
        ("das Album Thriller", Wish("Thriller", "albums")),
        ("meine Playlist Sport", Wish("Sport", "playlists", mine=True)),
        ("", Wish()),
    ],
)
def test_wish_from_text(text, wish):
    assert from_text(text) == wish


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
def test_picks_what_was_meant(wish, found):
    row = pick(wish, ROWS, MINE)
    assert (row["id"] if row else None) == found


def test_first_amp_becomes_default_and_never_overwrites(tmp_path: Path) -> None:
    store = MusicStore(tmp_path / "config.json")
    assert "Standardausgabe" in first_amp(store, "192.0.2.5", "Yamaha")
    assert MusicStore(tmp_path / "config.json").config.default == "yamaha"
    assert "schon etwas" in first_amp(store, "192.0.2.6", "Andere")
    assert store.config.amps[0].host == "192.0.2.5"
