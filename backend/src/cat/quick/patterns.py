"""Satzmuster für Quick-Responses (docs/quick.md).

Schreibweise: Wörter, `(an|aus)` für Alternativen, `[bitte]` für Weglassbares und Platzhalter wie
`{zahl}`, `{text}`, `{geraet}`, `{raum}` (bei mehreren mit Ziffer: `{zahl2}`). Der ganze Satz muss
passen. Nur Füllwörter ("bitte", "mal") dürfen zusätzlich vorkommen, und beim zweiten Versuch
dürfen lange Wörter leicht verhört sein. Schaltwörter und Zahlen müssen immer genau stimmen.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache

from rapidfuzz import fuzz

from cat.intents.text import FILLERS, fold, has_control_cue, number_word, parse_number

SLOT_NAMES = ("zahl", "text", "geraet", "raum")
_SLOT = re.compile(r"^(zahl|text|geraet|raum)\d?$")
_PART = re.compile(r"\{([^{}]*)\}|([()\[\]|])|(\d+(?:[.,]\d+)?|[^\W\d_]+|%)")
_WORD = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+|%")
_MAX_WORDS = 60
_MAX_WORK = 20_000
_SPAN = {"geraet": 6, "raum": 4}


class PatternError(ValueError):
    """Deutsche Meldung für den Nutzer."""


@dataclass(frozen=True)
class Word:
    text: str


@dataclass(frozen=True)
class Slot:
    name: str

    @property
    def kind(self) -> str:
        return self.name.rstrip("0123456789")


@dataclass(frozen=True)
class Choice:
    options: "tuple[Sequence, ...]"


Node = Word | Slot | Choice
Sequence = tuple[Node, ...]


@dataclass(frozen=True)
class Pattern:
    source: str
    nodes: Sequence
    slots: frozenset[str]
    weight: int  # Buchstaben in festen Wörtern: Genaueres gewinnt


@dataclass
class Resolver:
    """Was die Platzhalter {geraet} und {raum} bedeuten dürfen."""

    device: Callable[[str], list[tuple[str, str]]] = lambda text: []  # (id, Name)
    room: Callable[[str], str | None] = lambda text: None


@dataclass
class Match:
    values: dict[str, str] = field(default_factory=dict)
    devices: dict[str, list[str]] = field(default_factory=dict)


def _word(raw: str) -> str:
    text = fold(raw)
    return "prozent" if text == "%" else text


@lru_cache(maxsize=4096)
def compile_pattern(source: str) -> Pattern:
    """Liest ein Satzmuster. Wirft PatternError mit einer Erklärung."""
    parts = list(_PART.finditer(source))
    pos = 0

    def sequence(stop: str) -> Sequence:
        nonlocal pos
        nodes: list[Node] = []
        while pos < len(parts):
            slot, sign, word = parts[pos].groups()
            if sign and sign in stop:
                break
            pos += 1
            if word is not None:
                nodes.append(Word(_word(word)))
            elif slot is not None:
                name = slot.strip().lower().replace("ä", "ae")
                if not _SLOT.match(name):
                    known = ", ".join(f"{{{n}}}" for n in SLOT_NAMES)
                    raise PatternError(f"Den Platzhalter {{{slot}}} gibt es nicht, nur {known}.")
                nodes.append(Slot(name))
            elif sign in "([":
                nodes.append(group(")" if sign == "(" else "]"))
            else:
                raise PatternError(f"Im Satz „{source}“ steht „{sign}“ an der falschen Stelle.")
        return tuple(nodes)

    def group(end: str) -> Choice:
        nonlocal pos
        options = [sequence("|" + end)]
        while pos < len(parts) and parts[pos].group(2) == "|":
            pos += 1
            options.append(sequence("|" + end))
        if pos >= len(parts) or parts[pos].group(2) != end:
            raise PatternError(f"Im Satz „{source}“ fehlt „{end}“.")
        pos += 1
        if end == "]":
            options.append(())
        return Choice(tuple(options))

    if re.search(r"[{}]", re.sub(r"\{[^{}]*\}", "", source)):
        raise PatternError(f"Im Satz „{source}“ ist eine geschweifte Klammer offen.")
    nodes = sequence("")
    slots = [n.name for n in _walk(nodes) if isinstance(n, Slot)]
    return Pattern(source, nodes, frozenset(slots), _weight(nodes))


def _walk(nodes: Sequence) -> Iterator[Node]:
    for node in nodes:
        yield node
        if isinstance(node, Choice):
            for option in node.options:
                yield from _walk(option)


def _weight(nodes: Sequence) -> int:
    """Wie viel fester Text mindestens gesagt werden muss."""
    total = 0
    for node in nodes:
        if isinstance(node, Word) and node.text not in FILLERS:
            total += len(node.text)
        elif isinstance(node, Choice):
            total += min(_weight(option) for option in node.options)
    return total


def required_slots(nodes: Sequence) -> set[str]:
    """Platzhalter, die nach einem Treffer sicher einen Wert haben."""
    out: set[str] = set()
    for node in nodes:
        if isinstance(node, Slot):
            out.add(node.name)
        elif isinstance(node, Choice):
            out |= set.intersection(*(required_slots(o) for o in node.options))
    return out


def example(nodes: Sequence) -> str:
    """Ein Satz, der passt: erste Alternative, Weglassbares weggelassen."""
    words = []
    for node in nodes:
        if isinstance(node, Word):
            words.append(node.text)
        elif isinstance(node, Slot):
            words.append(f"{{{node.name}}}")
        elif () not in node.options:
            words.append(example(node.options[0]))
    return " ".join(w for w in words if w)


def _similar(said: str, wanted: str) -> bool:
    """Leicht verhört ("Kücken" statt "Küche"): nie bei Zahlen und Schaltwörtern."""
    if min(len(said), len(wanted)) < 5 or said[0].isdigit():
        return False
    if number_word(said) is not None or number_word(wanted) is not None:
        return False
    if has_control_cue(said) or has_control_cue(wanted):
        return False
    return fuzz.ratio(said, wanted) >= 88


def match(
    pattern: Pattern, text: str, resolver: Resolver | None = None, fuzzy: bool = False
) -> Match | None:
    """Passt der ganze Satz auf das Muster?"""
    found = [(m.start(), m.end()) for m in _WORD.finditer(text)]
    if not found or len(found) > _MAX_WORDS:
        return None
    words = [_word(text[a:b]) for a, b in found]
    who = resolver or Resolver()
    work = 0

    def raw(start: int, end: int) -> str:
        return text[found[start][0] : found[end - 1][1]]

    def slot(node: Slot, at: int, got: Match) -> Iterator[tuple[int, Match]]:
        if at >= len(words):
            return
        if node.kind == "zahl":
            number = parse_number(words[at])
            if number is not None:
                yield at + 1, _with(got, node.name, f"{number:g}")
            return
        if node.kind == "text":
            for end in range(at + 1, len(words) + 1):
                yield end, _with(got, node.name, raw(at, end)[:500])
            return
        for end in range(min(len(words), at + _SPAN[node.kind]), at, -1):
            said = raw(at, end)
            if node.kind == "raum":
                if room := who.room(said):
                    yield end, _with(got, node.name, room)
            elif devices := who.device(said):
                new = _with(got, node.name, " und ".join(name for _, name in devices))
                new.devices[node.name] = [i for i, _ in devices]
                yield end, new

    def run(nodes: Sequence, at: int, got: Match) -> Iterator[tuple[int, Match]]:
        nonlocal work
        work += 1
        if work > _MAX_WORK:
            return
        if not nodes:
            yield at, got
            return
        node, rest = nodes[0], nodes[1:]
        if isinstance(node, Choice):
            for option in node.options:
                yield from run((*option, *rest), at, got)
            return
        if isinstance(node, Slot):
            for end, new in slot(node, at, got):
                yield from run(rest, end, new)
        else:
            if at < len(words) and (
                words[at] == node.text or (fuzzy and _similar(words[at], node.text))
            ):
                yield from run(rest, at + 1, got)
            if node.text in FILLERS and node.text != "ein":
                yield from run(rest, at, got)  # "Wie geht es dir" gilt auch als "Wie geht dir"
        if at < len(words) and words[at] in FILLERS:
            yield from run(nodes, at + 1, got)

    for end, got in run(pattern.nodes, 0, Match()):
        if all(w in FILLERS for w in words[end:]):
            return got
    return None


def _with(got: Match, name: str, value: str) -> Match:
    return Match({**got.values, name: value}, dict(got.devices))
