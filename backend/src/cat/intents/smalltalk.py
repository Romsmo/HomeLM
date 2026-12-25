"""Kleine Höflichkeiten sofort beantworten, statt das Modell 10 Sekunden rechnen zu lassen.

Auf "Danke" erwartet niemand eine Denkpause. Gelernte Kurzbefehle,
Skills und Szenarien ("Gute Nacht" schaltet das Haus aus) gehen vor: `dialog.py` fragt hier zuletzt.
"""

import random
import re

from cat.intents.text import tokenize

_THANKS = re.compile(
    r"^(?:(?:ok|okay|gut|super|prima|perfekt|alles klar|ja|nein|cat) )*"
    r"(?:danke|dankeschoen|vielen dank|dank dir|danke dir|merci)"
    r"(?: (?:schoen|sehr|dir|cat|fuer (?:die|deine|eure) (?:hilfe|antwort|info)|"
    r"das war (?:sehr |echt )?(?:super|toll|gut|nett|lieb)|das war alles|"
    r"das wars|das war s|das war es))*$"
)
_NO_THANKS = re.compile(r"^(?:nein|nee|ne) (?:danke|dankeschoen|vielen dank)(?: cat)?$")
_PRAISE = re.compile(
    r"^(?:(?:das |du )?(?:hast du |war |ist |bist )?(?:sehr |echt |wirklich )?"
    r"(?:super|prima|perfekt|toll|klasse|gut|gut gemacht|spitze|genial|gute arbeit))"
    r"(?: gemacht)?(?: cat)?$"
)
_MORNING = re.compile(r"^(?:guten morgen|morgen|moin)(?: cat)?$")
_NIGHT = re.compile(r"^(?:gute nacht|schlaf gut)(?: cat)?$")
_HELLO = re.compile(r"^(?:hallo|hi|hey|servus|guten (?:tag|abend))(?: cat)?$")
_BYE = re.compile(r"^(?:tschuess|bis (?:spaeter|dann|morgen|bald)|auf wiedersehen)(?: cat)?$")


def answer(text: str, name: str = "") -> str | None:
    """Eine kurze Antwort auf "Danke", "Hallo" und Ähnliches, sonst None."""
    if _NO_THANKS.match(" ".join(tokenize(text))):
        return "Okay."
    plain = " ".join(tokenize(text))
    who = f", {name}" if name else ""
    if _THANKS.match(plain):
        return random.choice(("Gern.", "Gerne.", "Kein Problem.", "Immer gern."))
    if _PRAISE.match(plain):
        return random.choice(("Danke, das freut mich.", "Freut mich."))
    if _MORNING.match(plain):
        return f"Guten Morgen{who}!"
    if _NIGHT.match(plain):
        return f"Gute Nacht{who}, schlaf gut."
    if _BYE.match(plain):
        return f"Bis dann{who}."
    if _HELLO.match(plain):
        return f"Hallo{who}, was gibt's?"
    return None


_LEADS = ("Okay", "Alles klar", "Mach ich", "Gut")
# "Mach ich" passt nur zu etwas, das gerade beginnt.
_STARTS = re.compile(
    r"^Okay, .*\b(?:fährt|fahren|wird|werden|ist (?:jetzt )?(?:an|aus)|sind (?:an|aus))\b"
)


class Acknowledger:
    """Wechselt beim Sprechen das "Okay" am Anfang: Dreimal wörtlich dasselbe klingt nach Automat.
    Der Rest des Satzes bleibt, denn er sagt, was Cat verstanden hat."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._last = ""

    def vary(self, text: str) -> str:
        if not text.startswith("Okay, "):
            return text
        leads = [
            lead
            for lead in _LEADS
            if lead != self._last and (lead != "Mach ich" or _STARTS.match(text))
        ]
        self._last = self._rng.choice(leads)
        rest = text.removeprefix("Okay, ")
        # Nach "Mach ich" und "Gut" folgt ein eigener Satz bzw. ein Komma.
        return (
            f"{self._last}. {rest[:1].upper()}{rest[1:]}"
            if self._last == "Mach ich"
            else (f"{self._last}, {rest}")
        )


_REPAIR = re.compile(
    r"^(?P<head>.+?)[\s,.;:!-]+(?:(?:äh|ähm|ach|oh|halt|moment|warte)[\s,.]+)*"
    r"(?:nein|ne|nee|quatsch|falsch|ich meine|ich meinte|besser gesagt|beziehungsweise)[\s,.:!]+"
    r"(?:(?:doch|lieber|ich meine|ich meinte|sondern|quatsch)[\s,.]+)*(?P<tail>.+)$",
    re.IGNORECASE,
)
_CANCELLED = re.compile(
    r"^.+?[\s,.;!-]+(?:(?:äh|ähm|ach|oh|nein|ne|halt|moment)[\s,.]+)*"
    r"(?:ach (?:lass|vergiss es)|vergiss es|lass (?:es|mal|gut sein)|(?:lieber )?doch nicht|egal)"
    r"(?:\s+(?:bleiben|sein|bitte))?[\s.!]*$",
    re.IGNORECASE,
)
_DIRECTION = re.compile(
    r"\b(?:an|aus|auf|zu|hoch|runter|herunter|rauf|\d{1,3}(?=\s*(?:prozent|%|grad)))(?=\W|$)",
    re.IGNORECASE,
)
_IMPERATIVE = re.compile(
    r"^(?:mach|schalt|stell|fahr|dreh|dimm|setz|öffne|schließ|schliess)", re.IGNORECASE
)


def self_repair(text: str) -> str:
    """ "Mach das Licht an, äh nein, aus" -> "Mach das Licht aus".

    Beim Sprechen verbessert man sich mitten im Satz, und das Letzte gilt. Behandelt werden nur
    eindeutige Fälle: Der Nachsatz ist ein ganzer Befehl oder genau eine neue Richtung oder Zahl."""
    found = _REPAIR.match(text.strip())
    if found is None or "?" in text:
        return text
    head, tail = found["head"], found["tail"].strip(" .!,")
    if not _IMPERATIVE.match(head):
        return text
    if _IMPERATIVE.match(tail) and len(tail.split()) >= 3:
        return tail
    places = list(_DIRECTION.finditer(head))
    new = _DIRECTION.findall(tail)
    if len(places) != 1 or len(new) != 1 or len(tail.split()) > 3:
        return text
    same_kind = places[0].group().isdigit() == new[0].isdigit()
    if not same_kind:
        return text
    return head[: places[0].start()] + new[0] + head[places[0].end() :]


def is_cancelled(text: str) -> bool:
    """ "Mach das Licht an, ach, doch nicht": nichts tun."""
    return bool(_CANCELLED.match(text.strip())) and bool(_IMPERATIVE.match(text.strip()))
