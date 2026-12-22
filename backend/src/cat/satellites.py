"""Satelliten-Register: Anmeldung per Token, fester Raum je Satellit.

`data/config/satellites.yaml` enthält nur Hashes, nie Klartext-Tokens:

    satellites:
      - {id: kueche-pi, room: Küche, token_sha256: <hex>, name: Küche, kind: pi}

`name` und `kind` sind optional. Neue Satelliten legt die Verwaltung (docs/admin.md) oder
`scripts/satellite_token.py` an; das Token ist genau einmal zu sehen.
"""

import hashlib
import hmac
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from cat.auth import LoginLimiter
from cat.files_atomic import write_atomic

log = logging.getLogger("cat.satellites")

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


# Bauart, nur für Anzeige und Anleitung in der Verwaltung
KINDS = ("pi", "other")
_HEADER = "# Registrierte Satelliten (nur Hashes, keine Tokens), gepflegt von Cats Verwaltung\n"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Satellite:
    id: str
    room: str
    name: str = ""
    kind: str = "other"


@dataclass(eq=False)
class SatelliteLink:
    """Die offene Verbindung eines Satelliten: trennen, umziehen, Durchsage."""

    close: Callable[[], Awaitable[None]]
    set_room: Callable[[str], None]
    announce: Callable[[str], Awaitable[bool]]


