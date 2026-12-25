"""Fragen zum eigenen Gespräch: "Was hast du gehört?", "Lösche, was ich heute gesagt habe"."""

import re
from datetime import datetime
from typing import TYPE_CHECKING

from cat.assistant.turn import Done, Turn
from cat.people.parse import parse_yes_no
from cat.ws.protocol import ChatClear

if TYPE_CHECKING:
    from cat.state import AppState

_HEARD = re.compile(
    r"^was hast du (?:gerade |eben |da )?(?:gehort|verstanden)$|^was habe ich (?:gerade|eben) gesagt$"
)
_DROP = re.compile(
    r"^(?:losche?|vergiss),? (?:bitte )?(?:alles,? )?(?:was ich |das,? was ich )(?P<when>gerade|eben|zuletzt|heute)"
    r"(?: (?:zu dir|alles))? (?:gesagt|gefragt) habe$|"
    r"^(?:losche?|leere?) (?:bitte )?(?:den|unseren|meinen) (?P<all>heutigen )?(?:chat|gesprachs?|chat)-?verlauf(?P<today> von heute)?$"
)


class HistoryTalk:
    def __init__(self, state: "AppState") -> None:
        self._state = state

    def handle(self, turn: Turn) -> Done | None:
        plain = " ".join(turn.plain.split())
        if _HEARD.match(plain):
            rows = [m for m in self._state.chat if m.role == "user"][:-1]  # ohne diese Frage
            if not rows:
                return Done("Noch nichts.", "history")
            return Done(f"Zuletzt habe ich verstanden: „{rows[-1].text}“.", "history")
        found = _DROP.match(plain)
        if found is None:
            return None
        if found["when"] and found["when"] != "heute":
            question, whole = "Soll ich deinen letzten Satz und meine Antwort löschen?", False
        else:
            question, whole = "Soll ich unser Gespräch von heute löschen?", True

        async def confirm(answer: Turn) -> Done | None:
            yes = parse_yes_no(answer.text)
            if yes is None:
                return None
            if not yes:
                return Done("Okay, es bleibt alles.", "history")
            await self._drop(whole)
            return Done("Okay, gelöscht.", "history")

        return Done(question, "ask", confirm)

    async def _drop(self, whole: bool) -> None:
        """Löscht aus Chat und Gesprächsprotokoll. Notizen und Protokoll der Werkzeuge bleiben."""
        state = self._state
        if whole:
            midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            since = midnight
        else:
            said = [m for m in state.chat if m.role == "user"]
            # Der letzte Satz ist das "Ja", davor steht "Lösche ...": gemeint ist der davor.
            since = said[-3].ts if len(said) >= 3 else (said[0].ts if said else 0.0)
        # Ein wenig Luft: Der Eintrag im Protokoll entsteht kurz nach dem im Chat.
        state.memory.sessions.forget(since - 0.001)
        state.chat[:] = [m for m in state.chat if m.ts < since]
        await state.emit(ChatClear())
        for message in state.chat:
            await state.emit(message)
