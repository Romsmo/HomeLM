"""Hält das Modell davon ab, Cats Frage nach der Person nachzuahmen.

Am 24.12.2026 hängte das lokale Modell "Bist du Roman?" an fast jede Antwort, weil die echte Frage
im Verlauf stand. Sie kommt nicht mehr in den Verlauf (`ChatMessage.model_text`); dieser Filter
fängt den Rest ab: Nur `PeopleService` darf fragen, wer spricht.
"""

import re
from collections.abc import Iterable

_LEADS = (
    "bist du ",
    "wie heißt du",
    "mit wem spreche ich",
    "übrigens, bist du ",
    "übrigens, wie h",
)
_LEADS += tuple(lead.replace(",", "") for lead in _LEADS if "," in lead)
_END = re.compile(r"[.!?\n]")
MAX_HELD = 90


class QuestionFilter:
    """Bekommt die Antwort in beliebig kleinen Stücken und gibt sie ohne Fragen nach der Person
    weiter. Zurückgehalten wird nur, was am Satzanfang noch zu einer solchen Frage werden kann."""

    def __init__(self, names: Iterable[str]) -> None:
        known = "|".join(re.escape(n) for n in names)
        who = rf"bist du (?:{known})(?:\s+oder\s+(?:{known}))*|" if known else ""
        self._drop = re.compile(
            rf"(?:übrigens,?\s+)?(?:{who}wie heißt du|mit wem spreche ich\b[^?]*)\s*\?", re.I
        )
        self._held = ""
        self._at_start = True

    def feed(self, delta: str) -> str:
        rest, self._held, out = self._held + delta, "", ""
        while rest:
            end = _END.search(rest)
            if self._at_start:
                begun = rest.lstrip().lower()
                if any(lead.startswith(begun) or begun.startswith(lead) for lead in _LEADS):
                    if end is None and len(rest) <= MAX_HELD:
                        self._held = rest
                        return out
                    if end and self._drop.fullmatch(rest[: end.end()].strip()):
                        rest = rest[end.end() :]
                        continue
            cut = end.end() if end else len(rest)
            out += rest[:cut]
            self._at_start = end is not None
            rest = rest[cut:]
        return out

    def flush(self) -> str:
        text, self._held = self._held, ""
        return text if text.strip() else ""
