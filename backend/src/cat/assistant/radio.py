"""Radiosender finden (radio-browser.info oder eigene Liste) und am Echo Dot abspielen. Ab Werk aus.

Der Echo spielt den Strom selbst ab, Cat schickt nur die Adresse. Er kann MP3 und Ogg, deshalb
werden nur MP3-Sender gesucht. Eigene Sender stehen in `data/config/radio.yaml`:

    Mein Sender: https://beispiel.de/stream.mp3
"""

import logging
import re
from pathlib import Path
from typing import Any

import httpx
import yaml

from cat.assistant.words import flat

log = logging.getLogger("cat.assistant")

_PLAY = (
    re.compile(
        r"^(?:spiele?|mach|starte?|schalte?)\s+(?:(?:mir|mal|bitte|das|den)\s+)*"
        r"(?:radio(?:sender)?|sender)\s+(?P<name>.+?)(?:\s+(?:an|ein|ab))?$"
    ),
    re.compile(
        r"^(?:spiele?)\s+(?:(?:mir|mal|bitte|das|den)\s+)*(?P<name>.+?)\s+(?:im|auf dem|auf)\s+radio$"
    ),
    re.compile(r"^(?:spiele?)\s+(?:(?:mir|mal|bitte|das|den)\s+)*(?P<name>.+?)(?:\s+ab)?$"),
)
_PLAIN = re.compile(
    r"^(?:(?:spiele?|mach|starte?|schalte?)\s+(?:(?:mir|mal|bitte|das)\s+)*)?"
    r"(?:radio|musik)(?:\s+(?:an|ein|ab))?$"
)
DIGIT_WORDS = {"eins": "1", "zwei": "2", "drei": "3", "vier": "4", "funf": "5"}


def wanted_station(text: str) -> str | None:
    """Der genannte Sender, "" für "Radio an", None wenn der Satz kein Radio will."""
    if _PLAIN.match(flat(text)):
        return ""
    for pattern in _PLAY:
        if found := pattern.match(flat(text)):
            return text[found.start("name") : found.end("name")]
    return None


def _key(name: str) -> str:
    words = re.findall(r"[a-z]+|\d+", flat(name))
    return "".join(DIGIT_WORDS.get(w, w) for w in words)


class Radio:
    def __init__(self, path: Path, search_url: str, client: httpx.AsyncClient) -> None:
        self._path = path
        self._search = search_url.rstrip("/")
        self._client = client
        self.last: tuple[str, str] | None = None  # (Name, Adresse)

    def own(self) -> dict[str, str]:
        try:
            raw = yaml.safe_load(self._path.read_text(encoding="utf-8")) or {}
        except FileNotFoundError:
            return {}
        except (OSError, yaml.YAMLError) as exc:
            log.warning("radio.yaml ist unlesbar: %s", exc)
            return {}
        rows = raw.items() if isinstance(raw, dict) else ()
        return {str(k): str(v) for k, v in rows if str(v).startswith(("http://", "https://"))}

    def is_own(self, name: str) -> bool:
        return any(_key(title) == _key(name) for title in self.own())

    async def find(self, name: str) -> tuple[str, str] | None:
        """(Name, Adresse) des Senders. Wirft httpx.HTTPError."""
        own = self.own()
        if not name:
            return self.last or next(iter(own.items()), None)
        for title, url in own.items():
            if _key(title) == _key(name):
                return title, url
        spoken = " ".join(DIGIT_WORDS.get(w, w) for w in flat(name).split())
        for query in dict.fromkeys((spoken, spoken.replace(" ", ""))):
            params = {
                "name": query,
                "codec": "MP3",
                "hidebroken": "true",
                "order": "clickcount",
                "reverse": "true",
                "limit": "20",
            }
            resp = await self._client.get(f"{self._search}/json/stations/search", params=params)
            resp.raise_for_status()
            if best := self._best(resp.json(), name):
                return best
        return None

    @staticmethod
    def _best(rows: Any, name: str) -> tuple[str, str] | None:
        found: list[tuple[str, str]] = []
        for row in rows if isinstance(rows, list) else []:
            url = str(row.get("url_resolved") or row.get("url") or "")
            title = " ".join(str(row.get("name") or "").split())[:60]
            if title and url.startswith(("http://", "https://")):
                found.append((title, url))
        wanted = _key(name)
        exact = [r for r in found if _key(r[0]) == wanted]
        starts = [r for r in found if _key(r[0]).startswith(wanted)]
        return next(iter(exact or starts or found), None)
