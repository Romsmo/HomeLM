"""Mit echtem Chrome, PulseAudio und ffmpeg, aber nachgebauter Apple-Seite. Fehlt etwas davon auf
dem Rechner, entfällt der Test (im Container ist alles da)."""

import array
import asyncio
import shutil
from pathlib import Path

import pytest
from aiohttp import web

from musicplayer.browser import BrowserError
from musicplayer.player import Output, Player, PlayerError

NEEDED = ("google-chrome", "pulseaudio", "parec", "ffmpeg", "Xvfb")
pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in NEEDED), reason="Chrome oder PulseAudio fehlt"
)
PAGE = Path(__file__).parent / "fake_apple.html"


@pytest.fixture
async def player(tmp_path):
    app = web.Application()

    async def page(_):
        return web.FileResponse(PAGE)

    app.router.add_get("/", page)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18777)
    await site.start()
    player = Player(
        tmp_path / "data", tmp_path / "run", (0, 0), url="http://127.0.0.1:18777/", port=19222
    )
    await player.start()
    yield player
    await player.stop()
    await runner.cleanup()


def crossings(pcm: bytes) -> int:
    left = array.array("h", pcm)[::2]
    return sum(1 for a, b in zip(left, left[1:], strict=False) if a < 0 <= b)


async def test_sign_in_play_and_hear(player):
    with pytest.raises(PlayerError, match="nicht angemeldet"):
        await player.play("songs", "11", False, Output())

    await player.login_open()
    assert (await player.browser.picture()).startswith(b"\xff\xd8")
    tab = await player.browser._front()
    await player.browser.click(0.05, 0.05)
    title = await tab.call("Runtime.evaluate", expression="document.title")
    assert title["result"]["value"] == "geklickt"
    await player.browser.click(0.1, 230 / 640)
    await player.browser.type("Äpfel@x")
    await player.browser.key("Backspace")
    typed = await tab.call("Runtime.evaluate", expression="document.getElementById('i').value")
    assert typed["result"]["value"] == "Äpfel@"

    found = await player.search("Bohemian Rhapsody")
    assert len((await player.playlists())["results"]) == 103  # alle, nicht nur die erste Seite
    assert [r["id"] for r in found["results"]] == ["11", "12"]
    assert found["results"][0]["top"] and found["library"][0]["title"] == "Sport"

    ear = player.tap.listen()
    status = await player.play("artists", "77", False, Output())
    assert (status["title"], status["artist"], status["playing"]) == ("Titel 1", "Queen", True)
    await asyncio.sleep(1)
    ear.read(1 << 18)  # Anlauf wegwerfen
    await asyncio.sleep(0.8)
    assert 200 <= crossings(ear.read(44100 * 4 // 2)) <= 240  # 440 Hz, halbe Sekunde

    assert (await player.control("next"))["title"] == "Titel 2"
    assert (await player.control("pause"))["playing"] is False
    first = b""
    stream = player.tap.mp3()
    async for chunk in stream:
        first += chunk
        break
    await stream.aclose()
    assert first[:3] == b"ID3" or first[0] == 0xFF

    # Personenbezogenes Radio gibt es im Nachbau nicht: Dann kommt die eigene Mediathek.
    assert (await player.play("personal", "", True, Output()))["title"] == "Titel i.1"

    await player.browser.stop()  # die Anmeldung übersteht einen Neustart
    status = await player.play("songs", "5", False, Output())
    assert status["signed_in"] and status["title"] == "Titel 5"
    await player.sign_out()
    with pytest.raises(BrowserError):
        await player.browser.ask("control", action="gibtsnicht")
