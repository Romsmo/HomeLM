"""Soll Cat googeln? Der Wunsch darf überall im Satz stehen: "Wann ist Ostern, google das mal",
"Kannst du im Internet nachschauen, wann Ostern ist", "Dann google das" (docs/web.md)."""

import re

from cat.assistant.words import flat

_GOOGLE = r"(?:googeln|googelst|googel|googl|googele|gugel|gugle|gegoogelt|recherchier(?:e|en|st)?|google)"
_NET = (
    r"(?:(?:im|aus dem|das|ins) (?:internet|netz|web)|im www|online|(?:bei|auf|mit|uber) google|"
    r"(?:bei|auf|in) (?:der )?wikipedia)"
)
_LOOK = (
    r"(?:such(?:e|en|st)?|schau(?:e|en|st)?|guck(?:e|en|st)?|sieh|sehen|siehst|find(?:e|en|est)|frag(?:e|en|st)?|"
    r"schlag(?:e|en)?|lies|lesen|forsch(?:e|en)|"
    r"(?:nach|raus|heraus|rum)(?:zu)?(?:schau|guck|seh|schlag|les|such|frag|forsch|find)en|"
    r"(?:raus|heraus)(?:zu)?finden|zu suchen)"
)
# "google" als Tätigkeit, nicht als Firma: "Was ist Google?", "Google weiß alles", "der Google Assistant"
_ABOUT_GOOGLE = re.compile(
    r"\b(?:ist|sind|heist|bedeutet|von|vom|bei|beim|der|die|das|den|dem|ein|eine|als|gegen|statt|oder|hat|"
    r"kennst du|magst du|uber|fur|zu|alexa|siri|mein|dein|hey|ok|okay|auf|mit) google\b|"
    r"\bgoogle (?:ist|hat|war|weis|macht|kann|heist|gehort|assistant|assistent|home|maps|nest|kalender|play|pixel|"
    r"konto|chrome|drive|docs|oder|und (?!dann|sag)|geht|spinnt|funktioniert|nervt)\b|(?<!\bdann)(?<!\bbitte)(?<!\bmal)(?<!\bund)(?<!\bja)(?<!\bnein)(?<=\w) google$"
)
_VERB = re.compile(rf"\b{_GOOGLE}\b")
_IN_NET = re.compile(rf"\b{_NET}\b")
_LOOKS = re.compile(rf"\b{_LOOK}\b")
_WEB_SEARCH = re.compile(r"\b(?:web|internet|google)[ -]?suche\b")
_SAYS = re.compile(
    rf"^(?:was sagt|was steht|was findet man|was findest du|was gibt es) (?:denn )?(?:google|das internet|das netz|{_NET}) "
    r"(?:alles )?(?:zu|zum|zur|uber) (?P<x>.+)$"
)
# Erzählt jemand vom Internet, ist das kein Auftrag.
_TELLS = re.compile(
    r"^(?:(?:ich|wir|er|sie|man|mama|papa|jemand) (?:hab|habe|haben|hat|such|suche|suchen|schau|schaue|guck|gucke|"
    r"google|googel|googele|googeln|googelt|sollte|war|bin|lese|frag|frage|kann|konnte|finde|muss)|hast du|warum|wieso|"
    r"kann man|sollte man|darf man|soll ich|muss ich|darf ich|kann ich)\b|"
    r"\b(?:nicht|nichts|nie|kein|keine) (?:mehr )?(?:im internet|im netz|online|googeln|google)|"
    r"\b(?:google|googel|googeln?|such\w*|schau\w*) (?:das |es |bitte )*(?:nicht|nie)\b"
)
# Was zum Auftrag gehört und nicht zur Frage.
_ORDER = frozenset(
    "kannst konntest wurdest willst du dass ich will mochte hatte gerne gern bitte mir mich mal uns doch kurz schnell eben "
    "auch dann also einfach lieber selbst jetzt und das es danach dafur dazu daruber nach heraus raus rum cat hey ja "
    "nein ne ok okay na ob mach mache starte eine mit fur bei sag sage sagst erzahl erzahle wissen gucken wenn weist "
    "nicht noch einmal nochmal zu was etwas".split()
)
_ORDER_RIGHT = _ORDER | {"der", "die"}
_BREAK = re.compile(r"\s*[,;.!?:]\s*|\s+und (?=dann |such|schau|google|guck|frag|recherch)")
# "Was", "das" und "ob" am Anfang gehören zur Frage, wenn danach noch etwas kommt: "ob Aldi offen hat"
_KEEP_FIRST = frozenset("was".split())


def _is_wish(plain: str) -> bool:
    if _TELLS.search(plain):
        return False
    if _WEB_SEARCH.search(plain) or (_IN_NET.search(plain) and _LOOKS.search(plain)):
        return True
    return bool(_VERB.search(plain)) and not _ABOUT_GOOGLE.search(plain)


def _rest(clause: str) -> str:
    """Der Teilsatz ohne die Wörter des Auftrags."""
    plain = flat(clause)
    if not _is_wish(plain):
        # "Kannst du mal, ..." oder "bitte": nur Auftrag, keine Frage.
        return "" if set(plain.split()) <= _ORDER else clause.strip()
    marks = [p.search(plain) for p in (_IN_NET, _WEB_SEARCH)]
    hits = [m.span() for m in marks if m]
    if verb := _VERB.search(plain) if not hits else None:
        hits.append(verb.span())
    hits += [m.span() for m in _LOOKS.finditer(plain)] if hits and not verb else []
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", plain)]
    keep = [not any(a <= s and e <= b for a, b in hits) for s, e in words]
    first, last = 0, len(words)
    while first < last and (not keep[first] or _word(plain, words[first]) in _ORDER):
        if _word(plain, words[first]) in _KEEP_FIRST and first + 1 < last and keep[first]:
            break
        first += 1
    while last > first and (not keep[last - 1] or _word(plain, words[last - 1]) in _ORDER_RIGHT):
        last -= 1
    left = [clause[s:e] for (s, e), k in zip(words, keep, strict=True)][first:last]
    kept = keep[first:last]
    return " ".join(w for w, k in zip(left, kept, strict=True) if k)


def _word(plain: str, span: tuple[int, int]) -> str:
    return plain[span[0] : span[1]]


def wish(text: str) -> str | None:
    """Wonach Cat suchen soll. "" heißt: googeln, aber die Frage steht im Satz davor. None: kein
    Suchwunsch."""
    text = " ".join(text.split()).strip(" .!?")
    if found := _SAYS.match(flat(text)):
        return text[found.start("x") :]
    if not _is_wish(flat(text)):
        return None
    parts = [r for part in _BREAK.split(text) if part and (r := _rest(part))]
    return ", ".join(parts)
