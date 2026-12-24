"""Fügt alles zusammen: Browser oder Radiosender als Quelle, Anlage oder Echo als Ausgabe."""

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp

from catmusic.airplay import MODES, AirPlayError, AirPlaySender
from catmusic.audio import LivePcm, Pulse, Tap, UrlPlayer
from catmusic.browser import Browser, BrowserError
from catmusic.musiccast import AmpError, MusicCast

log = logging.getLogger("catmusic")

WATCH_S = 2.0
OUTPUT_IDLE_S = 60.0  # so lange nach dem letzten Ton bleibt die Anlage verbunden
BROWSER_IDLE_S = 900.0  # danach schließt der Browser und gibt den Arbeitsspeicher frei
LOGIN_IDLE_S = 600.0
TAKEN_AFTER = 2  # so oft hintereinander muss die Anlage eine andere Quelle melden
SETTLE_S = 1.0  # so lange braucht die Anlage, bis sie auf AirPlay umgeschaltet hat
DUCK_SHARE = 0.35
PLAYING = {"playing", "loading", "waiting", "stalled", "seeking"}


class PlayerError(RuntimeError):
    """Text für den Nutzer."""


@dataclass(frozen=True)
class Output:
    """Wohin der Ton geht. `stream`: Ein Gerät (Echo) holt ihn selbst als MP3 ab."""

    kind: str = "stream"
    host: str = ""
    mode: str = "auto"
    start_volume: float = 25  # wenn die Anlage aus war
    max_volume: float = 60

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> "Output":
        kind = raw.get("kind")
        if kind == "stream":
            return cls()
        host, mode = raw.get("host"), str(raw.get("mode", "auto"))
        if kind != "airplay" or not isinstance(host, str) or not host:
            raise PlayerError("Diese Ausgabe kenne ich nicht.")
        if mode != "auto" and mode not in MODES:
            raise PlayerError("Diesen AirPlay-Weg gibt es nicht.")
        top = min(100.0, max(5.0, float(raw.get("max_volume", 60))))
        start = min(top, max(1.0, float(raw.get("start_volume", 25))))
        return cls("airplay", host, mode, start, top)


