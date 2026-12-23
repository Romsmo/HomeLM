"""Wo Cat von sich aus etwas sagen kann: Echo Dot (ESPHome), Pi-Satelliten und offene Browser."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cat.assistant.words import flat
from cat.ws.protocol import ChatMessage

if TYPE_CHECKING:
    from cat.esphome.link import DeviceLink
    from cat.state import AppState

log = logging.getLogger("cat.assistant")


@dataclass(frozen=True)
class Speaker:
    id: str
    name: str
    room: str
    say: Callable[[str], Awaitable[bool]]
    device: "DeviceLink | None" = None  # Echo Dot: kann klingeln, Lautstärke, Radio


def same_room(a: str, b: str) -> bool:
    return flat(a).strip() == flat(b).strip()


class Speakers:
    def __init__(self, state: "AppState") -> None:
        self._state = state

    def all(self) -> list[Speaker]:
        """Alle Geräte mit Lautsprecher, die gerade verbunden sind."""
        found: list[Speaker] = []
        if hub := self._state.esphome:
            found += [
                Speaker(link.device.id, link.device.name, link.device.room, link.announce, link)
                for link in hub.links.values()
                if link.connected
            ]
        registry = self._state.satellites
        for satellite_id, link in registry.links.items():
            if entry := registry.satellites.get(satellite_id):
                sat = entry[0]
                found.append(Speaker(sat.id, sat.name or sat.id, sat.room, link.announce))
        return found

    def in_room(self, room: str | None) -> list[Speaker]:
        return [s for s in self.all() if room and same_room(s.room, room)]

    def rooms(self) -> list[str]:
        return list(dict.fromkeys(s.room for s in self.all()))

    def device(self, room: str | None) -> "DeviceLink | None":
        """Der Echo Dot dieses Raums; ohne Raum der einzige, den es gibt."""
        here = self.in_room(room) if room else self.all()
        links = [s.device for s in here if s.device]
        return links[0] if room and links else links[0] if len(links) == 1 else None

    async def say(self, text: str, speakers: list[Speaker]) -> list[Speaker]:
        """Spricht auf allen gleichzeitig. Gibt zurück, wo es geklappt hat."""

        async def one(speaker: Speaker) -> bool:
            try:
                return await speaker.say(text)
            except Exception as exc:
                log.warning("Durchsage auf %s fehlgeschlagen: %s", speaker.id, exc)
                return False

        done = await asyncio.gather(*(one(s) for s in speakers))
        return [s for s, ok in zip(speakers, done, strict=True) if ok]

    async def note(self, text: str) -> None:
        """Hinweis im Chat (alle offenen Browser, bleibt im Verlauf stehen)."""
        message = ChatMessage(id=uuid.uuid4().hex, role="system", text=text, ts=time.time())
        self._state.chat.append(message)
        await self._state.emit(message)


class NoSpeakers(Speakers):
    """Kein Lautsprecher verbunden, kein Hinweis im Chat: für Proben."""

    def all(self) -> list[Speaker]:
        return []

    async def note(self, text: str) -> None:
        return
