"""Einstellungen und Messwerte des Geräts (Lautstärke, Stummschaltung, LED-Ring, Updates, ...)."""

from collections.abc import Callable
from typing import Any

from aioesphomeapi import (
    APIClient,
    BinarySensorInfo,
    ButtonInfo,
    EntityCategory,
    EntityInfo,
    EntityState,
    MediaPlayerCommand,
    MediaPlayerEntityState,
    MediaPlayerInfo,
    NumberInfo,
    SelectInfo,
    SensorInfo,
    SwitchInfo,
    TextSensorInfo,
    UpdateCommand,
    UpdateInfo,
    UpdateState,
)

# Andere Arten (Licht, Kamera, Text, ...) zeigt Cat nicht an.
KINDS: dict[type[EntityInfo], str] = {
    SwitchInfo: "switch",
    NumberInfo: "number",
    SelectInfo: "select",
    ButtonInfo: "button",
    SensorInfo: "sensor",
    BinarySensorInfo: "binary_sensor",
    TextSensorInfo: "text_sensor",
    MediaPlayerInfo: "media_player",
    UpdateInfo: "update",
}
_CATEGORIES = {EntityCategory.CONFIG: "config", EntityCategory.DIAGNOSTIC: "diagnostic"}


class EntityError(ValueError):
    """Wert passt nicht zur Einstellung (Text ist für den Nutzer gedacht)."""


class DeviceOffline(RuntimeError):
    """Das Gerät ist gerade nicht verbunden oder antwortet nicht (Text für den Nutzer)."""


def entity_key(entity: EntityInfo | EntityState) -> str:
    """Eindeutig im Gerät: Unterabteilungen eines Geräts zählen ihre Schlüssel getrennt."""
    return f"{entity.device_id}-{entity.key}"


def describe(info: EntityInfo, state: EntityState | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": entity_key(info),
        "type": KINDS[type(info)],
        "name": info.name,
        "category": _CATEGORIES.get(info.entity_category) if info.entity_category else None,
        "state": None,
    }
    if isinstance(info, NumberInfo):
        out |= {"min": info.min_value, "max": info.max_value, "step": info.step}
    if isinstance(info, NumberInfo | SensorInfo):
        out["unit"] = info.unit_of_measurement or None
    if isinstance(info, SelectInfo):
        out["options"] = list(info.options)
    if state is None or getattr(state, "missing_state", False):
        return out
    if isinstance(state, MediaPlayerEntityState):
        out["state"] = state.state.name.lower() if state.state is not None else None
        out |= {"volume": round(state.volume, 3), "muted": state.muted}
    elif isinstance(state, UpdateState):
        out["state"] = "installing" if state.in_progress else "idle"
        out |= {
            "current_version": state.current_version,
            "latest_version": state.latest_version,
            "progress": state.progress if state.has_progress else None,
        }
    else:
        out["state"] = getattr(state, "state", None)
    return out


def _number(value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise EntityError(f"Erwartet wird eine Zahl von {low:g} bis {high:g}.")
    return float(value)


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise EntityError("Erwartet wird true oder false.")
    return value


def command(client: APIClient, info: EntityInfo, value: Any) -> Callable[[], None]:
    """Prüft den Wert und gibt den fertigen Befehl zurück (EntityError, wenn er nicht passt)."""
    key, device = info.key, info.device_id
    if isinstance(info, SwitchInfo):
        on = _flag(value)
        return lambda: client.switch_command(key, on, device_id=device)
    if isinstance(info, NumberInfo):
        number = _number(value, info.min_value, info.max_value)
        return lambda: client.number_command(key, number, device_id=device)
    if isinstance(info, SelectInfo):
        if value not in info.options:
            raise EntityError("Diese Auswahl kennt das Gerät nicht.")
        return lambda: client.select_command(key, value, device_id=device)
    if isinstance(info, ButtonInfo):
        return lambda: client.button_command(key, device_id=device)
    if isinstance(info, UpdateInfo):
        commands = {"install": UpdateCommand.INSTALL, "check": UpdateCommand.CHECK}
        if not isinstance(value, str) or value not in commands:
            raise EntityError("Erwartet wird 'install' oder 'check'.")
        return lambda: client.update_command(key, commands[value], device_id=device)
    if isinstance(info, MediaPlayerInfo) and isinstance(value, dict) and len(value) == 1:
        if "volume" in value:
            volume = _number(value["volume"], 0, 1)
            return lambda: client.media_player_command(key, volume=volume, device_id=device)
        if "muted" in value:
            action = MediaPlayerCommand.MUTE if _flag(value["muted"]) else MediaPlayerCommand.UNMUTE
            return lambda: client.media_player_command(key, command=action, device_id=device)
    raise EntityError("Dieser Wert lässt sich nicht setzen.")
