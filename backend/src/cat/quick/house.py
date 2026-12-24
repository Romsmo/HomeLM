"""Geräte schalten und abfragen ohne Sprachmodell (docs/quick.md).

Erkannt wird nur, was sich vollständig lesen lässt: Jedes Wort muss Befehl, Gerät, Raum oder
Füllwort sein. Bleibt etwas übrig ("in fünf Minuten", "wenn es regnet"), passt ein Name nicht genau
oder gibt es mehrere Möglichkeiten, entscheidet das Modell. Türen, Schlösser und Garagen schaltet
dieser Weg nie.
"""

import re
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from cat.assistant.words import strip_lead
from cat.devices.commands import DeviceError, is_controllable, normalize_command
from cat.devices.models import DeviceInfo, DeviceSpec
from cat.devices.service import SHUTTER_STEMS, DeviceService
from cat.intents.replies import join_names, state_line
from cat.intents.text import (
    fold,
    intent_kind,
    negated_or_reported,
    number_word,
    parse_number,
    tokenize,
)
from cat.skills.values import compare

MAX_WORDS = 16
MAX_LISTED = 8

_ON = frozenset("an ein einschalten anschalten anmachen einmachen".split())
_OFF = frozenset("aus ausschalten abschalten ausmachen".split())
_UP = frozenset("auf hoch rauf hochfahren hochmachen hochziehen aufmachen oeffnen oeffne".split())
_DOWN = frozenset(
    "zu runter herunter runterfahren herunterfahren runtermachen runterlassen herunterlassen "
    "zumachen schliessen schliesse schliess".split()
)
# Neben einer Zahl erlaubt: 30 Prozent heißt bei Rollläden immer 30 Prozent geschlossen
_TOWARDS = frozenset("hoch runter herunter schliessen schliesse schliess".split())
_STOP = frozenset("stopp stop stoppe stoppen anhalten".split())
# Verben ohne eigene Richtung
_VERBS = frozenset(
    "mach mache machen schalt schalte schalten stell stelle stellen fahr fahre fahren dreh drehe "
    "drehen setz setze setzen dimm dimme dimmen lass lasse lassen zieh ziehe".split()
)
_NOISE = frozenset(
    "bitte mal doch jetzt kurz schnell eben gerade denn eigentlich noch der die das den dem des "
    "mir uns sofort gleich ganz komplett wieder".split()
)
_PLACE = frozenset("im in am auf bei vom von ueber unter an".split())
_ALL = frozenset("alle alles saemtliche".split())
_LIGHTS = frozenset("licht lichter lampe lampen beleuchtung".split())
_SHUTTERS = frozenset(
    "rollo rollos rollladen rolllaeden rolladen rollaeden jalousie jalousien rolllaeden".split()
)
_AWNINGS = frozenset("markise markisen".split())
_HEATERS = frozenset("heizung heizungen thermostat thermostate".split())
_PLURAL = frozenset(
    "lichter lampen rollos rolllaeden rollaeden jalousien markisen heizungen thermostate".split()
)
_WHOLE_HOUSE = frozenset("haus wohnung ueberall".split())

