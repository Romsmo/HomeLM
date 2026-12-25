"""Fernsteuerung des Musik-Players: Wunsch weitergeben, Lautsprecher bestimmen, Echo einschalten.

Was läuft und wo, weiß allein der Player. Er wird auch über seine eigene Seite und openHAB bedient,
darum richtet sich Cat immer nach dessen Zustand.
"""

import asyncio
import logging
import secrets
import time
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

import httpx

from cat.assistant.speakers import same_room
from cat.assistant.words import flat
from cat.esphome.entities import DeviceOffline
from cat.music.client import MusicError, PlayerClient
from cat.music.ducking import EchoDucking
from cat.music.words import AMP_NAMES, ECHO_NAMES, Wish
from cat.ws.protocol import WidgetUpdate

if TYPE_CHECKING:
    from cat.esphome.link import DeviceLink
    from cat.state import AppState

log = logging.getLogger("cat.music")

POLL_S = 3.0
AWAY_POLL_S = 15.0
DUCK_MAX_S = 30.0
ECHO = "echo"  # so heißt im Player die Ausgabe über einen Echo
FIELDS = ("title", "artist", "album", "artwork", "position", "duration", "shuffle", "repeat")


@dataclass(frozen=True)
class Target:
    """Wo Musik laufen soll: an einer Anlage des Players oder an einem Echo."""

    id: str = ECHO
    name: str = "Echo"
    room: str = ""
    echo: "DeviceLink | None" = None


