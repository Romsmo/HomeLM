"""Musikwunsch als Text: "Queen", "Album Thriller von Michael Jackson", "meine Playlist Sport"."""

import re
from dataclasses import dataclass
from typing import Any, Literal, get_args

from musicplayer.player import PlayerError

Kind = Literal["songs", "albums", "playlists", "artists", "stations"]
KINDS = get_args(Kind)
_LETTERS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "s", "é": "e", "è": "e", "–": "-"})
_NAMED = re.compile(
    r"(?i)^(?:spiele?\s+)?(?:(?:das|den|die)\s+)?(?P<mine>meine?n?\s+)?(?:(?P<songs>lied|song|titel)|"
    r"(?P<albums>album)|(?P<playlists>playlist|wiedergabeliste)|(?P<artists>band|künstler(?:in)?)|"
    r"(?P<stations>station))\s+(?P<rest>.+)$"
)


def flat(text: str) -> str:
    return text.lower().translate(_LETTERS)


@dataclass(frozen=True)
class Wish:
    term: str = ""  # leer: das persönliche Radio
    kind: Kind | None = None
    artist: str = ""
    mine: bool = False  # aus der eigenen Mediathek
    shuffle: bool = False

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> "Wish":
        if "text" in raw:
            return from_text(str(raw["text"])[:200], bool(raw.get("shuffle")))
        kind = raw.get("kind")
        if kind is not None and kind not in KINDS:
            raise PlayerError("Diese Art von Musik kenne ich nicht.")
        term, artist = (str(raw.get(k) or "").strip()[:120] for k in ("term", "artist"))
        return cls(term, kind, artist, bool(raw.get("mine")), bool(raw.get("shuffle")))


def from_text(text: str, shuffle: bool = False) -> Wish:
    rest = re.sub(r"(?i)^spiele?\s+", "", " ".join(text.split()))
    kind: Kind | None = None
    mine = False
    if found := _NAMED.match(rest):
        kind = next(k for k in KINDS if found[k])
        mine, rest = bool(found["mine"]), found["rest"]
    artist = ""
    if kind in (None, "songs", "albums"):
        title, by, name = rest.rpartition(" von ")
        if by and title.strip():
            rest, artist = title.strip(), name.strip()
    return Wish(rest, kind, artist, mine, shuffle)
