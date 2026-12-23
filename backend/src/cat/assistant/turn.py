"""Ein Satz des Nutzers und die Antwort darauf, wie die Teile des Assistenten sie austauschen."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from cat.assistant.words import flat


@dataclass(frozen=True)
class Turn:
    text: str  # ohne Anrede und Satzzeichen am Ende
    channel: str
    room: str | None  # Raum des Satelliten, None im Browser

    @property
    def plain(self) -> str:
        """Geglättet und genauso lang wie `text`: Fundstellen gelten für beide."""
        return flat(self.text)


@dataclass(frozen=True)
class Done:
    """Antwort an den Nutzer. `ask` bekommt den nächsten Satz, wenn die Antwort eine Rückfrage
    ist, und gibt None zurück, wenn der Satz nicht dazu passt."""

    text: str
    action: str  # Name fürs Audit-Log
    ask: "Callable[[Turn], Awaitable[Done | None]] | None" = None
