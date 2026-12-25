"""Versteht Musikwünsche: "Spiel Bohemian Rhapsody von Queen auf dem Yamaha". Nur Text, keine
Wirkung. Was nicht nach Musik klingt, bleibt None, dann ist das Modell dran."""

import re
from dataclasses import dataclass
from typing import Literal

from cat.assistant.words import flat, tidy

Kind = Literal["songs", "albums", "playlists", "artists", "stations"]


@dataclass(frozen=True)
class Wish:
    term: str = ""  # leer: "Spiel Musik", das persönliche Radio
    kind: Kind | None = None
    artist: str = ""
    mine: bool = False  # "meine Playlist", "meine Musik"
    shuffle: bool = False
    place: str = ""  # genannter Lautsprecher oder Raum, geglättet


_START = re.compile(
    r"^(?:(?:spiele?|spielst du)\b|(?:lege?|mache?)\s+(?=.*\b(?:auf|an)$)|"
    r"(?:ich (?:mochte|will|wurde gerne?|hatte gerne?)|lass uns)\s+(?=.*\bhoren$))\s*"
)
# "Mach das Licht an" ist keine Musik: Nach "mach" oder "leg" muss eins dieser Wörter kommen.
_MUSIC = re.compile(
    r"\b(?:musik|lied(?:er)?|songs?|album|playlists?|wiedergabelisten?|apple music|titel|platte|horen)\b"
)
_SMALL = re.compile(
    r"^(?:(?:mir|uns|bitte|mal|doch|jetzt|noch|einfach|gerne?|wieder|etwas|was|(?:ein )?(?:bisschen|wenig)|ein paar)\s+)+"
)
_TAIL = re.compile(r"\s+(?:ab|an|auf|horen|bitte|laufen)$")
_APPLE = re.compile(r"\s*\b(?:(?:bei|auf|uber|von|mit|in) apple music|apple music)\b")
_SHUFFLE = re.compile(
    r"\s*\b(?:(?:im |in )?(?:zufallig(?:er reihenfolge)?|zufallsmodus|zufallswiedergabe|shuffle)|"
    r"gemischt|durcheinander)\b"
)
_KIND = re.compile(
    r"^(?:(?:das|den|die|ein|eine|einen|dem|der)\s+)?(?P<mine>mein(?:e|en|er)?\s+)?"
    r"(?:(?P<songs>lied|song|titel|stuck)|(?P<albums>album|platte)|"
    r"(?P<playlists>playlist|wiedergabeliste|mix)|(?P<artists>band|gruppe|kunstler(?:in)?|sanger(?:in)?)|"
    r"(?P<stations>station))\b\s*(?:namens\s+)?"
)
_BY = re.compile(r"^(?:(?:die\s+)?(?:musik|lieder|songs?|titel|hits|(?:et)?was)\s+)?(?:von|vom)\s+")
_ANY = re.compile(
    r"^(?:(?:et)?was|irgend(?:et)?was|musik|(?:ein|einen|ein paar) (?:lied(?:er)?|songs?)|"
    r"(?:et)?was (?:schones|gutes|anderes)|(?:gute|schone|andere) musik)$"
)
_MINE = re.compile(r"^(?:(?:aus )?(?:meine[rn]?) (?:musik|lieder|songs|mediathek|bibliothek))$")
_MOOD = re.compile(
    r"^(?:(?P<a>[a-z0-9' -]+?) musik|musik (?:zum|fur(?: das| den| die)?|fursk?) (?P<b>.+))$"
)
# "Spiel ein Quiz", "Spiel Regengeräusche", "Spiel mit mir"
_OTHER = re.compile(
    r"\b(?:quiz|ratsel|spiel(?:e|chen)?|schach|wurfel\w*|karten|poker|verstecken|videos?|films?|serie|"
    r"\w*gerausche?|rauschen|knistern|nachrichten|podcasts?|horbuch|weckton|klingelton|durchsage|timer|"
    r"radio|sender|weiter|mit (?:mir|uns)|gegen (?:mich|uns)|vor|zuruck)\b"
)
_NOW = re.compile(
    r"^(?:was (?:lauft|spielt)(?: (?:da|denn|gerade|hier|jetzt))*(?: fur (?:ein lied|ein song|musik))?|"
    r"(?:wie heist|was ist|welches|welcher|von wem ist) (?:(?:das|dieses|der|dieser) )?(?:fur ein )?"
    r"(?:lied|song|titel|musik|das)(?: (?:ist das|lauft|heist))?(?: (?:da|denn|gerade|hier|jetzt))*|"
    r"wer (?:singt|spielt|ist) das(?: (?:lied|da|denn|gerade|hier))*)$"
)
_PLACE = (
    r"\s*\b(?:auf|uber|an|in|aus)\s+(?:(?:der|dem|den|die|das)\s+)?(?P<place>{names})\b|"
    r"\s*\bim\s+(?P<room>{names})\b"
)
ECHO_NAMES = ("echo", "echo dot", "alexa", "dir")
AMP_NAMES = ("anlage", "stereoanlage", "musikanlage", "verstarker", "receiver")


