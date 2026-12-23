"""HTTP-Schnittstelle der Verwaltung: Übersicht, Geräte, Räume, Szenarien, Automationen,
Satelliten, Einstellungen, Protokoll und Neustart (docs/admin.md).

Alles hier verlangt die Anmeldung, jede Änderung zusätzlich den eigenen Ursprung und einen Eintrag
im Audit-Log. An openHAB ändert die Verwaltung nichts: Namen, Räume und Sperren gelten nur in Cat.
"""

import asyncio
import json
import os
import re
import signal
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from cat import __version__
from cat.agent.tools import ToolError
from cat.auth import require_auth
from cat.devices.commands import DeviceError, is_controllable
from cat.devices.models import DeviceSpec
from cat.devices.overrides import DeviceOverride
from cat.esphome.hub import EsphomeHub
from cat.plugins.openhab.automations import parse_rules
from cat.plugins.registry import AVAILABLE
from cat.satellites import KINDS, Satellite
from cat.settings_store import check
from cat.state import AppState

AUDIT_TAIL = 1024 * 1024  # so viel vom Ende des Protokolls wird gelesen
RESTART_GRACE_S = 20.0


def _same_origin(request: Request) -> None:
    if request.method == "GET":
        return
    origin = request.headers.get("origin")
    if origin is not None and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Fremder Ursprung")


router = APIRouter(prefix="/api", dependencies=[Depends(require_auth), Depends(_same_origin)])


def _state(request: Request) -> AppState:
    state: AppState = request.app.state.cat
    return state


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Übersicht ---


def restart_available() -> bool:
    """Nur im Container startet Docker Cat nach dem Beenden wieder (restart: unless-stopped)."""
    return Path("/.dockerenv").exists()


def _plugins(state: AppState) -> list[dict[str, Any]]:
    enabled = state.settings.enabled_plugins
    return [
        {
            "name": name,
            "enabled": name in enabled,
            "running": bool(state.plugins and state.plugins.running(name)),
        }
        for name in [*AVAILABLE, *(n for n in enabled if n not in AVAILABLE)]
    ]


@router.get("/admin/overview")
async def overview(request: Request) -> dict[str, Any]:
    state = _state(request)
    s = state.settings
    voice = state.voice
    budget = getattr(state.responder, "budget", None)
    specs = state.devices.specs
    problems = [
        *state.devices.errors,
        *(e for e in (state.settings_store.error, state.satellites.error) if e),
    ]
    return {
        "version": __version__,
        "started_at": state.started_at,
        "problems": problems,
        "devices": {
            "control": state.devices.control,
            "total": len(specs),
            "listed": sum(1 for d in specs if d.listed),
            "offline": sum(1 for d in specs if d.listed and state.devices.is_offline(d.id)),
            "backends": state.devices.backends,
        },
        "voice": {
            "enabled": voice is not None,
            "ready": bool(voice and voice.ready),
            "error": voice.error if voice else None,
        },
        "model": {"name": state.provider_state.name, "offline": state.provider_state.offline},
        "claude": {
            "enabled": budget is not None,
            "used": budget.used_today if budget else 0,
            "limit": budget.limit if budget else s.claude_daily_limit,
            "blocked": budget.blocked() if budget else None,
        },
        "plugins": _plugins(state),
        "pending_plugins": state.pending_plugins.list(),
        # Nur ob etwas gesetzt ist, nie der Wert.
        "secrets": [
            {"name": "CAT_PASSWORD", "set": s.password is not None},
            {"name": "CAT_SESSION_SECRET", "set": bool(s.session_secret)},
            {"name": "CAT_OPENHAB_TOKEN", "set": bool(s.openhab_token)},
            {"name": "CAT_HA_TOKEN", "set": bool(s.ha_token)},
        ],
        "lan_only": s.lan_only,
        "restart": {
            "available": restart_available(),
            "pending": len(state.settings_store.pending()),
        },
    }


@router.post("/admin/restart")
async def restart(request: Request) -> dict[str, bool]:
    if not restart_available():
        raise HTTPException(409, "Cat läuft nicht im Container. Bitte von Hand neu starten.")
    await _state(request).audit.record("restart", {}, "Neustart angefordert", source="ui")
    # Erst antworten, dann beenden. Hängt etwas beim Herunterfahren, beendet der Wecker hart:
    # Docker startet nur neu, was wirklich beendet ist.
    asyncio.get_running_loop().call_later(0.5, os.kill, os.getpid(), signal.SIGTERM)
    alarm = threading.Timer(RESTART_GRACE_S, os._exit, args=(0,))
    alarm.daemon = True
    alarm.start()
    return {"ok": True}


# --- Geräte und Räume ---


