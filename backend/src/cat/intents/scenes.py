"""Szenarien starten und erklären, ohne Sprachmodell.

"Mach auf der Terrasse Gemalter Himmel an" findet das Szenario zum Namen in openHAB
(`devices/scenes.py`) und startet es über den Auslöse-Schalter seiner Regel. Das Modell würde
daraus nur ein Licht schalten oder raten. Auch Fragen dazu werden hier beantwortet:
"Welches Szenario ist Gemalter Himmel?", "Welche Szenarien gibt es?".
"""

import logging
import re
from typing import Any

from cat.devices.commands import DeviceError
from cat.devices.scenes import Scene
from cat.devices.service import DeviceService
from cat.intents.text import fold, intent_kind, tokenize

log = logging.getLogger("cat.scenes")

_LIST_QUESTION = re.compile(
    r"\b(?:welche|was\s+f(?:ue|ü)r)\s+(?:\w+\s+)?(?:szenarien|szenarios|szenen|stimmungen)\b|"
    r"\b(?:szenarien|szenarios|szenen|stimmungen)\b.*\b(?:gibt|kennst|hast|existier)",
    re.IGNORECASE,
)
_WHICH_QUESTION = re.compile(
    r"\bwelche[sr]?\s+(?:szenario|szene|nummer)\b|\b(?:finden|findest|gibt\s+es|kennst|siehst|"
    r"existiert|vorhanden|sehen)\b",
    re.IGNORECASE,
)
_PAST = re.compile(
    r"\b(?:hast|habe|hab|wurde|wurdest|hattest|ist\s+es\s+gelaufen)\b", re.IGNORECASE
)
_OFF = frozenset("aus ausmachen ausschalten abschalten deaktivieren beenden stopp stoppe".split())


class SceneService:
    def __init__(self, devices: DeviceService, audit: Any | None = None, enabled: bool = True):
        self._devices = devices
        self._audit = audit
        self.enabled = enabled

    async def intercept(self, text: str) -> str | None:
        """Eine feste Antwort, wenn der Text ein Szenario startet oder erfragt, sonst None."""
        book = self._devices.scenes
        if not self.enabled or not book.scenes:
            return None
        clean = " ".join(text.split()).strip()
        if not clean:
            return None
        if _LIST_QUESTION.search(clean):
            return f"Ich kenne diese Szenarien. {book.listing()}."
        found = book.match(clean)
        if not found:
            return None
        kind = intent_kind(clean)
        if kind == "act":
            if set(tokenize(clean)) & _OFF:
                return (
                    "Ein Szenario kann ich nur einschalten. Zum Ausschalten sag zum Beispiel "
                    "„Terrassenlicht aus“."
                )
            if len(found) > 1:
                names = " oder ".join(f"„{s.name}“ ({s.area})" for s in found)
                return f"Welches meinst du: {names}?"
            return await self._start(found[0])
        if kind == "read" and not _PAST.search(clean) and _WHICH_QUESTION.search(fold(clean)):
            scene = found[0]
            return f"Ja, das ist Szenario {scene.number} „{scene.name}“ ({scene.area})."
        return None

    async def _start(self, scene: Scene) -> str:
        try:
            return await self.start(scene)
        except DeviceError as exc:
            return str(exc)

    async def start(self, scene: Scene, source: str = "scene") -> str:
        """Startet ein Szenario. Wirft DeviceError, wenn nichts gestartet wurde."""
        devices = self._devices
        if devices.control != "full":
            raise DeviceError("Steuern ist ausgeschaltet, deshalb starte ich kein Szenario.")
        hook = devices.trigger_scene
        if hook is None:
            raise DeviceError("openHAB ist nicht verbunden, ich habe nichts gestartet.")
        try:
            await hook(scene)
        except DeviceError as exc:
            raise DeviceError(f"Das Szenario habe ich nicht gestartet: {exc}") from exc
        text = f"Okay, Szenario {scene.number} „{scene.name}“ ({scene.area}) ist gestartet."
        if self._audit is not None:
            await self._audit.record(
                "scene",
                {"scene": scene.name, "number": scene.number, "trigger": scene.trigger},
                text,
                source=source,
            )
        return text