_PLAYLISTS = re.compile(
    r"^(?:(?:welche|was fur|wie viele) playlists? (?:habe ich|hab ich|gibt es|kennst du)|"
    r"(?:zeig(?:e)?|nenn(?:e)?|sag(?:e)?|lies)(?: mir)?(?: alle)? meine playlists?(?: vor)?|"
    r"was sind meine playlists?)(?: (?:denn|alles|bei apple music|in apple music))*$"
)
_SEARCH = re.compile(r"^(?:such(?:e|st du)?|find(?:e|est du)?)\s+(?:(?:mir|mal|bitte|nach)\s+)*")
_SOUGHT = re.compile(
    r"^(?:(?:das|dem|den|die|der|ein|eine|einem|einer|einen)\s+)?"
    r"(?:(?P<songs>lied(?:er|ern)?|songs?|titeln?)|(?P<albums>album|alben)|"
    r"(?P<playlists>playlists?|wiedergabelisten?)|(?P<music>musik))\b\s*"
    r"(?:(?:von(?: der| den)?|zum|fur|mit|namens)\s+)?"
)
_DUCKING = re.compile(r"\bleiser(?:stellen|machen)\b")
_TALKING = re.compile(
    r"\b(?:beim (?:sprechen|reden|zuhoren|antworten)|"
    r"(?:wahrend|wenn|solange) (?:du|ich|wir|jemand)\b.*\b(?:spr[ei]ch|red)\w*)"
)
_QUESTION = re.compile(r"^(?:warum|wieso|weshalb|wie|was|wann|wird|ist|macht)\b")
_NTH = {
    "erste": 1, "zweite": 2, "dritte": 3, "vierte": 4, "funfte": 5,
    "eins": 1, "zwei": 2, "drei": 3, "vier": 4, "funf": 5,
}  # fmt: skip
_PICK = re.compile(
    r"^(?:(?:spiele?|nimm|ich nehme)\s+)?(?:(?:das|die|den)\s+)?(?:(?:nummer|nr\.?|treffer)\s+)?"
    rf"(?P<n>{'|'.join(_NTH)}|[1-5])[ns]?(?:\s+(?:lied|album|playlist|treffer|bitte))*$"
)


def parse_ducking(plain: str) -> bool | None:
    """Soll die Musik beim Sprechen leiser werden? None, wenn es darum nicht geht."""
    if _QUESTION.match(plain):
        return None
    if not (_DUCKING.search(plain) or ("musik" in plain and _TALKING.search(plain))):
        return None
    if re.search(r"\b(?:nicht|nie|niemals|kein|keine|aus|ab|ausschalten|abschalten|laut)\b", plain):
        return False
    return True if re.search(r"\b(?:leiser|an|ein|einschalten|wieder)\b", plain) else None


def asks_playlists(plain: str) -> bool:
    return _PLAYLISTS.match(plain) is not None


def parse_search(text: str) -> tuple[str, Kind | None] | None:
    """ "Such Lieder von Queen" -> ("Queen", "songs"). None, wenn es nicht um Musik geht."""
    start = _SEARCH.match(flat(text))
    if start is None:
        return None
    rest, apple = _cut(_APPLE, text[start.end() :])
    rest = re.sub(r"(?i)^nach\s+", "", rest)
    sort = _SOUGHT.match(flat(rest))
    if sort is None and not apple:
        return None  # "Such mir ein Rezept"
    kind: Kind | None = None
    if sort:
        kind = next((k for k in ("songs", "albums", "playlists") if sort[k]), None)  # type: ignore
        rest = rest[sort.end() :]
    rest = tidy(rest)
    return (rest, kind) if rest else None