class MusicService:
    def __init__(
        self, state: "AppState", transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        settings = state.settings
        self._state = state
        self.enabled = bool(settings.music_url)
        self.client = PlayerClient(settings.music_url, transport)
        self.status: dict[str, Any] = {}
        self.reachable = False
        self._echo_link: DeviceLink | None = None  # Echo, der den Ton holt oder zuletzt geholt hat
        self._stream = ""  # diesen Stream holt er gerade
        self._serial = 0  # zählt Befehle, damit eine ältere Abfrage sie nicht überschreibt
        self._published: tuple[Any, ...] = ()
        self._task: asyncio.Task[None] | None = None
        self._unduck: asyncio.Task[None] | None = None
        self._ducked = False
        self.echo_ducking = EchoDucking(state)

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
                await self.refresh()
            except Exception:
                log.exception("Musikstatus fehlgeschlagen")
            await asyncio.sleep(POLL_S if self.reachable else AWAY_POLL_S)

    async def refresh(self) -> None:
        before = self._serial
        try:
            status = await self.client.status()
        except MusicError as exc:
            if self.reachable:
                log.warning("%s", exc)
            self.reachable, status = False, {}
        else:
            self.reachable = True
        if before == self._serial:
            await self._take(status)

    async def _send(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """Befehl, dessen Antwort der neue Zustand ist."""
        self._serial += 1
        try:
            status = await self.client.post(path, body)
        finally:
            self._serial += 1
        self.reachable = True
        await self._take(status)
        return status

    async def _take(self, status: dict[str, Any]) -> None:
        self.status = status
        try:
            self._follow(str(status.get("stream") or ""))
        except (MusicError, DeviceOffline) as exc:
            log.info("Musik am Echo: %s", exc)
        await self.publish()

    def _follow(self, stream: str) -> None:
        """Der Player spielt für den Echo: Der holt sich den Ton. Hört das auf, wird er still."""
        if stream == self._stream:
            return
        self._stream = stream
        if not stream:
            if self._echo_link and self._echo_link.connected:
                self._echo_link.media("stop")
            return
        link = self._echo_link
        if link is None or not link.connected:
            link = self._echo_link = self._echo(None).echo
        assert link is not None
        base = self._state.settings.audio_url
        if not base:
            raise MusicError("CAT_AUDIO_BASE_URL fehlt, der Echo kann die Musik nicht abholen.")
        link.play_url(f"{base}/api/music{stream}")

    def serves(self, name: str) -> bool:
        current = f"/stream/{name}.mp3"
        return bool(self._stream) and secrets.compare_digest(
            current.encode(), self._stream.encode()
        )

    async def publish(self) -> None:
        """Karte in der Oberfläche. Sie erscheint, sobald der Player erreichbar war."""
        shown = {k: self.status.get(k) for k in FIELDS}
        shown |= {
            "playing": self.playing,
            "place": self.place if shown["title"] else "",
            "volume": self.volume,
            "error": self.status.get("error"),
        }
        key = tuple(v for k, v in shown.items() if k != "position")
        if key == self._published or not (self.reachable or "music" in self._state.widgets):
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
        return not self.playing and bool(self.status.get("title"))

    @property
    def on_amp(self) -> bool:
        return self.status.get("output", ECHO) != ECHO

    def _amps(self) -> list[Target]:
        rows = self.status.get("outputs") or []
        return [Target(str(r["id"]), str(r["name"]), str(r.get("room") or "")) for r in rows]

    def _amp(self, amp_id: str) -> Target | None:
        return next((a for a in self._amps() if a.id == amp_id), None)

    @property
    def place(self) -> str:
        if self.on_amp:
            return str(self.status.get("place") or "")
        link = self._echo_link
        return link.device.name or link.device.id if link else "Echo"

    @property
    def room(self) -> str:
        """Raum, in dem die Musik zu hören ist, leer wenn unbekannt."""
        if self.on_amp:
            amp = self._amp(str(self.status.get("output")))
            return amp.room if amp else ""
        return self._echo_link.device.room if self._echo_link else ""

    @property
    def volume(self) -> float | None:
        """0 bis 100 an dem Lautsprecher, an dem die Musik läuft."""
        if not self.on_amp:
            try:
                level = self._echo_link.volume if self._echo_link else None
            except DeviceOffline:
                return None
            return None if level is None else round(level * 100, 1)
        value = self.status.get("volume")
        return float(value) if isinstance(value, int | float) else None

    def now(self) -> str:
        """ "Bohemian Rhapsody von Queen" """
        title, artist = self.status.get("title") or "", self.status.get("artist") or ""
        return f"{title} von {artist}" if title and artist else str(title)

    # --- Ziel ---

    def places(self) -> list[str]:
        """Namen, die in "Spiel X auf Y" ein Ort sind."""
        names = [n for a in self._amps() for n in (a.name, a.room)]
        return [*names, *self._state.assistant.speakers.rooms()]

    def where(self, room: str | None, place: str = "") -> Target:
        """`place`: genannter Ort, sonst gilt die Einstellung im Player.
        Wirft MusicError, wenn es den Lautsprecher nicht gibt."""
        default = self._amp(str(self.status.get("default")))
        amps = self._amps()
        if place in AMP_NAMES:
            amp = default or next(iter(amps), None)
            if amp is None:
                raise MusicError("Im Musik-Player ist noch keine Anlage eingerichtet.")
            return amp
        if place and place not in ECHO_NAMES:
            for amp in amps:
                if flat(amp.name).strip() == place:
                    return amp
            # Ein Raum: die Anlage dort, wenn Musik sonst auch über eine läuft, sonst der Echo.
            for amp in amps:
                if amp.room and same_room(amp.room, place) and default:
                    return amp
            return self._echo(place)
        if default and place not in ECHO_NAMES:
            return default
        return self._echo(room)

    def _echo(self, room: str | None) -> Target:
        speakers = self._state.assistant.speakers
        name = next((r for r in speakers.rooms() if room and same_room(r, room)), None)
        link = speakers.device(name) if name or not room else None
        if link is None:
            raise MusicError("Dort ist gerade kein Echo verbunden.")
        return Target(room=link.device.room, echo=link)

    # --- Abspielen ---

    async def play(self, wish: Wish, room: str | None) -> str:
        """Startet den Wunsch und gibt die Antwort zurück. Wirft MusicError."""
        target = await self._ready(room, wish.place)
        body = asdict(wish)
        del body["place"]
        status = await self._start(target, "wish", body)
        label = status.get("label") or self.now() or "Musik"
        return f"Okay, {label}{self._heard_at(target, room)}."

    async def play_item(self, kind: str, item: str, title: str, room: str | None) -> str:
        """Ein Treffer aus der Suche."""
        target = await self._ready(room)
        await self._start(target, "play", {"kind": kind, "id": item})
        return f"Okay, {title}{self._heard_at(target, room)}."

    async def play_url(self, url: str, title: str, room: str | None) -> str:
        """Radiosender über die gewählte Anlage."""
        target = await self._ready(room)
        await self._start(target, "play-url", {"url": url, "title": title})
        return f"Okay, {title}{self._heard_at(target, room)}."

    async def _ready(self, room: str | None, place: str = "") -> Target:
        if not self.reachable:  # gerade erst gestartet: Anlagen und Standard sind unbekannt
            await self.refresh()
            if not self.reachable:
                raise MusicError("Der Musik-Player läuft gerade nicht.")
        return self.where(room, place)

    async def _start(self, target: Target, path: str, body: dict[str, Any]) -> dict[str, Any]:
        old, was = self._echo_link, self._stream
        if target.echo:
            self._echo_link = target.echo
        try:
            status = await self._send(path, body | {"output": target.id})
        except MusicError:
            self._echo_link = old
            raise
        if was and target.echo and old and old is not target.echo and old.connected:
            old.media("stop")
        return status

    def _heard_at(self, target: Target, room: str | None) -> str:
        """Den Ort nennt Cat nur, wenn die Musik woanders läuft als dort, wo gesprochen wird."""
        if target.echo is None and not (room and target.room and same_room(room, target.room)):
            return f", über {target.name}"
        return ""

    # --- Steuern ---

    async def control(self, action: str) -> None:
        """play, pause, next, previous, ... Wirft MusicError."""
        await self._send("control", {"action": action})

    async def set_volume(self, percent: float) -> float:
        """Gibt die echte Lautstärke zurück (die Anlage hat eine Obergrenze)."""
        percent = min(100.0, max(0.0, percent))
        if self.on_amp:
            level = float((await self.client.post("volume", {"volume": percent}))["volume"])
            self.status = {**self.status, "volume": level}
        else:
            if self._echo_link is None:
                raise MusicError("Gerade läuft keine Musik.")
            try:
                self._echo_link.set_volume(percent / 100)
            except DeviceOffline as exc:
                raise MusicError(str(exc)) from exc
            level = percent
        await self.publish()
        return level

    # --- Leiser, solange jemand mit Cat spricht ---

    def talking(self, active: bool, rest_s: float = 0.0) -> None:
        """Nur für Musik an einer Anlage: Der Echo regelt seinen eigenen Ton selbst. `rest_s`: so
        lange spricht Cat noch."""
        if self._unduck:
            self._unduck.cancel()
        if active:
            if self.playing and self.on_amp and self._state.settings.music_duck:
                self._ducked = True
                self._state.spawn(self._duck(True))
            # Sicherheitsnetz, falls das Ende des Gesprächs nie gemeldet wird
            rest_s = DUCK_MAX_S
        if self._ducked:
            self._unduck = asyncio.create_task(self._loud_again(rest_s))

    def set_ducking(self, on: bool) -> None:
        """Wirft OSError oder ValueError, wenn sich die Einstellung nicht speichern lässt."""
        self._state.settings_store.save({"music_duck": on}, [])
        self.duck_changed()

    def duck_changed(self) -> None:
        """Der Schalter "Musik beim Sprechen leiser" wurde umgelegt."""
        self.echo_ducking.apply_all()
        if self._ducked and not self._state.settings.music_duck:
            self.talking(False)  # auch mitten im Gespräch sofort wieder laut

    async def _loud_again(self, delay_s: float) -> None:
        await asyncio.sleep(delay_s)
        self._ducked = False
        await self._duck(False)

    async def _duck(self, on: bool) -> None:
        try:
            await self.client.post("duck", {"on": on})
        except MusicError as exc:
            log.info("Leiserstellen: %s", exc)