def _device_row(state: AppState, spec: DeviceSpec) -> dict[str, Any]:
    base = state.devices.base(spec.id) or spec
    own = state.devices.overrides.device(spec.id)
    return {
        **state.devices.info(spec).model_dump(),
        "item": spec.item,
        "backend": spec.backend,
        "source": "manual" if state.devices.is_explicit(spec.id) else "discovered",
        "listed": spec.listed,
        "locked": spec.locked,
        "can_control": is_controllable(spec.type),
        "base": {
            "name": base.name,
            "room": base.room,
            "type": base.type,
            "risk": base.effective_risk,
            "listed": base.listed,
        },
        "synonyms": base.synonyms,
        "override": own.model_dump(exclude_none=True),
    }


def _device(state: AppState, device_id: str) -> DeviceSpec:
    spec = next((s for s in state.devices.specs if s.id == device_id), None)
    if spec is None:
        raise HTTPException(404, "Dieses Gerät gibt es nicht (mehr).")
    return spec


@router.get("/admin/devices")
async def devices(request: Request) -> list[dict[str, Any]]:
    state = _state(request)
    return [_device_row(state, s) for s in state.devices.specs]


@router.put("/admin/devices/{device_id}")
async def edit_device(device_id: str, body: DeviceOverride, request: Request) -> dict[str, Any]:
    """Ersetzt die Anpassungen eines Geräts. Ein leerer Eintrag stellt das Original wieder her."""
    state = _state(request)
    spec = _device(state, device_id)
    base = state.devices.base(device_id) or spec
    if body.name:
        # Zwei gleiche Namen im selben Raum könnte Cat bei einem Befehl nicht unterscheiden.
        target = (body.room or state.devices.room_of(base)).lower()
        for other in state.devices.specs:
            if (
                other.id != device_id
                and other.name.lower() == body.name.lower()
                and other.room.lower() == target
            ):
                raise HTTPException(409, f"Im Raum „{other.room}“ heißt schon ein Gerät so.")
    try:
        await state.devices.set_override(device_id, body)
    except (ValueError, OSError) as exc:
        raise _save_failed(exc) from exc
    await state.audit.record(
        "device_edit",
        {"device": device_id, **body.model_dump(exclude_none=True)},
        "gespeichert",
        source="ui",
    )
    return _device_row(state, _device(state, device_id))


@router.post("/admin/devices/refresh")
async def refresh_devices(request: Request) -> dict[str, int]:
    """Liest die Geräteliste sofort neu aus openHAB (nur lesen)."""
    state = _state(request)
    if state.devices.rediscover is None:
        raise HTTPException(409, "openHAB ist nicht verbunden.")
    try:
        await state.devices.rediscover()
    except DeviceError as exc:
        raise HTTPException(502, str(exc)) from exc
    await state.emit(state.devices.list_event())
    return {"devices": len(state.devices.specs)}


class RoomRename(_Body):
    room: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=60)


@router.post("/admin/rooms/rename")
async def rename_room(body: RoomRename, request: Request) -> dict[str, bool]:
    """Benennt einen Raum in Cat um. Gibt es den neuen Namen schon, werden beide zusammengelegt."""
    state = _state(request)
    old, new = body.room, " ".join(body.name.split())
    if not new:
        raise HTTPException(422, "Bitte einen Namen eingeben.")
    hub: EsphomeHub | None = request.app.state.esphome
    satellites = [r for r in state.satellites.listing() if r["room"] == old]
    known = {s.room for s in state.devices.specs}
    if hub is not None:
        known |= {link.device.room for link in hub.links.values()}
    if not satellites and old not in known:
        raise HTTPException(404, "Diesen Raum gibt es nicht (mehr).")
    if old != new:
        try:
            await state.devices.rename_room(old, new)
            for row in satellites:
                sat = state.satellites.get(str(row["id"]))
                if sat is not None:
                    state.satellites.update(Satellite(sat.id, new, sat.name, sat.kind))
            if hub is not None:
                await hub.rename_room(old, new)
        except (ValueError, OSError) as exc:
            raise _save_failed(exc) from exc
        state.learner.rename_room(old, new)
        state.skills.rename_room(old, new)
        await state.assistant.rename_room(old, new)
        await state.audit.record(
            "room_rename", {"from": old, "to": new}, "gespeichert", source="ui"
        )
    return {"ok": True}


def _save_failed(exc: Exception) -> HTTPException:
    if isinstance(exc, OSError):
        return HTTPException(
            500, "Speichern fehlgeschlagen: Der Datenordner ist nicht beschreibbar."
        )
    return HTTPException(409, str(exc))


# --- Szenarien und Automationen ---


@router.get("/admin/scenes")
async def scenes(request: Request) -> list[dict[str, Any]]:
    book = _state(request).devices.scenes
    return [
        {"area": s.area, "number": s.number, "name": s.name, "trigger": s.trigger}
        for s in book.scenes
    ]