def picked(plain: str) -> int | None:
    """ "Nummer zwei", "Spiel das dritte": gilt nur kurz nach einer Trefferliste."""
    found = _PICK.match(plain)
    if found is None:
        return None
    return int(found["n"]) if found["n"].isdigit() else _NTH[found["n"]]


def asks_now(plain: str) -> bool:
    return _NOW.match(plain) is not None


def take_place(text: str, names: list[str]) -> tuple[str, str]:
    """Schneidet "auf dem Yamaha" oder "in der Küche" heraus: (Rest, Ort geglättet)."""
    known = sorted({flat(n).strip() for n in names if n.strip()}, key=len, reverse=True)
    if not known:
        return text, ""
    pattern = re.compile(_PLACE.format(names="|".join(re.escape(n) for n in known)))
    found = None
    for match in pattern.finditer(flat(text)):
        found = match  # der letzte zählt: "Auf der Anlage ..." kann auch ein Liedtitel sein
    if found is None:
        return text, ""
    rest = " ".join((text[: found.start()] + " " + text[found.end() :]).split())
    return rest, found["place"] or found["room"]


def _cut(pattern: re.Pattern[str], text: str) -> tuple[str, bool]:
    found = pattern.search(flat(text))
    if not found:
        return text, False
    return " ".join((text[: found.start()] + " " + text[found.end() :]).split()), True


def parse_wish(text: str, places: list[str]) -> Wish | None:
    """`places`: Namen, die als Ort gelten (Anlagen, Räume)."""
    start = _START.match(flat(text))
    if start is None or re.search(r"\bmusik wieder an$", flat(text)):  # "weiter", kein Titel
        return None
    direct = flat(text).startswith("spiel")
    rest, apple = _cut(_APPLE, text[start.end() :])
    if not direct and not apple and not _MUSIC.search(flat(rest)):
        return None
    rest, shuffle = _cut(_SHUFFLE, rest)
    rest, place = take_place(rest, [*ECHO_NAMES, *AMP_NAMES, *places])
    if found := _TAIL.search(flat(rest)):
        rest = rest[: found.start()]
    rest = tidy(rest)
    plain = flat(rest)
    base = {"shuffle": shuffle, "place": place}
    if not plain or _ANY.match(plain):
        # "Spiel" allein ist kein Wunsch, "Spiel was" oder "Spiel auf dem Yamaha" schon.
        return Wish(**base) if plain or place or apple else None
    if _MINE.match(plain):
        return Wish(mine=True, shuffle=True, place=place)
    if found := _SMALL.match(plain):
        if not _BY.match(plain):
            rest, plain = rest[found.end() :], plain[found.end() :]
    if _ANY.match(plain):
        return Wish(**base)
    if found := _BY.match(plain):
        return Wish(
            tidy(re.sub(r"(?i)^(?:den|der)\s+", "", rest[found.end() :])), "artists", **base
        )
    if _OTHER.search(plain) and not _KIND.match(plain):
        return None
    if found := _KIND.match(plain):
        kind: Kind = next(k for k in _KIND.groupindex if k != "mine" and found[k])  # type: ignore
        rest = tidy(rest[found.end() :])
        if not rest:
            return None
        if kind in ("songs", "albums") and (by := _BY.match(flat(rest))):
            # "Spiel ein Lied von Udo Jürgens"
            who = tidy(re.sub(r"(?i)^(?:den|der)\s+", "", rest[by.end() :]))
            return Wish(who, "artists", **base)
        term, artist = split_artist(rest) if kind in ("songs", "albums") else (rest, "")
        return Wish(term, kind, artist, bool(found["mine"]), **base)
    if found := _MOOD.match(plain):
        name = "a" if found["a"] else "b"
        return Wish(tidy(rest[found.start(name) : found.end(name)]), "playlists", **base)
    term, artist = split_artist(rest)
    return Wish(term, None, artist, **base)


def split_artist(text: str) -> tuple[str, str]:
    """ "Bohemian Rhapsody von Queen" -> Titel und Interpret. Das letzte "von" zählt."""
    found = None
    for match in re.finditer(r"\s+von(?:\s+der|\s+den)?\s+", flat(text)):
        found = match
    if found is None:
        return text, ""
    return tidy(text[: found.start()]), tidy(text[found.end() :])
