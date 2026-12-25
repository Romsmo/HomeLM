"""Leiserstellen am Echo selbst (Musik und Radio, die er abspielt).

Das macht dort die Software des Geräts, sie hat dafür einen Regler in Dezibel. Ist das Leiserstellen
in Cat aus, steht er auf 0: So versteht techo5 "gar nicht leiser", auch wenn es als Bereich nur
-40 bis -3 nennt. Den Wert davor merkt sich Cat, auch über einen Neustart hinweg.
"""

import json
import logging
from typing import TYPE_CHECKING, Any

from aioesphomeapi import APIConnectionError

from cat.esphome.entities import DeviceOffline, EntityError
from cat.files_atomic import write_atomic

if TYPE_CHECKING:
    from cat.esphome.link import DeviceLink
    from cat.state import AppState

log = logging.getLogger("cat.music")

LEVEL = "media_duck_level"  # so heißt der Regler bei techo5


class EchoDucking:
    def __init__(self, state: "AppState") -> None:
        self._state = state
        self._path = state.settings.data_dir / "config" / "echo-ducking.json"
        self._before: dict[str, float] = {}  # Gerät -> Wert vor dem Ausschalten
        self._asked: set[str] = set()  # Geräte, die seit dem Start die 0 bekommen haben
        try:
            raw: Any = json.loads(self._path.read_text(encoding="utf-8"))
            self._before = {str(k): float(v) for k, v in raw.items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            log.warning("%s ist unlesbar: %s", self._path.name, exc)

    def apply_all(self) -> None:
        hub = self._state.esphome
        for link in hub.links.values() if hub else ():
            self.apply(link)

    def apply(self, link: "DeviceLink") -> None:
        """Bringt den Regler auf den gewünschten Stand. Auch, wenn das Gerät ihn neu meldet."""
        name = link.device.id
        try:
            now = link.setting(LEVEL)
            if now is None:
                return  # noch nicht gemeldet
            if self._state.settings.music_duck:
                self._asked.discard(name)
                if name in self._before:
                    link.choose(LEVEL, self._before[name])
                    del self._before[name]
                    self._save()
                return
            most = min(0.0, link.limits(LEVEL)[1])
            if now < most or (now < 0 and name not in self._asked):
                self._asked.add(name)
                if now < most or name not in self._before:
                    self._before[name] = float(now)
                    self._save()
                # Lehnt das Gerät die 0 ab, bleibt wenigstens der höchste erlaubte Wert.
                link.choose(LEVEL, most)
                link.force_number(LEVEL, 0.0)
        except (DeviceOffline, EntityError, APIConnectionError):
            pass  # nicht verbunden (dann beim nächsten Mal) oder ein Gerät ohne diesen Regler
        except OSError as exc:
            log.warning("Leiserstellen am Echo %s: %s", name, exc)

    def _save(self) -> None:
        write_atomic(self._path, json.dumps(self._before))
