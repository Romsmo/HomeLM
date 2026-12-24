"""Yamaha MusicCast (Yamaha Extended Control): Lautstärke und Zustand der Anlage im Heimnetz.

Nur vier Aufrufe: Gerätedaten und Status lesen, Lautstärke setzen, einschalten.
"""

from dataclasses import dataclass
from typing import Any

import aiohttp

TIMEOUT = aiohttp.ClientTimeout(total=4)


class AmpError(RuntimeError):
    """Text für den Nutzer."""


@dataclass(frozen=True)
class AmpStatus:
    on: bool
    source: str
    volume: float  # 0 bis 100
    muted: bool


class MusicCast:
    def __init__(self, session: aiohttp.ClientSession, host: str) -> None:
        self._session = session
        self._base = f"http://{host}/YamahaExtendedControl/v1"
        self._top = 0

    async def _get(self, path: str, **params: Any) -> dict[str, Any]:
        try:
            async with self._session.get(
                f"{self._base}/{path}", params=params, timeout=TIMEOUT
            ) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as exc:
            raise AmpError("Die Anlage antwortet nicht.") from exc
        if not isinstance(data, dict) or data.get("response_code") != 0:
            raise AmpError("Die Anlage nimmt den Befehl nicht an.")
        return data

    async def model(self) -> str:
        return str((await self._get("system/getDeviceInfo")).get("model_name", "MusicCast"))

    async def status(self) -> AmpStatus:
        data = await self._get("main/getStatus")
        self._top = int(data.get("max_volume") or 100)
        return AmpStatus(
            on=data.get("power") == "on",
            source=str(data.get("input", "")),
            volume=100 * float(data.get("volume", 0)) / self._top,
            muted=bool(data.get("mute")),
        )

    async def set_volume(self, percent: float) -> None:
        if not self._top:
            await self.status()
        await self._get("main/setVolume", volume=round(percent * self._top / 100))

    async def power_on(self) -> None:
        await self._get("main/setPower", power="on")