class Player:
    def __init__(self, data: Path, runtime: Path, ports: tuple[int, int], **browser: Any) -> None:
        self.browser = Browser(data / "profile", runtime, **browser)
        self.pulse = Pulse(runtime)
        self.tap = Tap()
        self.radio = UrlPlayer()
        self.airplay = AirPlaySender(*ports)
        self.output = Output()
        self.error: str | None = None
        self.login_until = 0.0
        self._pcm: LivePcm | None = None
        self._amp: MusicCast | None = None
        self._modes: dict[str, str] = {}  # Anlage -> Weg, der zuletzt geklappt hat
        self._volume: float | None = None
        self._ducked_from: float | None = None
        self._page: dict[str, Any] = {}
        self._source = "apple"  # oder "radio": worauf sich Pause und Weiter beziehen
        self._shown: tuple[str, ...] = ()
        self._foreign = 0
        self._active_at = time.monotonic()
        self._lock = asyncio.Lock()
        self._watcher: asyncio.Task[None] | None = None
        self._http: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        self._http = aiohttp.ClientSession()
        self._watcher = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watcher:
            self._watcher.cancel()
            await asyncio.gather(self._watcher, return_exceptions=True)
        await self.radio.stop()
        await self._disconnect()
        await self.browser.stop()
        await self.tap.stop()
        await self.pulse.stop()
        if self._http:
            await self._http.close()

    # --- Zustand ---

    @property
    def playing(self) -> bool:
        return self.radio.playing or self._page.get("state") in PLAYING

    def status(self) -> dict[str, Any]:
        page = self._page if self.browser.running else {}
        out: dict[str, Any] = {
            "browser": "ready" if page.get("ready") else "off",
            "signed_in": page.get("signed_in"),
            "playing": self.playing,
            "source": self._source,
            "output": {"kind": self.output.kind, "host": self.output.host},
            "connected": self.output.kind == "stream" or self.airplay.connected,
            "volume": None if self._volume is None else round(self._volume, 1),
            "error": self.error or self.airplay.error,
        }
        for key in ("title", "artist", "album", "artwork", "position", "duration"):
            out[key] = page.get(key, 0 if key in ("position", "duration") else "")
        out |= {"shuffle": bool(page.get("shuffle")), "repeat": page.get("repeat", "none")}
        if self._source == "radio":
            out |= {"title": self.radio.title, "artist": "", "album": "", "artwork": ""}
            out |= {"position": 0, "duration": 0}
        return out

    async def _open(self) -> None:
        await self.pulse.start()
        await self.tap.start()
        self._active_at = time.monotonic()
        try:
            await self.browser.start()
            self._page = await self.browser.ask("state")
        except BrowserError as exc:
            raise PlayerError(str(exc)) from exc

    # --- Quelle ---

    async def search(self, term: str) -> dict[str, Any]:
        await self._open()
        return await self._ask("search", term=term)

    async def playlists(self) -> dict[str, Any]:
        await self._open()
        return await self._ask("playlists")

    async def _ask(self, command: str, **args: Any) -> dict[str, Any]:
        try:
            return await self.browser.ask(command, **args)
        except BrowserError as exc:
            raise PlayerError(str(exc)) from exc

    async def play(self, kind: str, item: str, shuffle: bool, output: Output) -> dict[str, Any]:
        async with self._lock:
            self.error = None
            await self._open()
            if not self._page.get("signed_in"):
                raise PlayerError(
                    "Du bist bei Apple Music noch nicht angemeldet. Das geht in der Verwaltung "
                    "unter Musik."
                )
            await self.radio.stop()
            self._source = "apple"
            await self._connect(output)
            page = await self._ask("play", kind=kind, id=item, shuffle=shuffle)
            if page.get("error") == "empty":
                raise PlayerError("Dazu gibt es bei Apple Music nichts zum Abspielen.")
            self._page = page
            if page.get("state") not in PLAYING:
                raise PlayerError("Apple Music fängt nicht an zu spielen.")
            await self._show()
            return self.status()

    async def play_url(self, url: str, title: str, output: Output) -> dict[str, Any]:
        async with self._lock:
            self.error = None
            await self.pulse.start()
            await self.tap.start()
            await self._pause_page()
            await self._connect(output)
            try:
                await self.radio.play(url, title)
            except ValueError as exc:
                raise PlayerError(str(exc)) from exc
            self._source = "radio"
            self._active_at = time.monotonic()
            await self._show()
            return self.status()

    async def _pause_page(self) -> None:
        if self.browser.running and self._page.get("state") in PLAYING:
            self._page = await self._ask("control", action="pause")

    async def control(self, action: str) -> dict[str, Any]:
        async with self._lock:
            if self._source == "radio":
                if action in ("pause", "stop"):
                    await self.radio.stop()
                elif action == "play" and not self.radio.playing:
                    await self._connect(self.output)
                    await self.radio.play(self.radio.url, self.radio.title)
                elif action != "play":
                    raise PlayerError("Bei einem Radiosender geht das nicht.")
            else:
                if not self.browser.running:
                    if action in ("pause", "stop"):
                        return self.status()
                    raise PlayerError("Gerade läuft keine Musik.")
                if action == "play":
                    await self._connect(self.output)
                self._page = await self._ask("control", action=action)
                await self._show()
            if action == "stop":
                await self._disconnect()
            self._active_at = time.monotonic()
            return self.status()

    # --- Ausgabe ---

    async def set_output(self, output: Output) -> dict[str, Any]:
        """Wechselt die Ausgabe, auch mitten im Lied."""
        async with self._lock:
            if self.playing:
                await self._connect(output)
            else:
                if output != self.output:
                    await self._disconnect()
                self.output = output
            return self.status()

    async def _connect(self, output: Output) -> None:
        if output.kind == "stream":
            if self.output.kind != "stream":
                await self._disconnect()
            self.output = output
            return
        if self.airplay.connected and self.output.host == output.host:
            self.output = output
            return
        await self._disconnect()
        self.output = output
        amp, volume = await self._prepare_amp(output)
        last = self._modes.get(output.host)
        wanted = [output.mode] if output.mode != "auto" else ([last] if last else list(MODES))
        failure: AirPlayError | None = None
        for mode in wanted:
            self._pcm = self.tap.listen()
            try:
                await self.airplay.start(output.host, self._pcm, mode, volume)
                self._modes[output.host] = mode
                break
            except AirPlayError as exc:
                failure = exc
                self.tap.drop(self._pcm)
                self._pcm = None
        else:
            self._modes.pop(output.host, None)
            raise PlayerError(str(failure)) from failure
        self._volume = volume
        if amp:
            # AirPlay bringt eine eigene Lautstärke mit, die manche Anlagen übernehmen. Darum jetzt,
            # noch bevor Musik kommt, den gewünschten Wert setzen.
            await asyncio.sleep(SETTLE_S)
            with contextlib.suppress(AmpError):
                await amp.set_volume(volume)

    async def _prepare_amp(self, output: Output) -> tuple[MusicCast | None, float]:
        """MusicCast-Anlage? Dann einschalten und die passende Lautstärke bestimmen."""
        assert self._http is not None
        amp = MusicCast(self._http, output.host)
        try:
            state = await amp.status()
        except AmpError:
            self._amp = None
            return None, output.start_volume
        self._amp = amp
        if not state.on:
            with contextlib.suppress(AmpError):
                await amp.power_on()
            return amp, output.start_volume
        return amp, min(state.volume, output.max_volume)

    async def _disconnect(self) -> None:
        await self.airplay.stop()
        if self._pcm:
            self.tap.drop(self._pcm)
        self._pcm = self._amp = None
        self._shown, self._foreign = (), 0
        self._volume = self._ducked_from = None

    async def set_volume(self, percent: float) -> float:
        """0 bis 100, nie über der eingestellten Grenze. Gibt den echten Wert zurück."""
        if self.output.kind != "airplay" or not self.airplay.connected:
            raise PlayerError("Die Anlage ist gerade nicht verbunden.")
        level = min(self.output.max_volume, max(0.0, percent))
        self._ducked_from = None
        await self._apply(level)
        self._volume = level
        return level

    async def _apply(self, level: float) -> None:
        try:
            if self._amp:
                await self._amp.set_volume(level)
            else:
                await self.airplay.set_volume(level)
        except (AmpError, AirPlayError) as exc:
            raise PlayerError(str(exc)) from exc

    async def duck(self, on: bool) -> None:
        """Leiser, solange jemand mit Cat spricht. Danach wieder wie vorher."""
        if self.output.kind != "airplay" or not self.airplay.connected:
            return
        if on and self._ducked_from is None and self._volume is not None:
            before = self._volume
            await self._apply(before * DUCK_SHARE)
            self._ducked_from = before
        elif not on and self._ducked_from is not None:
            before, self._ducked_from = self._ducked_from, None
            await self._apply(before)

    # --- Anmeldung ---

    async def login_open(self) -> dict[str, Any]:
        await self._open()
        self.login_until = time.monotonic() + LOGIN_IDLE_S
        if not self._page.get("signed_in"):
            await self._ask("sign_in")
        return self.status()

    def login_touch(self) -> None:
        if self.login_until < time.monotonic():
            raise PlayerError("Die Anmeldung ist geschlossen.")
        self.login_until = time.monotonic() + LOGIN_IDLE_S

    def login_close(self) -> None:
        self.login_until = 0.0

    async def sign_out(self) -> dict[str, Any]:
        await self._open()
        self._page = await self._ask("sign_out")
        return self.status()

    # --- Hintergrund ---

    async def _show(self) -> None:
        row = self.status()
        shown = (row["title"], row["artist"], row["album"])
        if shown != self._shown and row["title"] and self.airplay.connected:
            self._shown = shown
            await self.airplay.show(*shown)

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(WATCH_S)
            try:
                await self._tick()
            except (PlayerError, BrowserError, AmpError) as exc:
                log.info("Überwachung: %s", exc)
            except Exception:
                log.exception("Überwachung fehlgeschlagen")

    async def _tick(self) -> None:
        if self._lock.locked():
            return  # ein Befehl läuft gerade und kennt den neuen Stand gleich selbst
        now = time.monotonic()
        if self.browser.running:
            self._page = await self.browser.ask("state")
        async with self._lock:
            if self.playing:
                self._active_at = now
                await self._show()
                if self.output.kind == "airplay":
                    await self._check_amp()
                return
            idle = now - self._active_at
            if idle > OUTPUT_IDLE_S and self.airplay.connected:
                await self._disconnect()
            if idle > BROWSER_IDLE_S and self.login_until < now and self.pulse.running:
                log.info("Keine Musik mehr: Browser und Ton werden beendet")
                await self.browser.stop()
                await self.tap.stop()
                await self.pulse.stop()
                self._page = {}

    async def _check_amp(self) -> None:
        if not self.airplay.connected:
            self.error = self.airplay.error or "Die Verbindung zur Anlage ist weg."
            await self._halt()
            return
        if not self._amp:
            return
        state = await self._amp.status()
        self._foreign = 0 if state.on and state.source == "airplay" else self._foreign + 1
        if self._foreign >= TAKEN_AFTER:
            # Jemand hat die Anlage ausgeschaltet oder etwas anderes eingestellt: Vorrang lassen.
            log.info("Anlage spielt jetzt etwas anderes (%s), Musik angehalten", state.source)
            await self._halt()
        elif self._ducked_from is None:
            self._volume = state.volume  # auch am Gerät oder in openHAB geändert

    async def _halt(self) -> None:
        await self.radio.stop()
        await self._pause_page()
        await self._disconnect()
