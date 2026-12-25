"""Der Browser, in dem Apples eigener Web-Player läuft (music.apple.com).

Es ist das normale Google Chrome mit einem Bildschirm, den niemand sieht (Xvfb). Bedient wird es
über Chromes Entwicklerschnittstelle, die nur in diesem Container erreichbar ist. Anmelden muss
sich der Nutzer selbst: Die Verwaltung zeigt dafür das Bild des Browsers und reicht Klicks und
Tasten durch. Was dabei getippt wird, steht nirgends im Log.
"""

import asyncio
import base64
import contextlib
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

import aiohttp

from musicplayer.audio import SINK, end

log = logging.getLogger("musicplayer.browser")

HOME_URL = "https://music.apple.com/"
WIDTH, HEIGHT = 1000, 720
START_TIMEOUT_S = 45.0
CALL_TIMEOUT_S = 25.0
# Nur Apple. Alles andere löst der Browser gar nicht erst auf.
HOSTS = (
    "*.apple.com", "apple.com", "*.mzstatic.com", "*.cdn-apple.com", "*.icloud.com",
    "*.aaplimg.com", "*.applemusic.com",
)  # fmt: skip
X_LOCK, X_SOCKET = Path("/tmp/.X77-lock"), Path("/tmp/.X11-unix/X77")
PAGE_JS = (Path(__file__).parent / "page.js").read_text(encoding="utf-8")
_NAMED_KEYS = {
    "Enter": (13, "\r"), "Tab": (9, ""), "Backspace": (8, ""), "Delete": (46, ""),
    "Escape": (27, ""), "ArrowLeft": (37, ""), "ArrowUp": (38, ""), "ArrowRight": (39, ""),
    "ArrowDown": (40, ""), "Home": (36, ""), "End": (35, ""),
}  # fmt: skip


def _forget_screen() -> None:
    X_LOCK.unlink(missing_ok=True)
    X_SOCKET.unlink(missing_ok=True)


def _screen_up() -> bool:
    return X_SOCKET.exists()


class BrowserError(RuntimeError):
    """Text für den Nutzer."""


