"""Die Anwendung von außen: Zugang, Webseite, Cat, openHAB. Browser und Anlage sind nachgestellt."""

import logging
import re
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from conftest import MINE, ROWS

from musicplayer import access as access_module
from musicplayer.access import Access, AccessError
from musicplayer.pick import pick
from musicplayer.server import create
from musicplayer.store import MusicStore, first_amp, parse_config
from musicplayer.wish import Wish, from_text

YAMAHA = {"name": "Yamaha", "host": "127.0.0.1:18080", "room": "Wohnzimmer", "max_volume": 50}
HTTP, HTTPS = "http://127.0.0.1:18098", "https://musik.test"
PASSWORD = "ein langes Passwort"


@pytest.fixture
async def app(player, tmp_path, monkeypatch, caplog):
    """`base` HTTPS: so, wie Caddy die Anfrage weitergibt."""
    caplog.set_level(logging.DEBUG)
    store = MusicStore(tmp_path / "config.json")
    # Der Port steckt nur im Test in der Adresse.
    monkeypatch.setattr("musicplayer.store._HOST", SimpleNamespace(fullmatch=lambda _: True))
    store.save(parse_config({"amps": [YAMAHA], "default": "yamaha"}))
    runner = web.AppRunner(create(tmp_path, player, HTTPS + "/"))
    code = re.search(r"Einrichtungscode .*: (\w+)", caplog.text)[1]
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 18098).start()
    cookies = {}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as http:

        async def fetch(method, path, token="", origin=HTTPS, base=HTTPS, **kwargs):
            headers = {"Origin": origin}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if base == HTTPS:
                headers |= {"Host": "musik.test", "X-Forwarded-Proto": "https"}
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            async with http.request(
                method, HTTP + path, headers=headers, allow_redirects=False, **kwargs
            ) as resp:
                for name, morsel in resp.cookies.items():
                    assert not morsel.value or (morsel["secure"] and morsel["httponly"])
                    cookies[name] = morsel.value
                body = await (resp.json() if "json" in resp.content_type else resp.text())
                return resp, body

        async def call(*args, **kwargs):
            resp, body = await fetch(*args, **kwargs)
            return resp.status, body

        def secret(name):
            return (tmp_path / f"{name}.token").read_text()

        yield SimpleNamespace(
            call=call, fetch=fetch, player=player, secret=secret, data=tmp_path,
            good={"password": PASSWORD, "code": code},
        )  # fmt: skip
    await runner.cleanup()


async def test_the_page_needs_https_and_a_password(app):
    resp, _ = await app.fetch("GET", "/", base=HTTP)
    assert resp.headers["Location"] == HTTPS + "/"
    resp, _ = await app.fetch("GET", "/")
    assert resp.status == 200 and "default-src 'self'" in resp.headers["Content-Security-Policy"]
    for path in ("status", "config", "connections", "login/picture", "search?term=x"):
        assert (await app.call("GET", f"/api/{path}"))[0] == 401
    assert await app.call("GET", "/api/session") == (200, {"ready": False, "signed_in": False})
    assert (await app.call("POST", "/api/setup", json=app.good | {"password": "kurz"}))[0] == 409
    # Weder über http noch von einer fremden Seite aus
    good = app.good
    assert (await app.call("POST", "/api/setup", json=good | {"code": "x"}))[0] == 409
    assert (await app.call("POST", "/api/setup", base=HTTP, origin=HTTP, json=good))[0] == 401
    assert (await app.call("POST", "/api/setup", origin="https://boese", json=good))[0] == 401
    assert (await app.call("POST", "/api/setup", json=good))[0] == 200
    assert (await app.call("GET", "/api/status"))[0] == 200
    assert (await app.call("POST", "/api/setup", json=good))[0] == 409
    assert (await app.call("POST", "/api/leave"))[0] == 200
    assert (await app.call("GET", "/api/status"))[0] == 401
    assert (await app.call("POST", "/api/sign-in", json={"password": "falsch"}))[0] == 409
    assert (await app.call("POST", "/api/sign-in", json=good))[0] == 200


async def test_apple_sign_in_is_passed_on_but_never_logged(app, caplog):
    typed = []

    async def remember(text):
        typed.append(text)

    app.player.browser.type = remember
    await app.call("POST", "/api/setup", json=app.good)
    secret = {"type": "text", "text": "geheim123"}
    assert (await app.call("POST", "/api/login/input", json=secret))[0] == 409  # noch zu
    assert (await app.call("POST", "/api/login/open"))[0] == 200
    assert (await app.call("POST", "/api/login/input", json=secret))[0] == 200
    assert typed == ["geheim123"]
    assert "geheim123" not in caplog.text and PASSWORD not in caplog.text