_ASK_STATE = re.compile(
    r"^(?:ist|sind|steht|stehen|brennt|brennen|laeuft|laufen) (?P<who>.+?) "
    r"(?P<state>an|aus|eingeschaltet|ausgeschaltet|offen|auf|geoeffnet|oben|zu|geschlossen|unten)$"
)
_ASK_BURNS = re.compile(r"^(?:brennt|brennen|laeuft|laufen) (?P<who>.+)$")
_ASK_VALUE = re.compile(
    r"^(?:wie ist (?:der (?:zustand|status|stand)|die stellung) (?:von|vom)|"
    r"(?:was ist|zeig mir|sag mir) (?:der|den) (?:zustand|status) (?:von|vom)|"
    r"(?:zustand|status) (?:von|vom)?|wie (?:weit|hoch|hell) ist) (?P<who>.+?)"
    r"(?: (?:offen|zu|geschlossen|gestellt|eingestellt))?$"
)
_ASK_WARM = re.compile(
    r"^(?:wie (?:warm|kalt) ist es (?:im|in der|in|am|auf der) (?P<room>.+)|"
    r"wie ist die temperatur (?:im|in der|in|am|auf der) (?P<room2>.+)|"
    r"(?:die )?temperatur (?:im |in der |in )?(?P<room3>.+))$"
)
_ASK_WHICH = re.compile(
    r"^welche (?P<kind>\w+)(?: (?:im|in der|in|auf der) (?P<room>.+?))? (?:sind|brennen|stehen)"
    r"(?: (?:im|in der|in|auf der) (?P<room2>.+?))? ?"
    r"(?P<state>an|aus|eingeschaltet|ausgeschaltet|offen|auf|zu|geschlossen)?$"
)
_STATE = {
    "an": "an", "eingeschaltet": "an", "aus": "aus", "ausgeschaltet": "aus", "offen": "offen",
    "auf": "offen", "geoeffnet": "offen", "oben": "offen", "zu": "zu", "geschlossen": "zu",
    "unten": "zu",
}  # fmt: skip


@dataclass(frozen=True)
class SetAsk:
    specs: list[DeviceSpec]
    commands: list[str]  # je Gerät


@dataclass(frozen=True)
class StateAsk:
    specs: list[DeviceSpec]
    state: str = ""  # gefragter Zustand für "Ja" und "Nein"
    listing: Literal["", "which"] = ""
    noun: str = ""


