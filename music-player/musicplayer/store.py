"""Wo Musik läuft: Anlagen im Haus und die Standardausgabe (config.json im Datenordner)."""

import json
import logging
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from musicplayer.files import write_atomic
from musicplayer.player import Output
from musicplayer.wish import flat

log = logging.getLogger("musicplayer")

ECHO = "echo"  # ein Echo holt sich den Ton als Stream, Cat schaltet ihn dort ein
AIRPLAY_MODES = ("auto", "1", "1auth", "2")
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")


@dataclass(frozen=True)
class Amp:
    """Eine Anlage mit AirPlay, z. B. der Yamaha im Wohnzimmer."""

    id: str
    name: str
    host: str
    room: str = ""
    mode: str = "auto"
    start_volume: int = 25  # Prozent, wenn sie vorher aus war
    max_volume: int = 60  # Prozent, darüber geht der Player nie

    def output(self) -> Output:
        return Output("airplay", self.host, self.mode, self.start_volume, self.max_volume)


@dataclass(frozen=True)
class MusicConfig:
    amps: tuple[Amp, ...] = ()
    default: str = ECHO  # ECHO oder die id einer Anlage

    def amp(self, amp_id: str) -> Amp | None:
        return next((a for a in self.amps if a.id == amp_id), None)


def _percent(raw: Any, name: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 100:
        raise ValueError(f"{name}: Erlaubt ist 1 bis 100")
    return raw


def parse_config(raw: dict[str, Any]) -> MusicConfig:
    """Prüft Eingaben. Wirft ValueError mit deutscher Meldung."""
    amps: list[Amp] = []
    for row in raw.get("amps") or []:
        name = " ".join(str(row.get("name", "")).split())
        host = str(row.get("host", "")).strip()
        if not name or len(name) > 40:
            raise ValueError("Die Anlage braucht einen Namen (höchstens 40 Zeichen)")
        if not _HOST.fullmatch(host):
            raise ValueError(f"{name}: Das ist keine Adresse im Heimnetz")
        amp_id = str(row.get("id") or "") or re.sub(r"[^a-z0-9]+", "-", flat(name)).strip("-")
        if not re.fullmatch(r"[a-z0-9-]{1,40}", amp_id) or amp_id == ECHO:
            raise ValueError(f"{name}: Bitte einen anderen Namen wählen")
        mode = str(row.get("mode", "auto"))
        if mode not in AIRPLAY_MODES:
            raise ValueError(f"{name}: Diesen AirPlay-Weg gibt es nicht")
        top = _percent(row.get("max_volume", 60), "Höchste Lautstärke")
        start = _percent(row.get("start_volume", 25), "Lautstärke beim Einschalten")
        if start > top:
            raise ValueError(f"{name}: Die Startlautstärke liegt über der höchsten Lautstärke")
        room = " ".join(str(row.get("room") or "").split())[:60]
        amps.append(Amp(amp_id, name, host, room, mode, start, top))
    if len({a.id for a in amps}) != len(amps):
        raise ValueError("Zwei Anlagen haben denselben Namen")
    known = {ECHO, *(a.id for a in amps)}
    default = str(raw.get("default") or ECHO)
    if default not in known:
        raise ValueError("Diese Musikausgabe gibt es nicht")
    return MusicConfig(tuple(amps), default)


class MusicStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self.error: str | None = None
        self.config = MusicConfig()
        try:
            self.config = parse_config(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            self.error = "config.json ist unlesbar, die Anlagen fehlen."
            log.warning("%s (%s)", self.error, exc)

    def save(self, config: MusicConfig) -> None:
        write_atomic(self._path, json.dumps(asdict(config), ensure_ascii=False, indent=1))
        self.config, self.error = config, None


def first_amp(store: MusicStore, host: str, name: str) -> str:
    """Trägt die Anlage als Standard ein. Eigene Einstellungen des Nutzers bleiben, wie sie sind."""
    if store.error or store.config != MusicConfig():
        return "Es ist schon etwas eingestellt, die Anlage wurde nicht eingetragen."
    config = parse_config({"amps": [{"name": name, "host": host}]})
    store.save(replace(config, default=config.amps[0].id))
    return f"{name} ({host}) ist eingetragen und die Standardausgabe."