class SceneStart(_Body):
    trigger: str


@router.post("/admin/scenes/start")
async def start_scene(body: SceneStart, request: Request) -> dict[str, str]:
    state = _state(request)
    scene = next((s for s in state.devices.scenes.scenes if s.trigger == body.trigger), None)
    if scene is None:
        raise HTTPException(404, "Dieses Szenario gibt es nicht (mehr).")
    try:
        return {"message": await state.scenes.start(scene, source="ui")}
    except DeviceError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/admin/automations")
async def automations(request: Request) -> dict[str, Any]:
    """openHAB-Regeln, gleiche Grundnamen zusammengefasst. Nur lesen."""
    state = _state(request)
    openhab: Any = state.plugins.running("openhab") if state.plugins else None
    if openhab is None:
        return {"error": "openHAB ist nicht verbunden.", "automations": []}
    try:
        rules = parse_rules(await openhab.rules())
    except ToolError as exc:
        return {"error": str(exc), "automations": []}
    return {
        "error": None,
        "automations": [{"name": r.name, "count": r.count, "enabled": r.enabled} for r in rules],
    }


# --- Satelliten (die Liste liefert GET /api/satellites, ws/voice.py) ---


class SatelliteEdit(_Body):
    name: str = Field(min_length=1, max_length=60)
    room: str = Field(min_length=1, max_length=60)
    kind: str = "other"

    def build(self, satellite_id: str) -> Satellite:
        name, room = " ".join(self.name.split()), " ".join(self.room.split())
        if not name or not room or self.kind not in KINDS:
            raise HTTPException(422, "Bitte Name und Raum angeben.")
        return Satellite(satellite_id, room, name, self.kind)


def _free_id(name: str, taken: set[str]) -> str:
    folded = name.lower()
    for umlaut, plain in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        folded = folded.replace(umlaut, plain)
    base = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:36].strip("-") or "satellit"
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def _satellite(state: AppState, satellite_id: str) -> Satellite:
    satellite = state.satellites.get(satellite_id)
    if satellite is None:
        raise HTTPException(404, "Diesen Satelliten gibt es nicht (mehr).")
    return satellite


@router.post("/satellites")
async def create_satellite(body: SatelliteEdit, request: Request) -> dict[str, str]:
    """Legt einen Satelliten an. Das Token steht nur in dieser einen Antwort."""
    state = _state(request)
    taken = {str(r["id"]) for r in state.satellites.listing()}
    satellite = body.build(_free_id(body.name, taken))
    try:
        token = state.satellites.create(satellite)
    except (ValueError, OSError) as exc:
        raise _save_failed(exc) from exc
    params = {"id": satellite.id, "room": satellite.room}
    await state.audit.record("satellite_create", params, "angelegt", source="ui")
    return {"id": satellite.id, "token": token}


@router.patch("/satellites/{satellite_id}")
async def edit_satellite(
    satellite_id: str, body: SatelliteEdit, request: Request
) -> dict[str, bool]:
    state = _state(request)
    _satellite(state, satellite_id)
    satellite = body.build(satellite_id)
    try:
        state.satellites.update(satellite)
    except (ValueError, OSError) as exc:
        raise _save_failed(exc) from exc
    params = {"id": satellite_id, "name": satellite.name, "room": satellite.room}
    await state.audit.record("satellite_edit", params, "gespeichert", source="ui")
    return {"ok": True}


@router.post("/satellites/{satellite_id}/token")
async def rotate_token(satellite_id: str, request: Request) -> dict[str, str]:
    state = _state(request)
    _satellite(state, satellite_id)
    try:
        token = await state.satellites.rotate(satellite_id)
    except (ValueError, OSError) as exc:
        raise _save_failed(exc) from exc
    await state.audit.record("satellite_token", {"id": satellite_id}, "erneuert", source="ui")
    return {"id": satellite_id, "token": token}


@router.delete("/satellites/{satellite_id}")
async def delete_satellite(satellite_id: str, request: Request) -> dict[str, bool]:
    state = _state(request)
    _satellite(state, satellite_id)
    try:
        await state.satellites.remove(satellite_id)
    except (ValueError, OSError) as exc:
        raise _save_failed(exc) from exc
    await state.audit.record("satellite_delete", {"id": satellite_id}, "entfernt", source="ui")
    return {"ok": True}


class Announcement(_Body):
    text: str = Field(min_length=1, max_length=300)


