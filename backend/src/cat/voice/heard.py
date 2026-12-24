"""Typische Hörfehler der Spracherkennung berichtigen (docs/voice.md).

Jede Regel greift nur, wenn der Rest des Satzes keinen Zweifel lässt: "Rolle runter" ist ein
Rollo, "meine Rolle im Film" bleibt. Gesammelt aus den Messungen und echten Gesprächen.
"""

import re

_ROLLO = r"(?:rolle|roll|rollow|rolo|rullo|holl?ow?|hallo|olu)"
_ACTION = r"(?:runter|herunter|hoch|rauf|halb|auf \d+ ?(?:%|prozent)|auf \w+zig prozent|auf \w+zehn prozent)"
_AMOUNT = r"(?:\d+|\w+) (?:sekunden?|minuten?|stunden?)"

_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), fixed)
    for pattern, fixed in (
        (r"^[\s.,!?]+", ""),
        (r"^leise[.!]?$", "Leiser."),
        (r"^wie spät es\b", "Wie spät ist es"),
        (r"\bweg mich (?=.*\b(?:um|in|morgen|früh)\b)", "Weck mich "),
        # Rollo
        (rf"\b(?:dach|tag)[ -]?(?:{_ROLLO}|rollen)\b", "Dachrollo"),
        (rf"^(?P<v>(?:fahre?|mach|das|die) (?:das |die )?)?{_ROLLO}(?= (?!cat|kat)(?:[\w-]+ ){{0,3}}?{_ACTION}\b)",
         r"\g<v>Rollo"),
        (rf"^(?P<v>(?:fahre?|mach|das|die) (?:das |die )?)?{_ROLLO}(?= (?!cat|kat)(?:[\w-]+ )?auf \d+ ?%)",
         r"\g<v>Rollo"),
        # Markise
        (r"\b(?P<v>(?:schließe?|öffne|fahre?|mache?) (?:alle |die )*)(?:mar\w*[sz]e?n?|mak\w*sen|mag\w*sen|mati[sz]en)\b",
         r"\g<v>Markisen"),
        (r"^(?P<v>(?:fahre?|mache?) (?:die )?)?(?:mag diesen?|mark is(?:t in| an?| in)|mag is an?|mar kiese|mach diese) "
         r"(?P<n>nord|ost|süd|west)\b", r"\g<v>Markise \g<n>"),
        # Timer
        (rf"\bstell(?P<e>e?) (?:mir )?(?:einen|ein|den) (?:thema|team|teamer|timmer|teama)(?= .*{_AMOUNT})",
         r"Stell\g<e> einen Timer"),
        (r"^(?P<d>den )?(?:thema|team|teamer|timmer) (?P<x>stoppen|abbrechen|löschen|anhalten|beenden|ausmachen)\b",
         r"\g<d>Timer \g<x>"),
        # Licht
        (r"\bdeckend?\w*[ld]i(?:cht|ch)\b", "Deckenlicht"),
        (r"^(?P<v>(?:schalte?|mache?) das )decke?n? nicht(?=.* (?:an|aus)\W*$)", r"\g<v>Deckenlicht"),
        (r"^welche[rs]? dichter sind (?=an|aus|noch|gerade)", "Welche Lichter sind "),
        (r"\bdie jammer\b", "die Yamaha"),
        (r"\br[uo]mm?ann?\b(?= (?:an|aus|auf|runter|hoch|zu)\b)", "Roman"),
    )
)  # fmt: skip

# Woran man merkt, dass die Erkennung in eine andere Sprache geraten ist
_FOREIGN = re.compile(
    r"[^\x00-\u024f\u2010-\u203f\u20ac°]|\b(?:the|yeah|yes|it|is|my|of|and|what|lower|please|you|this|nine|with)\b",
    re.I,
)


def tidy(text: str) -> str:
    text = text.strip()
    for pattern, fixed in _RULES:
        text = pattern.sub(lambda m, f=fixed: m.expand(f), text)
    return text[:1].upper() + text[1:]


def foreign(text: str) -> bool:
    return bool(_FOREIGN.search(text))