class HouseParser:
    def __init__(self, devices: DeviceService) -> None:
        self._devices = devices

    # --- Befehle ----------------------------------------------------------------------------------

    def command(self, text: str, room: str | None) -> SetAsk | None:
        if intent_kind(text) != "act":
            return None
        words = _tokens(strip_lead(text))
        if not 2 <= len(words) <= MAX_WORDS:
            return None
        read = _read_command(words)
        if read is None:
            return None
        command, unit, rest = read
        specs: list[DeviceSpec] = []
        for part in _split(rest, "und"):
            found = self.find(part, room, unit)
            if not found:
                return None
            specs += [s for s in found if s not in specs]
        commands = []
        for spec in specs:
            if spec.effective_risk == "high" or not is_controllable(spec.type):
                return None
            if unit == "grad" and spec.type != "thermostat":
                return None
            if unit == "prozent" and spec.type not in ("dimmer", "shutter"):
                return None
            try:
                commands.append(normalize_command(spec, command))
            except DeviceError:
                return None
        return SetAsk(specs, commands) if specs else None

    # --- Fragen -----------------------------------------------------------------------------------

    def question(self, text: str, room: str | None) -> StateAsk | None:
        if negated_or_reported(text):
            return None
        plain = " ".join(t for t in _tokens(text) if t not in _QUESTION_NOISE)
        if len(plain.split()) > MAX_WORDS:
            return None
        if found := _ASK_WHICH.match(plain):
            return self._which(found["kind"], found["room"] or found["room2"], found["state"])
        if found := _ASK_WARM.match(plain):
            return self._warm(found["room"] or found["room2"] or found["room3"])
        state = ""
        found = _ASK_STATE.match(plain) or _ASK_BURNS.match(plain) or _ASK_VALUE.match(plain)
        if found is None:
            return None
        if "state" in found.groupdict():
            state = _STATE[found["state"]]
        elif found.re is _ASK_BURNS:
            state = "an"
        specs = self.find(found["who"].split(), room, "", control=False)
        return StateAsk(specs, state) if specs and len(specs) <= MAX_LISTED else None

    def _which(self, kind: str, place: str | None, state: str | None) -> StateAsk | None:
        if state is None and kind not in _LIGHTS:
            return None
        room = self._room(place.split()) if place else None
        if place and room is None:
            return None
        specs = self._of_kind(kind, room)
        if not specs:
            return None
        noun = {True: "Lichter", False: "Rollläden"}[kind in _LIGHTS]
        noun = "Markisen" if kind in _AWNINGS else noun
        return StateAsk(specs, _STATE[state or "an"], "which", noun)

    def _warm(self, place: str) -> StateAsk | None:
        room = self._room(place.split())
        if room is None:
            return None
        found = [
            s
            for s in self._devices.listed_specs
            if s.type == "sensor" and s.room == room and "°" in (self._devices.info(s).unit or "")
        ]
        if len(found) > 1:
            found = [s for s in found if fold(s.name).startswith(("temperatur", "raumtemp"))]
        return StateAsk(found) if len(found) == 1 else None

    # --- Geräte finden ----------------------------------------------------------------------------

    def find(
        self, words: list[str], room: str | None, unit: str = "", control: bool = True
    ) -> list[DeviceSpec]:
        """Die gemeinten Geräte, leer im Zweifel."""
        words = [w for w in words if w not in _NOISE]
        everything = bool(set(words) & _ALL)
        name = [w for w in words if w not in _ALL]
        while name and name[0] in _PLACE:
            name = name[1:]
        if not name:
            return []
        said = " ".join(name)
        lexicon = self._devices.lexicon
        if lexicon is not None and (term := lexicon.lookup(said)):
            return [s for i in term.ids if (s := self._devices.spec(i))]
        if (exact := self._exact(said, control, room)) and not everything:
            return [exact]
        if group := self._kind_in_room(name, room, everything, unit):
            return group
        ref = f"alle {said}" if everything else said
        if not control or any(w[:5] in SHUTTER_STEMS for w in name):
            group = self._devices.named_group(ref)
            if group and _covered(name, group):
                return group
        if everything:
            return []
        plain = [w for w in name if w not in _PLACE]
        try:
            spec = self._devices.resolve(" ".join(plain), only_controllable=control)
        except DeviceError:
            group = self._devices.group_for(said) if control else []
            return group if _covered(plain, group) else []
        if not control and spec.type == "sensor" and not _covered(plain, [spec], strict=True):
            return []
        return [spec] if _covered(plain, [spec]) else []

    def _exact(self, said: str, control: bool, here: str | None) -> DeviceSpec | None:
        """Gleicher Name, auch getrennt gesprochen ("Terrassen Licht"). Heißen mehrere so, gilt das
        im Raum, in dem gesprochen wird."""
        key = said.replace(" ", "")
        hidden = {t for s in self._devices.specs for t in s.twins}
        found = [
            s
            for s in self._devices.specs
            if s.item not in hidden
            and (not control or is_controllable(s.type))
            and any("".join(tokenize(n)) == key for n in (s.name, *s.synonyms))
        ]
        if len(found) > 1 and here:
            found = [s for s in found if fold(s.room) == fold(here)]
        return found[0] if len(found) == 1 else None

    def _room(self, words: list[str]) -> str | None:
        words = [w for w in words if w not in _NOISE and w not in _PLACE]
        key = "".join(words)
        return next(
            (s.room for s in self._devices.listed_specs if "".join(tokenize(s.room)) == key), None
        )

    def _of_kind(self, kind: str, room: str | None) -> list[DeviceSpec]:
        hidden = {t for s in self._devices.specs for t in s.twins}

        def fits(spec: DeviceSpec) -> bool:
            if kind in _LIGHTS:
                return spec.type == "light" or (
                    spec.type in ("dimmer", "switch") and _sounds_like_light(spec.name)
                )
            if kind in _SHUTTERS or kind in _AWNINGS:
                awning = "marki" in fold(f"{spec.name} {spec.room}")
                return spec.type == "shutter" and awning == (kind in _AWNINGS)
            return spec.type == "thermostat" if kind in _HEATERS else False

        return [
            s
            for s in self._devices.listed_specs
            if s.item not in hidden and (room is None or s.room == room) and fits(s)
        ]

    def _kind_in_room(
        self, name: list[str], here: str | None, everything: bool, unit: str
    ) -> list[DeviceSpec]:
        """ "Licht in der Küche", "Küchenlicht", "alle Lichter", im Raum des Satelliten auch nur
        "Licht". Ohne "alle" oder Mehrzahl muss genau ein Gerät passen."""
        kinds = [w for w in name if w in _LIGHTS | _SHUTTERS | _AWNINGS | _HEATERS]
        rest = [w for w in name if w not in kinds and w not in _PLACE]
        room: str | None = None
        whole_house = False
        if len(kinds) == 1 and rest:
            if set(rest) <= _WHOLE_HOUSE:
                whole_house = everything
                if not everything:
                    return []
            else:
                room = self._room(rest)
                if room is None:
                    return []
        elif len(kinds) == 1:
            room = next(
                (s.room for s in self._devices.listed_specs if here and fold(s.room) == fold(here)),
                None,
            )
            if room is None and not everything:
                return []
            if everything:
                room, whole_house = None, True  # "alle Lichter" meint das ganze Haus
        elif len(name) == 1:
            # "Küchenlicht": Raum und Art in einem Wort
            for kind in ("licht", "lampe", "rollo", "rollladen", "heizung", "markise"):
                stem = name[0].removesuffix(kind)
                if stem != name[0] and len(stem) >= 3:
                    room = next(
                        (
                            s.room
                            for s in self._devices.listed_specs
                            if fold(s.room)
                            in (stem, stem.removesuffix("n"), stem.removesuffix("s"))
                        ),
                        None,
                    )
                    kinds = [kind]
                    break
            if room is None:
                return []
        else:
            return []
        found = self._of_kind(kinds[0], None if whole_house else room)
        if everything or kinds[0] in _PLURAL:
            return found
        return found if len(found) == 1 else []

    # --- Antworten --------------------------------------------------------------------------------

    def answer(self, ask: StateAsk, infos: list[DeviceInfo]) -> str:
        pairs = list(zip(ask.specs, infos, strict=True))
        if ask.listing:
            hits = [s.name for s, i in pairs if i.state and compare(i.state, "==", ask.state)]
            unknown = [s.name for s, i in pairs if not i.online or i.state is None]
            word = ask.state
            tail = f" Von {join_names(unknown[:3])} kenne ich den Zustand nicht." if unknown else ""
            if not hits:
                return f"Es sind keine {ask.noun} {word}.{tail}"
            if len(hits) > MAX_LISTED:
                return f"{len(hits)} {ask.noun} sind {word}, zum Beispiel {join_names(hits[:3])}."
            verb = "ist" if len(hits) == 1 else "sind"
            return f"{join_names(hits)} {verb} {word}.{tail}"
        lines = [state_line(s, i) for s, i in pairs]
        known = [i for i in infos if i.online and i.state is not None]
        if not ask.state or len(known) < len(infos):
            return " ".join(lines)
        right = [compare(i.state or "", "==", ask.state) for i in infos]
        if len(pairs) == 1:
            return f"{'Ja' if right[0] else 'Nein'}, {lines[0]}"
        if all(right):
            return f"Ja, {join_names([s.name for s in ask.specs])} sind {ask.state}."
        return f"{'Nicht alle.' if any(right) else 'Nein.'} {' '.join(lines)}"


