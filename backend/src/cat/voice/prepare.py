"""Häufige Antworten im Leerlauf vorsprechen, damit sie sofort klingen (docs/voice.md).

Die Stimme braucht auf dem Server rund eine Sekunde je Satz. Was Cat ständig sagt ("Flurlicht ist
an."), liegt deshalb fertig auf der Platte. Aufgenommen werden nur feste Sätze und Gerätenamen,
nie etwas aus Gesprächen, Kalender oder Notizen.
"""

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from cat.devices.commands import is_controllable
from cat.intents.replies import confirm_text
from cat.voice.supertonic import LEADS, SupertonicTts

if TYPE_CHECKING:
    from cat.state import AppState

log = logging.getLogger("cat.voice")

IDLE_S = 120.0  # so lange muss es still sein
PAUSE_S = 1.0  # zwischen zwei Sätzen, damit der Server nicht durchgehend rechnet
EVERY_S = 300.0
WARM_EVERY_S = 60.0
MAX_SENTENCES = 600  # je Satz knapp 100 KB auf der Platte
_COMMANDS = {
    "light": ("on", "off"),
    "switch": ("on", "off"),
    "dimmer": ("on", "off"),
    "shutter": ("up", "down", "stop"),
}
_FIXED = (
    "Okay, dann nicht.",
    "Gern.",
    "Gerne.",
    "Kein Problem.",
    "Immer gern.",
    "Freut mich.",
    "Danke, das freut mich.",
    "Hallo, was gibt's?",
    "Guten Morgen!",
)


def usual_sentences(state: "AppState") -> list[str]:
    """Alles, was Cat immer wieder gleich sagt, das Wichtigste zuerst."""
    out = [*LEADS, *_FIXED]
    out += [f["text"] for f in state.fillers.listing() if "{" not in f["text"]]
    specs = [
        s
        for s in state.devices.listed_specs
        if is_controllable(s.type) and s.effective_risk != "high"
    ]
    for first in (True, False):  # erst eine Fassung für jedes Gerät, dann die Abwechslung
        for spec in specs:
            for command in _COMMANDS.get(spec.type, ()):
                texts = [
                    t.replace("{geraet}", spec.name) for t in state.quick.device_texts(command)
                ]
                out += [confirm_text(spec, command)] if first else texts
    return list(dict.fromkeys(out))[:MAX_SENTENCES]


class Preparer:
    def __init__(self, state: "AppState") -> None:
        self._state = state
        self._ready: tuple[str, frozenset[str]] = ("", frozenset())  # Stimme und Sätze

    def _idle(self) -> bool:
        state = self._state
        quiet = time.monotonic() - state.last_activity > IDLE_S
        return quiet and not state.run_lock.locked()

    async def run_once(self) -> int:
        """Fehlende Aufnahmen ergänzen. Hört auf, sobald jemand etwas von Cat will."""
        engine = self._state.voice
        tts = engine.tts if engine is not None and engine.ready else None
        if not isinstance(tts, SupertonicTts):
            return 0
        made = 0
        sentences = usual_sentences(self._state)
        wanted = (tts.voice_name, frozenset(sentences))
        if wanted == self._ready:
            return 0
        for sentence in sentences:
            if not self._idle():
                return made
            if await tts.prepare(sentence):
                made += 1
                await asyncio.sleep(PAUSE_S)
        await tts.tidy(sentences)
        self._ready = wanted
        return made

    async def run(self) -> None:
        while True:
            try:
                if made := await self.run_once():
                    log.info("Stimme: %d häufige Sätze vorbereitet", made)
            except Exception:
                log.exception("Vorbereiten der Stimme fehlgeschlagen")
            await asyncio.sleep(EVERY_S)


async def keep_warm(state: "AppState") -> None:
    """Alle Teile der ersten Stufe jede Minute kurz benutzen. Der Arbeitsspeicher des Servers ist
    knapp: Was Minuten ungenutzt ist, lagert er aus, und der nächste Befehl wartet dann darauf."""
    while True:
        await asyncio.sleep(WARM_EVERY_S)
        engine = state.voice
        if engine is None or not engine.ready or time.monotonic() - state.last_activity < 20:
            continue
        try:
            for part in (engine.stt, engine.tts):
                if warm := getattr(part, "keep_warm", None):
                    await warm()
            await state.reflex.understands("Mach das Licht im Flur aus", "warm", None)
            await state.reflex.understands("Wie wird das Wetter morgen", "warm", None)
        except Exception:
            log.exception("Warmhalten der Spracherkennung fehlgeschlagen")
