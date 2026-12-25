"""Alle ESPHome-Satelliten: hält die Verbindungen passend zum Register."""

import asyncio
import logging
from dataclasses import replace
from typing import Any

from cat.esphome.audio import AudioShelf
from cat.esphome.link import DeviceLink
from cat.esphome.store import DeviceStore, EsphomeDevice, StoreError
from cat.state import AppState

log = logging.getLogger("cat.esphome")

POLL_S = 5.0  # so schnell gelten Änderungen an den Dateien (auch von `cat.esphome.setup`)


class EsphomeHub:
    def __init__(self, state: AppState) -> None:
        settings = state.settings
        self.store = DeviceStore(settings.esphome_file, settings.esphome_keys_dir)
        self.shelf = AudioShelf()
        self.links: dict[str, DeviceLink] = {}
        self.error: str | None = None
        self._state = state
        self._signature: tuple[Any, ...] | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        await self.sync()
        if self.links and not self._state.settings.audio_url:
            log.warning("CAT_AUDIO_BASE_URL fehlt: Satelliten können Antworten nicht abholen")
        self._task = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        async with self._lock:
            await asyncio.gather(*(link.stop() for link in self.links.values()))
            self.links = {}

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(POLL_S)
            try:
                await self.sync()
            except Exception:
                log.exception("Abgleich der ESPHome-Satelliten fehlgeschlagen")

    async def sync(self) -> None:
        """Gleicht die Verbindungen mit dem Register ab. Unveränderte Geräte bleiben verbunden."""
        async with self._lock:
            signature = await asyncio.to_thread(self.store.signature)
            if signature == self._signature:
                return
            self._signature = signature
            try:
                wanted = await asyncio.to_thread(self._read)
                self.error = None
            except StoreError as exc:
                # Im Zweifel niemanden verbinden (wie bei satellites.yaml).
                wanted, self.error = {}, str(exc)
                log.warning("%s", exc)
            for device_id, link in list(self.links.items()):
                if wanted.get(device_id) != (link.device, link.key):
                    del self.links[device_id]
                    await link.stop()
            links = {}
            for device_id, (device, key) in wanted.items():
                link = self.links.get(device_id)
                if link is None:
                    link = DeviceLink(self._state, device, key, self.shelf)
                    link.start()
                links[device_id] = link
            self.links = links  # Reihenfolge wie im Register

    def _read(self) -> dict[str, tuple[EsphomeDevice, str | None]]:
        return {d.id: (d, self.store.key(d.id)) for d in self.store.load().values()}

    async def create(self, device: EsphomeDevice, key: str) -> None:
        if device.id in await asyncio.to_thread(self.store.load):
            raise StoreError("Diese ID gibt es schon.")
        await asyncio.to_thread(self.store.save, device, key)
        await self.sync()

    async def change(self, device_id: str, changes: dict[str, Any], key: str | None) -> None:
        device = replace(self.links[device_id].device, **changes)
        await asyncio.to_thread(self.store.save, device, key)
        await self.sync()

    async def rename_room(self, old: str, new: str) -> None:
        def move() -> None:
            for device in self.store.load().values():
                if device.room == old:
                    self.store.save(replace(device, room=new))

        await asyncio.to_thread(move)
        await self.sync()

    async def remove(self, device_id: str) -> bool:
        removed = await asyncio.to_thread(self.store.remove, device_id)
        await self.sync()
        return removed