_QUESTION_NOISE = frozenset(
    "bitte mal doch jetzt gerade denn eigentlich noch momentan aktuell hey cat okay".split()
)


def _tokens(text: str) -> list[str]:
    return ["prozent" if t == "%" else t for t in tokenize(text)]


def _split(words: list[str], sign: str) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    for word in words:
        if word == sign:
            parts.append([])
        else:
            parts[-1].append(word)
    return parts


def _sounds_like_light(name: str) -> bool:
    return any(w in fold(name) for w in ("licht", "lampe", "leucht", "spot", "strahler"))


def _read_command(words: list[str]) -> tuple[str, str, list[str]] | None:
    """(Befehl, Einheit, übrige Wörter) oder None, wenn die Richtung fehlt oder widersprüchlich
    ist."""
    words = [w for w in words if w not in _NOISE]
    rest = [w for w in words if w not in _VERBS]
    had_verb = len(rest) < len(words)
    for at, word in enumerate(rest):
        after = rest[at + 1] if at + 1 < len(rest) else ""
        number = parse_number(word) if word not in ("ein", "eine") else None
        if number is None:
            continue
        unit = after if after in ("prozent", "grad") else ""
        leading = at > 0 and rest[at - 1] in ("auf", "zu")
        if not unit and not (leading and not after):
            continue  # "Lampe 2 an": Die Zahl gehört zum Namen
        left = rest[: at - 1 if leading else at] + rest[at + (2 if unit else 1) :]
        # "Fahr das Rollo runter auf 30 Prozent" ist eindeutig, "öffne ... auf 30" nicht
        left = [w for w in left if w not in _TOWARDS]
        if set(left) & (_ON | _OFF | _UP | _DOWN | _STOP) or any(_number(w) for w in left):
            return None
        return f"{number:g}", unit, left
    directions = {"on": _ON, "off": _OFF, "up": _UP, "down": _DOWN, "stop": _STOP}
    last = rest[-1] if rest else ""
    hits = [(name, w) for name, group in directions.items() for w in rest if w in group]
    # "auf der Terrasse", "an der Decke": Verhältniswort, wenn danach noch die Richtung kommt
    hits = [(n, w) for n, w in hits if w not in ("auf", "an", "zu", "ein") or w == last]
    first = words[0]
    if len(hits) != 1 and {n for n, _ in hits} != {hits[0][0] if hits else ""}:
        return None
    if not hits:
        return None
    command, word = hits[0]
    strong = word.startswith(("oeffn", "schliess", "stopp")) or word == "stop"
    if not (word == last or (strong and (first == word or had_verb))):
        return None
    left = list(rest)
    for _, used in hits:
        # Nur das eine Wort entfernen: bei "auf der Terrasse ... auf" das letzte
        left.reverse()
        left.remove(used)
        left.reverse()
    return command, "", left


