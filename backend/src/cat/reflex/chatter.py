"""Fertige Antworten der ersten Stufe aus `chatter.yaml`: Plauderei, Witze, ehrliche Grenzen.

Dieselbe Schreibweise wie bei den eigenen Quick-Responses. Antworten wechseln sich ab, damit nicht
zweimal derselbe Witz kommt.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from cat.intents.text import fold, tokenize
from cat.quick.patterns import Pattern, compile_pattern, match
from cat.quick.replies import Picker

_FILE = Path(__file__).with_name("chatter.yaml")
MAX_WORDS = 18


@dataclass(frozen=True)
class Topic:
    id: str
    area: str
    patterns: tuple[Pattern, ...]
    replies: tuple[str, ...]
    need: str = ""  # dieses Wort muss vorkommen


@lru_cache(maxsize=1)
def topics() -> tuple[Topic, ...]:
    rows = yaml.safe_load(_FILE.read_text(encoding="utf-8"))
    return tuple(
        Topic(
            r["id"],
            r["area"],
            tuple(compile_pattern(s) for s in r["say"]),
            tuple(r["reply"]),
            r.get("need", ""),
        )
        for r in rows
    )


class Chatter:
    def __init__(self, on: Callable[[str], bool]) -> None:
        self._on = on
        self._picker = Picker()
        self._last: dict[str, str] = {}  # Kanal -> Thema, für "noch einen"

    def find(self, text: str) -> Topic | None:
        text = re.sub(r"\b(geht|gibt|hab|ist)['’]s\b", r"\1s", text)  # so steht es in der Liste
        words = tokenize(text)
        if not words or len(words) > MAX_WORDS:
            return None
        plain = fold(text)
        for fuzzy in (False, True):
            for topic in topics():
                if not self._on(topic.area) or (topic.need and topic.need not in plain):
                    continue
                if any(match(p, text, fuzzy=fuzzy) for p in topic.patterns):
                    return topic
        return None

    def answer(self, text: str, channel: str) -> str | None:
        again = " ".join(tokenize(text)) in _AGAIN
        topic = next((t for t in topics() if t.id == self._last.get(channel)), None)
        topic = topic if again else self.find(text)
        if topic is None:
            self._last.pop(channel, None)
            return None
        if topic.area == "unterhaltung":
            self._last[channel] = topic.id
        return self._picker.pick(f"chatter-{topic.id}", list(topic.replies))


_AGAIN = frozenset(("noch einen", "noch einer", "noch eins", "einen noch", "nochmal", "noch mal",
                    "und noch einen", "mehr davon"))  # fmt: skip
