"""Musik in Cat: Wunsch finden, richtigen Lautsprecher wählen, abspielen, steuern."""

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from cat.assistant.speakers import same_room
from cat.assistant.words import flat
from cat.esphome.entities import DeviceOffline
from cat.music.client import MusicError, PlayerClient
from cat.music.pick import pick
from cat.music.store import ECHO, Amp, MusicStore
from cat.music.words import AMP_NAMES, ECHO_NAMES, Wish
from cat.ws.protocol import WidgetUpdate

if TYPE_CHECKING:
    from cat.esphome.link import DeviceLink
    from cat.state import AppState

log = logging.getLogger("cat.music")

POLL_S = 3.0
IDLE_POLL_S = 15.0
DUCK_MAX_S = 30.0
FIELDS = ("title", "artist", "album", "artwork", "position", "duration", "shuffle", "repeat")


@dataclass(frozen=True)
class Target:
    """Wo die Musik läuft: an einer Anlage oder an einem Echo."""

    amp: Amp | None = None
    echo: "DeviceLink | None" = None

    @property
    def name(self) -> str:
        if self.amp:
            return self.amp.name
        return self.echo.device.name or self.echo.device.id if self.echo else "Echo"

    def output(self) -> dict[str, Any]:
        return self.amp.output() if self.amp else {"kind": "stream"}


