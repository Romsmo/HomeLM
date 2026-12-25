"""Mehrere Befehle in einem Satz: "Mach das Licht aus und stell einen Timer auf 5 Minuten".

Zerlegt wird nur, wenn jeder Teil für sich ein verstandener Befehl ist. Sonst bleibt der Satz ganz:
"Setz Milch und Butter auf die Liste" ist ein Befehl, "Flurlicht und Stehlampe aus" auch.
"""

import re
from collections.abc import Awaitable, Callable

from cat.assistant.words import flat, strip_lead

MAX_CUTS = 6
MAX_PARTS = 5

_CUT = re.compile(
    r"\s*[,;.]?\s+(?:und|sowie)\s+(?:(?:dann|danach|auch|auserdem|anschliesend|bitte|noch)\s+)*|"
    r"\s*[,;.]?\s+(?:dann|danach|anschliesend|auserdem)\s+|\s*[,;.!?]\s+"
)
# Freier Text bis zum Satzende: Ein "und" darin gehört meist dazu.
_WHOLE = re.compile(
    r"^(?:(?:mache? )?(?:eine )?(?:durchsage|ansage)|(?:sage?|rufe?|melde) (?:allen|uberall|in |im |an )|"
    r"wenn\b|falls\b|sobald\b|merke? dir|frage? claude|lerne?|erstelle?|bring dir|nein\b|"
    r"entscheide|wahle?|mit .+ meine ich|was (?:ist|sind|bedeutet|heist)|schlage?\b.*\bvor\b|wer|warum|wieso|erklar)"
)
_LOOSE = re.compile(
    r"^(?:erinner|weck|setz|schreib|pack|fug|trag|notier|spiel|stelle? .*(?:timer|wecker)|.*timer)"
)
_VERB = re.compile(
    r"^(?:mach|schalt|stell|dreh|fahr|dimm|setz|offne|schlies|lass|zieh|starte?|stopp|spiel|sag|erinner|weck|"
    r"schreib|pack|fug|losch|streich|lies|zeig|wie|was|welche|ist|sind|erzahl|gib|wirf|nenn|trag|heiz|"
    r"pausier|erhoh|senk|verlanger|verkurz|farb|knips|aktivier|deaktivier|alle)"
)


async def split(
    text: str, knows: Callable[[str], Awaitable[bool]], known_whole: Callable[[str], bool]
) -> list[str] | None:
    """Die Teilbefehle in ihrer Reihenfolge, None wenn der Satz ganz bleibt.

    `known_whole`: Der ganze Satz ist schon lückenlos verstanden."""
    clean = strip_lead(text)
    plain = flat(clean)
    cuts = [(m.start(), m.end()) for m in _CUT.finditer(plain) if m.start() > 0]
    if not 1 <= len(cuts) <= MAX_CUTS or _WHOLE.match(plain) or known_whole(clean):
        return None
    seen: dict[str, bool] = {}

    async def fits(part: str) -> bool:
        if part not in seen:
            seen[part] = len(part) > 1 and await knows(part)
        return seen[part]

    async def solve(start: int, after: int, budget: int) -> list[str] | None:
        """Teilt den Rest ab `start`. `after`: Index des nächsten möglichen Schnitts."""
        if budget == 0:
            return None
        for at in range(after, len(cuts)):
            part = clean[start : cuts[at][0]].strip(" ,;.")
            rest = plain[cuts[at][1] :]
            if _LOOSE.match(flat(part)) and not _VERB.match(rest):
                continue
            if await fits(part) and (more := await solve(cuts[at][1], at + 1, budget - 1)):
                return [part, *more]
        last = clean[start:].strip(" ,;.")
        return [last] if start and await fits(last) else None

    return await solve(0, 0, MAX_PARTS)
