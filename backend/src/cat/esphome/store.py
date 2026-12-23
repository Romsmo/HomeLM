"""Register der ESPHome-Satelliten.

`data/config/esphome.yaml` enthält Name, Raum und Adresse, keine Geheimnisse:

    devices:
      - {id: kueche-dot, name: Echo Dot, room: Küche, host: 192.168.0.60, port: 6053}

Der Geräteschlüssel (Base64, 32 Bytes) liegt je Gerät in `data/config/esphome-keys/<id>.key`, nur
für den Besitzer lesbar. Er wird nie über die API zurückgegeben und nie geloggt.
"""

import base64
import binascii
import ipaddress
import logging
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from cat.lan import is_private_host

log = logging.getLogger("cat.esphome")

DEFAULT_PORT = 6053
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_HEADER = "# ESPHome-Satelliten (docs/echo-dot.md). Die Schlüssel liegen in esphome-keys/.\n"


class StoreError(ValueError):
    """Eingabe ungültig (Text ist für den Nutzer gedacht)."""


@dataclass(frozen=True)
class EsphomeDevice:
    id: str
    name: str
    room: str
    host: str
    port: int = DEFAULT_PORT


def check_device(device: EsphomeDevice) -> EsphomeDevice:
    if not _ID.fullmatch(device.id):
        raise StoreError("Die ID darf nur a-z, 0-9, - und _ enthalten (höchstens 40 Zeichen).")
    name, room, host = device.name.strip(), device.room.strip(), device.host.strip()
    if not room or len(room) > 60:
        raise StoreError("Bitte einen Raum angeben (höchstens 60 Zeichen).")
    if len(name) > 60:
        raise StoreError("Der Name ist zu lang (höchstens 60 Zeichen).")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        raise StoreError("Bitte die feste IP-Adresse des Geräts angeben.") from None
    if not is_private_host(host):
        # Mikrofon-Audio und Antworten bleiben im Haus.
        raise StoreError("Die Adresse muss im Heimnetz liegen.")
    if not 1 <= device.port <= 65535:
        raise StoreError("Der Port muss zwischen 1 und 65535 liegen.")
    return replace(device, name=name or device.id, room=room, host=host)


def check_key(key: str) -> str:
    key = key.strip()
    try:
        raw = base64.b64decode(key, validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != 32 or not any(raw):
        raise StoreError("Der Geräteschlüssel muss 32 Bytes in Base64 sein (44 Zeichen).")
    return key


def _write_private(path: Path, text: str, mode: int) -> None:
    """Schreibt erst daneben und tauscht dann aus: nie eine halbe Datei, nie zu offene Rechte."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w", -1, "utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


class DeviceStore:
    def __init__(self, path: Path, keys_dir: Path) -> None:
        self._path = path
        self._keys = keys_dir

    def load(self) -> dict[str, EsphomeDevice]:
        """Alle Geräte. Eine kaputte Datei ergibt einen StoreError (und verbindet niemanden)."""
        try:
            raw = yaml.safe_load(self._path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            return {}
        except (OSError, yaml.YAMLError) as exc:
            raise StoreError(f"esphome.yaml ist nicht lesbar: {exc}") from exc
        entries = raw.get("devices", []) if isinstance(raw, dict) else None
        if not isinstance(entries, list):
            raise StoreError("esphome.yaml: Erwartet wird eine Liste unter 'devices:'")
        devices: dict[str, EsphomeDevice] = {}
        for entry in entries:
            try:
                device = EsphomeDevice(
                    id=str(entry["id"]),
                    name=str(entry.get("name") or entry["id"]),
                    room=str(entry["room"]),
                    host=str(entry["host"]),
                    port=int(entry.get("port", DEFAULT_PORT)),
                )
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise StoreError(f"esphome.yaml: unvollständiger Eintrag ({exc})") from exc
            device = check_device(device)
            if device.id in devices:
                raise StoreError(f"esphome.yaml: doppelte ID '{device.id}'")
            devices[device.id] = device
        return devices

    def signature(self) -> tuple[Any, ...]:
        """Ändert sich, sobald Liste oder Schlüssel auf der Platte geändert wurden."""
        found = []
        for path in [self._path, *sorted(self._keys.glob("*.key"))]:
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append((path.name, stat.st_mtime_ns, stat.st_size))
        return tuple(found)

    def key(self, device_id: str) -> str | None:
        try:
            return check_key((self._keys / f"{device_id}.key").read_text(encoding="utf-8"))
        except (OSError, StoreError):
            return None

    def save(self, device: EsphomeDevice, key: str | None = None) -> EsphomeDevice:
        """Legt ein Gerät an oder ersetzt es. Ohne `key` bleibt der bisherige Schlüssel."""
        device = check_device(device)
        if key is not None:
            key = check_key(key)
        devices = self.load()
        devices[device.id] = device
        if key is not None:
            _write_private(self._keys / f"{device.id}.key", key + "\n", 0o600)
        self._write(devices)
        return device

    def remove(self, device_id: str) -> bool:
        devices = self.load()
        if devices.pop(device_id, None) is None:
            return False
        self._write(devices)
        (self._keys / f"{device_id}.key").unlink(missing_ok=True)
        return True

    def _write(self, devices: dict[str, EsphomeDevice]) -> None:
        body = yaml.safe_dump(
            {"devices": [asdict(d) for d in devices.values()]}, allow_unicode=True, sort_keys=False
        )
        _write_private(self._path, _HEADER + body, 0o644)
