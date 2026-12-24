"""Was die Seiten der Verwaltung und die Fehlerhilfe mit Claude gemeinsam brauchen: Überblick,
Neustart, Einstellungen anwenden (docs/admin.md)."""

import asyncio
import os
import signal
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cat import __version__
from cat.devices.models import DeviceSpec
from cat.devices.overrides import DeviceOverride
from cat.plugins.registry import AVAILABLE

if TYPE_CHECKING:
    from cat.state import AppState

RESTART_GRACE_S = 20.0


def restart_available() -> bool:
    """Nur im Container startet Docker Cat nach dem Beenden wieder (restart: unless-stopped)."""
    return Path("/.dockerenv").exists()


def restart_soon() -> None:
    """Beendet Cat gleich, Docker startet es wieder. Nur aufrufen, wenn `restart_available()`."""
    # Erst antworten, dann beenden. Hängt etwas beim Herunterfahren, beendet der Wecker hart:
    # Docker startet nur neu, was wirklich beendet ist.
    asyncio.get_running_loop().call_later(0.5, os.kill, os.getpid(), signal.SIGTERM)
    alarm = threading.Timer(RESTART_GRACE_S, os._exit, args=(0,))
    alarm.daemon = True
    alarm.start()


def _plugins(state: "AppState") -> list[dict[str, Any]]:
    enabled = state.settings.enabled_plugins
    return [
        {
            "name": name,
            "enabled": name in enabled,
            "running": bool(state.plugins and state.plugins.running(name)),
        }
        for name in [*AVAILABLE, *(n for n in enabled if n not in AVAILABLE)]
    ]


def overview_of(state: "AppState") -> dict[str, Any]:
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


def name_clash(state: "AppState", spec: DeviceSpec, change: DeviceOverride) -> str | None:
    """Zwei gleiche Namen im selben Raum könnte Cat bei einem Befehl nicht unterscheiden."""
    if not change.name:
        return None
    base = state.devices.base(spec.id) or spec
    target = (change.room or state.devices.room_of(base)).lower()
    for other in state.devices.specs:
        if (
            other.id != spec.id
            and other.name.lower() == change.name.lower()
            and other.room.lower() == target
        ):
            return f"Im Raum „{other.room}“ heißt schon ein Gerät so."
    return None


async def apply_live(state: "AppState", keys: list[str]) -> None:
    """Dienste, die sich einen Wert beim Start gemerkt haben, bekommen den neuen."""
    s = state.settings
    if "device_control" in keys:
        await state.devices.set_control(s.device_control)
    if "context_ttl_s" in keys:
        state.devices.context_ttl_s = s.context_ttl_s
    if "learn" in keys:
        state.learner.enabled = s.learn
    if "music_duck" in keys:
        state.music.duck_changed()
    if "filler" in keys:
        state.fillers.enabled = s.filler
    budget = getattr(state.responder, "budget", None)
    if "claude_daily_limit" in keys and budget is not None:
        budget.limit = s.claude_daily_limit