class MusicService:
    def __init__(
        self, state: "AppState", transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        settings = state.settings
        self._state = state
        self.enabled = bool(settings.music_url)
        self.store = MusicStore(settings.music_file)
        self.client = PlayerClient(settings.music_url, settings.music_token_file, transport)
        self.status: dict[str, Any] = {}
        self.target: Target | None = None  # wo zuletzt Musik gestartet wurde
        self.reachable = False
        self._stream_token = ""
        self._published: tuple[Any, ...] = ()
        self._task: asyncio.Task[None] | None = None
        self._unduck: asyncio.Task[None] | None = None
        self._ducked = False
        self._wake = asyncio.Event()

    # --- Lebenszyklus ---

    def start(self) -> None:
        if self.enabled:
            self._task = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._unduck) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.client.close()

    async def _watch(self) -> None:
        while True:
            try:
                await self._take(await self.client.get("/status"))
                self.reachable = True
            except MusicError as exc:
                if self.reachable:
                    log.warning("%s", exc)
                self.reachable = False
                await self._take({})
            except Exception:
                log.exception("Musikstatus fehlgeschlagen")
            self._wake.clear()
            try:
                async with asyncio.timeout(POLL_S if self.playing else IDLE_POLL_S):
                    await self._wake.wait()
            except TimeoutError:
                pass

    async def _take(self, status: dict[str, Any]) -> None:
        self.status = status
        if status:
            self.reachable = True
            if self.target is None and self.playing:  # Cat ist neu gestartet, die Musik lief weiter
                host = (status.get("output") or {}).get("host")
                amp = next((a for a in self.store.config.amps if a.host == host), None)
                self.target = Target(amp) if amp else None
        await self.publish()

    async def publish(self) -> None:
        """Karte in der Oberfläche. Sie erscheint erst, wenn einmal Musik lief."""
        shown = {k: self.status.get(k) for k in FIELDS}
        shown |= {
            "playing": self.playing,
            "place": self.target.name if self.target else "",
            "volume": self.volume,
            "error": self.status.get("error"),
        }
        key = tuple(v for k, v in shown.items() if k != "position")
        if key == self._published or not (shown["title"] or "music" in self._state.widgets):
            return
        self._published = key
        update = WidgetUpdate(
            id="music", kind="music", title="Musik", status="ok", data=shown,
            updated_at=time.time(),
        )  # fmt: skip
        self._state.widgets["music"] = update
        await self._state.emit(update)

    # --- Zustand ---

    @property
    def playing(self) -> bool:
        return bool(self.status.get("playing"))

    @property
    def paused(self) -> bool:
        """Angehalten, und "weiter" setzt genau das fort."""
        return not self.playing and bool(self.status.get("title")) and self.target is not None

    @property
    def volume(self) -> float | None:
        """0 bis 100 an dem Lautsprecher, an dem die Musik läuft."""
        if self.target and self.target.echo:
            try:
                level = self.target.echo.volume
            except DeviceOffline:
                return None
            return None if level is None else round(level * 100, 1)
        value = self.status.get("volume")
        return float(value) if isinstance(value, int | float) else None

    @property
    def on_amp(self) -> bool:
        return self.target is not None and self.target.amp is not None

    def now(self) -> str:
        """ "Bohemian Rhapsody von Queen" """
        title, artist = self.status.get("title") or "", self.status.get("artist") or ""
        return f"{title} von {artist}" if title and artist else str(title)

    # --- Ziel ---

    def places(self) -> list[str]:
        """Namen, die in "Spiel X auf Y" ein Ort sind."""
        names = [n for a in self.store.config.amps for n in (a.name, a.room)]
        return [*names, *self._state.assistant.speakers.rooms()]

    def where(self, room: str | None, place: str = "") -> Target:
        """`place`: genannter Ort, sonst zählt die Einstellung für den Raum, sonst die allgemeine.
        Wirft MusicError, wenn es den Lautsprecher nicht gibt."""
        config = self.store.config
        if place in AMP_NAMES:
            choice = config.default if config.default != ECHO else ""
            amp = config.amp(choice) or next(iter(config.amps), None)
            if amp is None:
                raise MusicError(
                    "Es ist noch keine Anlage eingerichtet. Das geht in der Verwaltung unter Musik."
                )
            return Target(amp)
        if place and place not in ECHO_NAMES:
            for amp in config.amps:
                if flat(amp.name).strip() == place:
                    return Target(amp)
            # Ein Raum: erst die Einstellung dafür, dann die Anlage dort, dann der Echo dort.
            for name, choice in config.rooms.items():
                if same_room(name, place):
                    amp = config.amp(choice)
                    return Target(amp) if amp else self._echo(name)
            for amp in config.amps:
                if amp.room and same_room(amp.room, place) and config.default != ECHO:
                    return Target(amp)
            return self._echo(place)
        if place not in ECHO_NAMES:
            choice = config.default
            for name, special in config.rooms.items():
                if room and same_room(name, room):
                    choice = special
            if amp := config.amp(choice):
                return Target(amp)
        return self._echo(room)

    def _echo(self, room: str | None) -> Target:
        speakers = self._state.assistant.speakers
        name = next((r for r in speakers.rooms() if room and same_room(r, room)), None)
        link = speakers.device(name) if name or not room else None
        if link is None:
            raise MusicError("Dort ist gerade kein Echo verbunden.")
        return Target(echo=link)

    # --- Abspielen ---

    async def play(self, wish: Wish, room: str | None) -> str:
        """Startet den Wunsch und gibt die Antwort zurück. Wirft MusicError."""
        target = self.where(room, wish.place)
        if not wish.term:
            kind, item, label = ("library" if wish.mine else "personal"), "", ""
        else:
            term = " ".join(p for p in (wish.term, wish.artist) if p)
            found = await self.client.get("/search", term=term)
            row = pick(wish, found.get("results") or [], found.get("library") or [])
            if row is None:
                what = "deiner Mediathek" if wish.mine else "Apple Music"
                raise MusicError(f"„{term}“ finde ich in {what} nicht.")
            kind, item = row["kind"], row["id"]
            by = f" von {row['artist']}" if row["artist"] and kind in ("songs", "albums") else ""
            label = f"{row['title']}{by}"
        body = {"kind": kind, "id": item, "shuffle": wish.shuffle, "output": target.output()}
        await self._start(target, lambda: self.client.post("/play", body))
        return f"Okay, {label or self.now() or 'Musik'}{self._heard_at(target, room)}."

    async def play_url(self, url: str, title: str, room: str | None) -> str:
        """Radiosender über die gewählte Anlage."""
        target = self.where(room)
        body = {"url": url, "title": title, "output": target.output()}
        await self._start(target, lambda: self.client.post("/play-url", body))
        return f"Okay, {title}{self._heard_at(target, room)}."

    async def _start(self, target: Target, send: Callable[[], Awaitable[dict[str, Any]]]) -> None:
        old = self.target
        status = await send()
        if old and old.echo and old.echo is not target.echo and old.echo.connected:
            old.echo.media("stop")
        self.target = target
        if target.echo:
            self._attach(target.echo)
        await self._take(status)
        self._wake.set()

    def _attach(self, echo: "DeviceLink") -> None:
        """Der Echo holt sich den Ton als MP3 bei Cat ab."""
        base = self._state.settings.audio_url
        if not base:
            raise MusicError("CAT_AUDIO_BASE_URL fehlt, der Echo kann die Musik nicht abholen.")
        self._stream_token = secrets.token_urlsafe(32)
        try:
            echo.play_url(f"{base}/api/music/stream/{self._stream_token}.mp3")
        except DeviceOffline as exc:
            raise MusicError(str(exc)) from exc

    def stream(self, token: str) -> AsyncIterator[bytes] | None:
        if not self._stream_token or not secrets.compare_digest(token, self._stream_token):
            return None
        return self.client.stream()

    def _heard_at(self, target: Target, room: str | None) -> str:
        """Den Ort nennt Cat nur, wenn die Musik woanders läuft als dort, wo gesprochen wird."""
        if target.amp and not (room and target.amp.room and same_room(room, target.amp.room)):
            return f", über {target.amp.name}"
        return ""

    # --- Steuern ---

    async def control(self, action: str) -> None:
        """play, pause, stop, next, previous, restart, shuffle_on, ... Wirft MusicError."""
        await self._take(await self.client.post("/control", {"action": action}))
        if self.target and self.target.echo:
            if action in ("pause", "stop"):  # sofort still, nicht erst nach dem Puffer im Echo
                self._stream_token = ""
                if self.target.echo.connected:
                    self.target.echo.media("stop")
            elif action == "play":
                self._attach(self.target.echo)
        self._wake.set()

    async def set_volume(self, percent: float) -> float:
        """Gibt die echte Lautstärke zurück (die Anlage hat eine Obergrenze)."""
        percent = min(100.0, max(0.0, percent))
        if self.target and self.target.echo:
            try:
                self.target.echo.set_volume(percent / 100)
            except DeviceOffline as exc:
                raise MusicError(str(exc)) from exc
            level = percent
        else:
            level = float((await self.client.post("/volume", {"volume": percent}))["volume"])
            self.status = {**self.status, "volume": level}
        await self.publish()
        return level

    async def move(self, choice: str) -> None:
        """Laufende Musik auf einen anderen Lautsprecher legen (id einer Anlage oder "echo")."""
        amp = self.store.config.amp(choice)
        if amp is None and choice != ECHO:
            raise MusicError("Diesen Lautsprecher kenne ich nicht.")
        target = Target(amp) if amp else self._echo(None)
        await self._start(target, lambda: self.client.post("/output", target.output()))

    # --- Leiser, solange jemand mit Cat spricht ---

    def talking(self, active: bool, rest_s: float = 0.0) -> None:
        """Nur für Musik an einer Anlage: Der Echo regelt seinen eigenen Ton selbst. `rest_s`: so
        lange spricht Cat noch."""
        if active:
            if self._unduck:
                self._unduck.cancel()
            if self.playing and self.on_amp:
                self._ducked = True
                self._state.spawn(self._duck(True))
            # Sicherheitsnetz, falls das Ende des Gesprächs nie gemeldet wird
            rest_s = DUCK_MAX_S
        if self._ducked:
            self._unduck = asyncio.create_task(self._loud_again(rest_s))

    async def _loud_again(self, delay_s: float) -> None:
        await asyncio.sleep(delay_s)
        self._ducked = False
        await self._duck(False)

    async def _duck(self, on: bool) -> None:
        try:
            await self.client.post("/duck", {"on": on})
        except MusicError as exc:
            log.info("Leiserstellen: %s", exc)
