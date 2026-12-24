"""Was Cat zuletzt getan hat, außer Geräte zu schalten: Timer, Listen, Notizen, Begriffe.

Teil des Kurzzeitgedächtnisses (docs/memory.md). Damit "mach das rückgängig" sich auf das wirklich
Letzte bezieht, steht hier auch, was sich nicht zurücknehmen lässt (eine Durchsage). Geräte führt
`DeviceService.history`; `intents/revise.py` vergleicht beide.
"""

import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

MAX_ACTIONS = 20


@dataclass
class Action:
    label: str  # "Timer (10 Minuten)", für "Okay, zurückgenommen: ..."
    undo: Callable[[], Awaitable[None]] | None = None  # None: lässt sich nicht zurücknehmen
    at: float = field(default_factory=time.monotonic)


class ActionLog:
    def __init__(self) -> None:
        self._items: deque[Action] = deque(maxlen=MAX_ACTIONS)

    def add(self, label: str, undo: Callable[[], Awaitable[None]] | None = None) -> None:
        self._items.append(Action(label, undo))

    def last(self) -> Action | None:
        return self._items[-1] if self._items else None

    def drop(self, action: Action) -> None:
        if action in self._items:
            self._items.remove(action)

    def since(self, max_age_s: float) -> list[Action]:
        now = time.monotonic()
        return [a for a in self._items if now - a.at <= max_age_s]