@dataclass
class SatelliteRegistry:
    satellites: dict[str, tuple[Satellite, str]] = field(default_factory=dict)  # id -> (sat, hash)
    error: str | None = None
    connected: dict[str, float] = field(default_factory=dict)  # id -> verbunden seit
    links: dict[str, SatelliteLink] = field(default_factory=dict)
    last_seen: dict[str, float] = field(default_factory=dict)  # seit dem Start von Cat
    limiter: LoginLimiter = field(default_factory=lambda: LoginLimiter(10, 60.0))
    path: Path | None = None
    _stamp: tuple[int, int] | None = None  # (Änderungszeit, Größe) beim letzten Einlesen

    @classmethod
    def load(cls, path: Path) -> "SatelliteRegistry":
        registry = cls(path=path)
        registry._read()
        return registry

    def _signature(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat() if self.path else None
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size) if stat else None

    def _refresh(self) -> None:
        """Neue oder geänderte Satelliten gelten sofort, ohne Neustart von Cat."""
        if self._signature() != self._stamp:
            self._read()

    def _read(self) -> None:
        path = self.path
        self.satellites = {}
        self.error = None
        self._stamp = self._signature()
        if path is None or not path.is_file():
            return
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            entries = raw.get("satellites", []) if isinstance(raw, dict) else None
            if not isinstance(entries, list):
                raise ValueError("Erwartet wird eine Liste unter 'satellites:'")
            for entry in entries:
                sid, room = str(entry["id"]), str(entry["room"]).strip()
                digest = str(entry["token_sha256"]).lower()
                if not _ID.match(sid) or not room or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ValueError(f"Ungültiger Eintrag für '{sid}'")
                if sid in self.satellites:
                    raise ValueError(f"Doppelte id '{sid}'")
                name = str(entry.get("name") or "").strip()
                kind = str(entry.get("kind") or "other")
                kind = kind if kind in KINDS else "other"
                self.satellites[sid] = (Satellite(sid, room, name, kind), digest)
        except (yaml.YAMLError, ValueError, KeyError, TypeError) as exc:
            # Fail closed: eine kaputte Datei lässt keinen Satelliten herein.
            self.satellites.clear()
            self.error = f"satellites.yaml: {exc}"
            log.warning("%s", self.error)

    def authenticate(self, token: str, source: str = "?") -> Satellite | None:
        """Gibt den Satelliten zu einem gültigen Token zurück. Nach vielen Fehlversuchen von
        derselben Quelle wird kurz gesperrt."""
        if self.limiter.retry_after(source) > 0:
            return None
        self._refresh()
        candidate = hash_token(token)
        match: Satellite | None = None
        for satellite, digest in self.satellites.values():  # immer alle prüfen: gleiche Laufzeit
            if hmac.compare_digest(candidate, digest):
                match = satellite
        if match is None:
            self.limiter.record_failure(source)
            return None
        self.limiter.reset(source)
        return match

    def mark_connected(self, satellite: Satellite, link: SatelliteLink) -> None:
        self.connected[satellite.id] = self.last_seen[satellite.id] = time.time()
        self.links[satellite.id] = link

    def mark_disconnected(self, satellite: Satellite, link: SatelliteLink) -> None:
        # Hat sich der Satellit schon neu verbunden, gilt die neue Verbindung.
        if self.links.get(satellite.id) is link:
            del self.links[satellite.id]
            self.connected.pop(satellite.id, None)
            self.last_seen[satellite.id] = time.time()

    # --- Verwaltung ---

    def get(self, satellite_id: str) -> Satellite | None:
        self._refresh()
        entry = self.satellites.get(satellite_id)
        return entry[0] if entry else None

    def _write(self) -> None:
        if self.path is None:
            raise ValueError("Kein Satelliten-Register eingerichtet")
        rows = [
            {
                "id": s.id,
                "room": s.room,
                "token_sha256": digest,
                **({"name": s.name} if s.name else {}),
                "kind": s.kind,
            }
            for s, digest in self.satellites.values()
        ]
        body = yaml.safe_dump({"satellites": rows}, allow_unicode=True, sort_keys=False)
        write_atomic(self.path, _HEADER + body)
        self._stamp = self._signature()

    def _require_readable(self) -> None:
        self._refresh()
        if self.error:
            # Nie eine kaputte Datei überschreiben: darin stehen noch die anderen Satelliten.
            raise ValueError(f"{self.error}. Bitte zuerst die Datei korrigieren.")

    def create(self, satellite: Satellite) -> str:
        """Legt einen Satelliten an und gibt sein Token zurück (nur jetzt lesbar)."""
        self._require_readable()
        if not _ID.match(satellite.id):
            raise ValueError("Die Kennung darf nur a-z, 0-9, - und _ enthalten (max. 40 Zeichen)")
        if satellite.id in self.satellites:
            raise ValueError(f"Den Satelliten '{satellite.id}' gibt es schon")
        token = secrets.token_urlsafe(32)
        self.satellites[satellite.id] = (satellite, hash_token(token))
        self._write()
        return token

    def update(self, satellite: Satellite) -> None:
        """Name, Raum oder Bauart ändern. Ein neuer Raum gilt sofort, auch bei Verbindung."""
        self._require_readable()
        _, digest = self.satellites[satellite.id]
        self.satellites[satellite.id] = (satellite, digest)
        self._write()
        if link := self.links.get(satellite.id):
            link.set_room(satellite.room)

    async def rotate(self, satellite_id: str) -> str:
        """Neues Token. Das alte ist sofort ungültig, eine offene Verbindung wird getrennt."""
        self._require_readable()
        satellite, _ = self.satellites[satellite_id]
        token = secrets.token_urlsafe(32)
        self.satellites[satellite_id] = (satellite, hash_token(token))
        self._write()
        await self._kick(satellite_id)
        return token

    async def remove(self, satellite_id: str) -> None:
        self._require_readable()
        del self.satellites[satellite_id]
        self._write()
        await self._kick(satellite_id)
        self.last_seen.pop(satellite_id, None)

    async def _kick(self, satellite_id: str) -> None:
        if link := self.links.get(satellite_id):
            try:
                await link.close()
            except Exception:
                log.info("Verbindung von %s war schon beendet", satellite_id)

    def listing(self) -> list[dict[str, object]]:
        self._refresh()
        return [
            {
                "id": sat.id,
                "room": sat.room,
                "name": sat.name or sat.id,
                "kind": sat.kind,
                "last_seen": self.last_seen.get(sat.id),
                "connected": sat.id in self.connected,
                "since": self.connected.get(sat.id),
            }
            for sat, _ in self.satellites.values()
        ]