class Tab:
    """Eine Seite über das Chrome DevTools Protocol."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self._ws = ws
        self._next = 0
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._task = asyncio.create_task(self._read())

    @property
    def open(self) -> bool:
        return not self._ws.closed

    async def _read(self) -> None:
        try:
            async for message in self._ws:
                if message.type is not aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(message.data)
                future = self._waiting.pop(data.get("id", -1), None)
                if future and not future.done():
                    future.set_result(data)
        finally:
            for future in self._waiting.values():
                future.cancel()

    async def call(self, method: str, **params: Any) -> dict[str, Any]:
        self._next += 1
        number = self._next
        future = self._waiting[number] = asyncio.get_running_loop().create_future()
        try:
            await self._ws.send_json({"id": number, "method": method, "params": params})
            answer = await asyncio.wait_for(future, CALL_TIMEOUT_S)
        except (TimeoutError, asyncio.CancelledError, ConnectionError) as exc:
            if isinstance(exc, asyncio.CancelledError) and not future.cancelled():
                raise
            raise BrowserError("Der Musik-Browser antwortet nicht.") from exc
        finally:
            self._waiting.pop(number, None)
        if "error" in answer:
            raise BrowserError(f"Musik-Browser: {answer['error'].get('message', 'Fehler')}")
        return dict(answer.get("result", {}))

    async def close(self) -> None:
        await self._ws.close()
        await asyncio.gather(self._task, return_exceptions=True)


def key_events(key: str) -> list[dict[str, Any]]:
    """Tastendruck als CDP-Ereignisse. Leer, wenn die Taste nicht durchgereicht wird."""
    if key in _NAMED_KEYS:
        code, text = _NAMED_KEYS[key]
        base = {"key": key, "code": key, "windowsVirtualKeyCode": code}
        down = {"type": "keyDown" if text else "rawKeyDown", **base}
        if text:
            down["text"] = text
        return [down, {"type": "keyUp", **base}]
    if len(key) == 1:
        return [{"type": "keyDown", "key": key, "text": key}, {"type": "keyUp", "key": key}]
    return []


class Browser:
    def __init__(
        self,
        profile: Path,
        runtime: Path,
        *,
        binary: str = "google-chrome",
        url: str = HOME_URL,
        port: int = 9222,
        extra_args: tuple[str, ...] = (),
    ) -> None:
        self._profile, self._runtime = profile, runtime
        self._binary, self._url, self._port = binary, url, port
        self._extra = extra_args
        self._screen: asyncio.subprocess.Process | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._http: aiohttp.ClientSession | None = None
        self._tabs: dict[str, Tab] = {}
        self._main = ""
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        """Startet Chrome und wartet, bis Apples Player bereit ist."""
        async with self._lock:
            if self.running:
                return
            await self._shutdown()
            display = await self._start_screen()
            self._profile.mkdir(parents=True, exist_ok=True)
            # Nach einem harten Ende bleibt die Sperre des alten Containers liegen.
            for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
                (self._profile / name).unlink(missing_ok=True)
            if not shutil.which(self._binary):
                raise BrowserError("Im Container fehlt Google Chrome.")
            allowed = ", ".join(f"EXCLUDE {host}" for host in HOSTS)
            args = [
                f"--user-data-dir={self._profile}", f"--remote-debugging-port={self._port}",
                "--remote-debugging-address=127.0.0.1", "--no-first-run",
                "--no-default-browser-check", "--password-store=basic", "--lang=de-DE",
                "--autoplay-policy=no-user-gesture-required", f"--window-size={WIDTH},{HEIGHT}",
                "--window-position=0,0", "--disable-gpu", "--disable-dev-shm-usage",
                "--disable-sync", "--disable-features=Translate,MediaRouter",
                "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                # Chromes eigene Sandbox braucht Rechte, die Docker nicht vergibt. Den Schutz
                # übernimmt der Container (kein root, keine Rechte), und es laufen nur Apple-Seiten.
                "--no-sandbox", "--test-type", *self._extra,
            ]  # fmt: skip
            if self._url == HOME_URL:
                args.append(f"--host-resolver-rules=MAP * ~NOTFOUND, {allowed}")
            self._proc = await asyncio.create_subprocess_exec(
                self._binary, *args, self._url,
                env={**os.environ, "DISPLAY": display, "PULSE_SINK": SINK, "LANG": "de_DE.UTF-8"},
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
            self._http = aiohttp.ClientSession(trust_env=False)
            try:
                async with asyncio.timeout(START_TIMEOUT_S):
                    await self._wait_ready()
            except TimeoutError as exc:
                await self._shutdown()
                raise BrowserError("Apple Music lädt nicht. Ist das Internet erreichbar?") from exc

    async def _start_screen(self) -> str:
        display = ":77"
        self._runtime.mkdir(parents=True, exist_ok=True)
        _forget_screen()
        self._screen = await asyncio.create_subprocess_exec(
            "Xvfb", display, "-screen", "0", f"{WIDTH}x{HEIGHT}x24", "-nolisten", "tcp",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        for _ in range(60):
            if _screen_up():
                break
            await asyncio.sleep(0.05)
        return display

    async def _wait_ready(self) -> None:
        while True:
            if not self.running:
                raise BrowserError("Der Musik-Browser ist beim Start abgestürzt.")
            with contextlib.suppress(BrowserError, aiohttp.ClientError, OSError):
                pages = await self._pages()
                if pages:
                    self._main = pages[0]["id"]
                    if (await self._ask("state", {})).get("ready"):
                        return
            await asyncio.sleep(0.5)

    async def _pages(self) -> list[dict[str, Any]]:
        assert self._http is not None
        async with self._http.get(f"http://127.0.0.1:{self._port}/json/list") as resp:
            rows = await resp.json(content_type=None)
        return [r for r in rows if r.get("type") == "page"]

    async def _tab(self, page: str) -> Tab:
        tab = self._tabs.get(page)
        if tab is None or not tab.open:
            if self._http is None:
                raise BrowserError("Der Musik-Browser läuft nicht.")
            try:
                ws = await self._http.ws_connect(
                    f"http://127.0.0.1:{self._port}/devtools/page/{page}", max_msg_size=0
                )
            except (aiohttp.ClientError, OSError) as exc:
                raise BrowserError("Der Musik-Browser antwortet nicht.") from exc
            tab = self._tabs[page] = Tab(ws)
        return tab

    async def _ask(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        tab = await self._tab(self._main)
        answer = await tab.call(
            "Runtime.evaluate",
            expression=f"({PAGE_JS.strip()})({json.dumps(command)}, {json.dumps(args)})",
            awaitPromise=True,
            returnByValue=True,
            userGesture=True,
        )
        if details := answer.get("exceptionDetails"):
            error = details.get("exception", {}).get("description") or details.get("text", "")
            log.warning("Apple Music, %s: %s", command, error.splitlines()[0][:300])
            raise BrowserError("Apple Music hat den Befehl nicht ausgeführt.")
        value = answer.get("result", {}).get("value")
        return value if isinstance(value, dict) else {}

    async def ask(self, command: str, **args: Any) -> dict[str, Any]:
        """Befehl an page.js. Wirft BrowserError."""
        if not self.running:
            raise BrowserError("Der Musik-Browser läuft nicht.")
        return await self._ask(command, args)

    # --- Anmeldung: Bild zeigen, Klicks und Tasten durchreichen ---

    async def _front(self) -> Tab:
        """Apples Anmeldefenster, wenn eins offen ist, sonst die Hauptseite."""
        try:
            pages = await self._pages()
        except (aiohttp.ClientError, OSError) as exc:
            raise BrowserError("Der Musik-Browser antwortet nicht.") from exc
        popups = [p["id"] for p in pages if p["id"] != self._main]
        return await self._tab(popups[0] if popups else self._main)

    async def picture(self) -> bytes:
        tab = await self._front()
        shot = await tab.call("Page.captureScreenshot", format="jpeg", quality=70)
        return base64.b64decode(shot["data"])

    async def click(self, x: float, y: float) -> None:
        """x und y als Anteil (0 bis 1) des Bildes."""
        tab = await self._front()
        view = (await tab.call("Page.getLayoutMetrics"))["cssVisualViewport"]
        at = {"x": x * view["clientWidth"], "y": y * view["clientHeight"]}
        await tab.call("Input.dispatchMouseEvent", type="mouseMoved", **at)
        for kind in ("mousePressed", "mouseReleased"):
            await tab.call("Input.dispatchMouseEvent", type=kind, button="left", clickCount=1, **at)

    async def scroll(self, x: float, y: float, dy: float) -> None:
        tab = await self._front()
        view = (await tab.call("Page.getLayoutMetrics"))["cssVisualViewport"]
        at = {"x": x * view["clientWidth"], "y": y * view["clientHeight"]}
        await tab.call("Input.dispatchMouseEvent", type="mouseWheel", deltaX=0, deltaY=dy, **at)

    async def type(self, text: str) -> None:
        await (await self._front()).call("Input.insertText", text=text)

    async def key(self, key: str) -> None:
        tab = await self._front()
        for event in key_events(key):
            await tab.call("Input.dispatchKeyEvent", **event)

    async def reload(self) -> None:
        """Nach der Anmeldung: Der Player soll den neuen Stand sicher kennen."""
        await (await self._tab(self._main)).call("Page.reload")

    # --- Ende ---

    async def stop(self) -> None:
        async with self._lock:
            await self._shutdown()

    async def _shutdown(self) -> None:
        if self.running and self._main:
            # Sauber schließen, sonst fehlt nach dem Neustart womöglich die Anmeldung.
            with contextlib.suppress(BrowserError, aiohttp.ClientError, OSError):
                tab = await self._tab(self._main)
                with contextlib.suppress(BrowserError, TimeoutError):
                    async with asyncio.timeout(3):
                        await tab.call("Browser.close")
            assert self._proc is not None
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._proc.wait(), 5)
        for tab in self._tabs.values():
            await tab.close()
        self._tabs, self._main = {}, ""
        if self._http:
            await self._http.close()
        await end(self._proc)
        await end(self._screen)
        self._http = self._proc = self._screen = None