async def test_cat_controls_but_cannot_change_settings(app, amp):
    cat = {"token": app.secret("cat"), "base": HTTP}
    assert (await app.call("GET", "/api/status", token="falsch", base=HTTP))[0] == 401
    wish = {"term": "Bohemian Rhapsody", "kind": None, "artist": "Queen", "output": None}
    code, status = await app.call("POST", "/api/wish", json=wish, **cat)
    assert code == 200 and status["label"] == "Bohemian Rhapsody von Queen"
    assert (status["output"], status["place"], status["stream"]) == ("yamaha", "Yamaha", "")
    assert status["outputs"] == [{"id": "yamaha", "name": "Yamaha", "room": "Wohnzimmer"}]
    assert (await app.call("POST", "/api/volume", json={"volume": 90}, **cat))[1]["volume"] == 50
    for path in ("config", "connections", "login/picture"):
        assert (await app.call("GET", f"/api/{path}", **cat))[0] == 401
    assert (await app.call("POST", "/api/login/open", **cat))[0] == 401
    assert (await app.call("POST", "/api/control", json={"action": "format"}, **cat))[0] == 422
    assert (await app.call("POST", "/api/wish", json=wish | {"output": "x"}, **cat))[0] == 409


async def test_echo_gets_a_fresh_address_each_time(app):
    cat = {"token": app.secret("cat"), "base": HTTP}
    _, first = await app.call("POST", "/api/wish", json={"text": "Queen", "output": "echo"}, **cat)
    assert first["output"] == "echo" and first["stream"].endswith(".mp3")
    assert (await app.call("GET", "/stream/falsch.mp3", base=HTTP))[0] == 404
    _, paused = await app.call("POST", "/api/control", json={"action": "pause"}, **cat)
    assert paused["stream"] == ""
    _, again = await app.call("POST", "/api/control", json={"action": "play"}, **cat)
    assert again["stream"] not in ("", first["stream"])
    assert (await app.call("GET", first["stream"], base=HTTP))[0] == 404


async def test_openhab_works_without_cat(app, amp):
    await app.call("POST", "/api/setup", json=app.good)
    _, files = await app.call("GET", "/api/connections")
    assert 'baseURL="http://127.0.0.1:8098/openhab"' in files["things"]
    assert app.secret("openhab") in files["things"] and app.secret("cat") in files["cat"]
    assert 'options="echo=Echo, yamaha=Yamaha"' in files["items"]

    async def send(field, value):
        params = {"value": value}
        token = app.secret("openhab")
        return (await app.call("POST", f"/openhab/{field}", token, base=HTTP, params=params))[0]

    async def read(field):
        return (await app.call("GET", f"/openhab/{field}", app.secret("openhab"), base=HTTP))[1]

    assert (await app.call("GET", "/openhab/player", app.secret("cat"), base=HTTP))[0] == 401
    assert (await app.call("GET", "/api/status", app.secret("openhab"), base=HTTP))[0] == 401
    assert await send("wish", "Queen") == 200
    assert app.player.browser.asked[-1][1]["id"] == "3"
    assert [await read(f) for f in ("player", "title", "output")] == ["PLAY", "Lied", "yamaha"]
    assert await send("volume", "20") == 200 and await send("volume", "INCREASE") == 200
    assert await read("volume") == "24"
    assert await send("player", "PAUSE") == 200 and await read("player") == "PAUSE"
    assert await send("player", "FORMAT") == 422 and await send("volume", "laut") == 422
    assert (await app.call("GET", "/openhab/x", app.secret("openhab"), base=HTTP))[0] == 404


async def test_settings_are_checked_and_kept(app):
    await app.call("POST", "/api/setup", json=app.good)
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


def test_password_locks_after_wrong_tries_and_sessions_cannot_be_forged(tmp_path, monkeypatch):
    access = Access(tmp_path)
    assert not access.signed_in(access.session())  # ohne Passwort keine Sitzung
    access.setup(PASSWORD, access.setup_code)
    good = access.session()
    assert Access(tmp_path).signed_in(good)  # übersteht einen Neustart
    until, sign = good.split(".")
    for bad in ("", "x", f"{int(until) + 1}.{sign}", f"{until}.ä", f"1.{sign}"):
        assert not access.signed_in(bad)
    for _ in range(5):
        with pytest.raises(AccessError, match="stimmt nicht"):
            access.check("falsch")
    with pytest.raises(AccessError, match="Zu viele"):
        access.check(PASSWORD)
    monkeypatch.setattr(access_module, "LOCK_S", 0)
    access._locked_until = 0
    access.check(PASSWORD)
    assert PASSWORD not in (tmp_path / "password.json").read_text()
    assert (tmp_path / "cat.token").stat().st_mode & 0o077 == 0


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