def _number(word: str) -> bool:
    return word[0].isdigit() or (number_word(word) is not None and word not in ("ein", "eine"))


def _covered(words: list[str], specs: list[DeviceSpec], strict: bool = False) -> bool:
    """Kommt jedes gesprochene Wort in jedem Gerät vor (Name, Raum, Synonym oder Art)? Sonst hat die
    unscharfe Suche etwas überhört, das den Sinn ändern könnte."""
    if not specs:
        return False
    for spec in specs:
        names = " ".join([spec.name, *([] if strict else [spec.room]), *spec.synonyms, spec.id])
        have = [t for t in tokenize(names.replace("_", " "))]
        for word in words:
            if word in _PLACE or word in _WHOLE_HOUSE:
                continue
            if word in _SHUTTERS and spec.type == "shutter":
                continue
            if word in _LIGHTS and (spec.type == "light" or _sounds_like_light(spec.name)):
                continue
            if word in _HEATERS and spec.type == "thermostat":
                continue
            if not any(_same(word, h) for h in have):
                return False
    return True


def _same(word: str, other: str) -> bool:
    if word[0].isdigit() or other[0].isdigit() or min(len(word), len(other)) < 4:
        return word == other
    longer, shorter = (word, other) if len(word) > len(other) else (other, word)
    if longer.startswith(shorter) and len(longer) - len(shorter) <= 3:
        return True
    return fuzz.ratio(word, other) >= 86