@router.post("/satellites/{satellite_id}/announce")
async def announce(satellite_id: str, body: Announcement, request: Request) -> dict[str, bool]:
    """Spricht einen Satz über den Satelliten (zum Testen oder als Durchsage)."""
    state = _state(request)
    satellite = _satellite(state, satellite_id)
    link = state.satellites.links.get(satellite_id)
    if link is None:
        raise HTTPException(409, f"„{satellite.name or satellite.id}“ ist nicht verbunden.")
    try:
        spoken = await link.announce(body.text)
    except Exception as exc:
        raise HTTPException(502, "Die Durchsage ist fehlgeschlagen.") from exc
    if not spoken:
        raise HTTPException(409, "Dort läuft gerade ein Gespräch. Bitte gleich noch einmal.")
    params = {"id": satellite_id, "text": body.text}
    await state.audit.record("satellite_announce", params, "gesprochen", source="ui")
    return {"ok": True}


# --- Einstellungen ---


@router.get("/admin/settings")
async def settings_list(request: Request) -> dict[str, Any]:
    store = _state(request).settings_store
    return {"error": store.error, "fields": store.listing()}


class SettingsEdit(_Body):
    values: dict[str, Any] = Field(default_factory=dict)
    reset: list[str] = Field(default_factory=list)  # zurück auf den Wert der .env
    password: str | None = None


def _check_password(state: AppState, password: str | None, request: Request) -> None:
    """Mehr Steuerung nur mit Passwort: Ein offen gelassener Browser reicht dafür nicht."""
    if not password:
        raise HTTPException(403, "Bitte das Passwort eingeben, damit Cat mehr schalten darf.")
    key = request.client.host if request.client else "unknown"
    if (wait := state.auth.limiter.retry_after(key)) > 0:
        raise HTTPException(429, f"Zu viele Versuche. Bitte in {int(wait) + 1} s erneut probieren.")
    if not state.auth.check_password(password):
        state.auth.limiter.record_failure(key)
        raise HTTPException(403, "Falsches Passwort.")
    state.auth.limiter.reset(key)


async def _apply_live(state: AppState, keys: list[str]) -> None:
    """Dienste, die sich einen Wert beim Start gemerkt haben, bekommen den neuen."""
    s = state.settings
    if "device_control" in keys:
        await state.devices.set_control(s.device_control)
    if "context_ttl_s" in keys:
        state.devices.context_ttl_s = s.context_ttl_s
    if "learn" in keys:
        state.learner.enabled = s.learn
    if "filler" in keys:
        state.fillers.enabled = s.filler
    budget = getattr(state.responder, "budget", None)
    if "claude_daily_limit" in keys and budget is not None:
        budget.limit = s.claude_daily_limit


@router.patch("/admin/settings")
async def settings_edit(body: SettingsEdit, request: Request) -> dict[str, Any]:
    state = _state(request)
    store = state.settings_store
    known = {f["key"] for f in store.listing()}
    try:
        if unknown := set(body.reset) - known:
            raise ValueError(f"Die Einstellung '{min(unknown)}' lässt sich hier nicht ändern")
        values = {k: check(k, v) for k, v in body.values.items() if k not in body.reset}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    changes = {**values, **{k: None for k in body.reset}}
    if store.loosens(changes):
        _check_password(state, body.password, request)
    try:
        live = store.save(values, body.reset)
    except (ValueError, OSError) as exc:
        raise _save_failed(exc) from exc
    await _apply_live(state, live)
    await state.audit.record(
        "settings_edit", {**values, "zurückgesetzt": body.reset}, "gespeichert", source="ui"
    )
    return {"error": None, "fields": store.listing()}


# --- Protokoll ---


def _tail(path: Path) -> list[dict[str, Any]]:
    """Die letzten Einträge, neueste zuerst. Kaputte Zeilen werden übersprungen."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - AUDIT_TAIL))
            raw = fh.read()
    except FileNotFoundError:
        return []
    rows = []
    for line in reversed(raw.splitlines()):
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # angeschnittene erste Zeile
        if isinstance(entry, dict):
            rows.append(entry)
    return rows


@router.get("/admin/audit")
async def audit(
    request: Request, q: str = "", source: str = "", failed: bool = False, limit: int = 200
) -> dict[str, Any]:
    state = _state(request)
    rows = await asyncio.to_thread(_tail, state.settings.audit_file)
    sources = sorted({str(r.get("source")) for r in rows})
    needle = q.strip().lower()
    names = {s.id: s.name for s in state.devices.specs}
    found = []
    for row in rows:
        if source and row.get("source") != source or failed and row.get("ok"):
            continue
        params = row.get("params")
        device = params.get("device") if isinstance(params, dict) else None
        name = names.get(device) if isinstance(device, str) else None
        entry = {**row, "device_name": name}
        if needle and needle not in json.dumps(entry, ensure_ascii=False).lower():
            continue
        found.append(entry)
        if len(found) >= max(1, min(limit, 500)):
            break
    return {"entries": found, "sources": sources, "now": time.time()}
