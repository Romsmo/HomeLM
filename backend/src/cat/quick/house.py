"""Geräte schalten und abfragen ohne Sprachmodell (docs/quick.md).

Erkannt wird nur, was sich vollständig lesen lässt: Jedes Wort muss Befehl, Gerät, Raum oder
Füllwort sein. Bleibt etwas übrig ("in fünf Minuten", "wenn es regnet"), passt ein Name nicht genau
entscheidet das Modell. Sind mehrere Geräte möglich ("Mach das Licht an"), fragt Cat nach, statt zu
raten. Türen, Schlösser und Garagen schaltet dieser Weg nie.
"""

import re
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from cat.assistant.words import strip_lead
from cat.devices.colors import PREFIX, color_name
from cat.devices.commands import DeviceError, is_controllable, normalize_command
from cat.devices.discovery import HELPER_NAME
from cat.devices.models import DeviceInfo, DeviceSpec
from cat.devices.service import SHUTTER_STEMS, DeviceService
from cat.intents.replies import join_names, state_line
from cat.intents.text import (
    fold,
    intent_kind,
    is_question,
    negated_or_reported,
    number_word,
    parse_number,
    tokenize,
)
from cat.quick.wording import simplify
from cat.skills.values import compare

MAX_WORDS = 16
MAX_LISTED = 8

_ON = frozenset("an ein einschalten anschalten anmachen einmachen".split())
_OFF = frozenset("aus ausschalten abschalten ausmachen".split())
_UP = frozenset(
    "auf hoch rauf herauf hinauf hochfahren hochmachen hochziehen aufmachen oeffnen oeffne".split()
)
_DOWN = frozenset(
    "zu runter herunter hinunter runterfahren herunterfahren runtermachen runterlassen herunterlassen "
    "zumachen schliessen schliesse schliess".split()
)
# Neben einer Zahl erlaubt: 30 Prozent heißt bei Rollläden immer 30 Prozent geschlossen
_TOWARDS = frozenset("hoch runter herunter schliessen schliesse schliess".split())
_AS_IS = frozenset("an aus zu offen unten oben".split())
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
_LIGHTS = frozenset("licht lichter lichtern lampe lampen leuchte leuchten beleuchtung".split())
_SHUTTERS = frozenset(
    "rollo rollos rollladen rolllaeden rolladen rollaeden jalousie jalousien rolllaeden".split()
)
_AWNINGS = frozenset("markise markisen".split())
_HEATERS = frozenset("heizung heizungen thermostat thermostate".split())
_PLURAL = frozenset(
    "lichter lichtern lampen leuchten rollos rolllaeden rollaeden jalousien markisen heizungen thermostate".split()
)
_WHOLE_HOUSE = frozenset("haus wohnung ueberall".split())
# Vom jetzigen Stand aus: Wort -> (Richtung, Einheit)
_STEPS = {
    "heller": (1, "prozent"), "dunkler": (-1, "prozent"),
    "waermer": (1, "grad"), "kaelter": (-1, "grad"), "kuehler": (-1, "grad"),
    "tiefer": (1, "lage"), "hoeher": (-1, "lage"),  # Rollläden: 100 Prozent ist zu
}  # fmt: skip
_STEP_SIZE = {"prozent": 20.0, "grad": 1.0, "lage": 20.0}
_LITTLE = frozenset("etwas bisschen wenig leicht minimal".split())
_MUCH = frozenset("viel deutlich".split())
_LONELY = frozenset("deckenlicht deckenlampe hauptlicht".split())  # "das Licht" eines Raums
_REFER = frozenset("es sie ihn das die auch und dort da".split())
LAST_S = 120.0  # "Licht aus" gleich nach "Flurlicht an" meint das Flurlicht
LOUD_STEP, LOUD_MAX = 5.0, 50  # Prozent, wie beim Musik-Player
_POWER = frozenset("betrieb power strom netz standby".split())
MAX_ROOM_LIGHTS = 6
MAX_OPTIONS = 5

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
    r"^(?:wie (?:warm|kalt) ist es (?:im|in der|in|am|auf der) (?P<room>.+)|(?:wie (?:warm|kalt) ist es|welche temperatur (?:haben wir|ist es)|"
    r"wie ist die temperatur|temperatur|wie ?viel grad (?:sind es|haben wir))(?: hier)?|"
    r"wie ist die temperatur (?:im|in der|in|am|auf der) (?P<room2>.+)|"
    r"(?:die )?temperatur (?:im |in der |in )?(?P<room3>.+))$"
)
_ASK_WHICH = re.compile(
    r"^welche (?P<kind>\w+)(?: (?:im|in der|in|auf der) (?P<room>.+?))? (?:sind|brennen|stehen)"
    r"(?: (?:im|in der|in|auf der) (?P<room2>.+?))? ?"
    r"(?P<state>an|aus|eingeschaltet|ausgeschaltet|offen|auf|zu|geschlossen)?$"
)
_ASK_ANY = re.compile(
    r"^(?:ist|sind|brennt|brennen|steht|stehen) (?:hier )?(?:irgendwo |irgendein |irgendeine |irgendwelche "
    r"|ein |eine )+(?P<kind>\w+)(?: (?:im|in der|in|auf der) (?P<room>.+?))? ?"
    r"(?P<state>an|aus|eingeschaltet|offen|auf|zu|geschlossen)?$"
)
_ASK_COUNT = re.compile(
    r"^wie ?viele (?P<kind>\w+)(?: (?:im|in der|in|auf der) (?P<room>.+?))? (?:sind|brennen|stehen) ?"
    r"(?P<state>an|aus|eingeschaltet|ausgeschaltet|offen|auf|zu|geschlossen)?$"
)
_ASK_ALL = re.compile(
    r"^(?:ist|sind|brennen|stehen) (?:alle|alles|saemtliche) (?P<kind>\w+)"
    r"(?: (?:im|in der|in|auf der) (?P<room>.+?))? ?"
    r"(?P<state>an|aus|eingeschaltet|ausgeschaltet|offen|auf|zu|geschlossen)$"
)
_ASK_DONE = re.compile(
    r"^(?:habe|hab) (?:ich|wir) (?P<who>.+?) (?P<did>ausgemacht|ausgeschaltet|angelassen|angemacht|"
    r"zugemacht|geschlossen|aufgemacht|offen gelassen)$"
)
_DID = {
    "ausgemacht": "aus", "ausgeschaltet": "aus", "angelassen": "an", "angemacht": "an",
    "zugemacht": "zu", "geschlossen": "zu", "aufgemacht": "offen", "offen gelassen": "offen",
}  # fmt: skip
_ASK_LIST = re.compile(
    r"^(?:welche|was fuer|nenne? mir (?:alle|deine)|liste (?:alle )?|zeige? mir (?:alle )?) ?"
    r"(?P<kind>geraete|raeume|zimmer|lichter|lampen|rollos|rollladen|rolllaeden|jalousien|markisen|"
    r"heizungen)(?: (?:im|in der|in|auf der) (?P<room>.+?))?"
    r"(?: (?:kennst du|gibt es|habe ich|hab ich|haben wir|hast du|kannst du (?:steuern|schalten)|"
    r"sind (?:im|in der|in|auf der) (?P<room2>.+)|sind verbunden|auf))?(?: (?:im|in der|in|auf der) (?P<room3>.+))?$"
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
    listing: Literal["", "which", "any", "count", "all", "left"] = ""
    noun: str = ""


@dataclass(frozen=True)
class WhichAsk:
    """Der Befehl ist klar, aber es passen mehrere Geräte: nachfragen."""

    kind: str  # "licht", "rollo" ...
    command: str
    unit: str
    options: list[DeviceSpec]


@dataclass(frozen=True)
class SayAsk:
    """Eine Antwort, für die nichts gelesen oder geschaltet werden muss."""

    text: str


class HouseParser:
    def __init__(self, devices: DeviceService) -> None:
        self._devices = devices

    # --- Befehle ----------------------------------------------------------------------------------

    def command(self, text: str, room: str | None) -> SetAsk | WhichAsk | SayAsk | None:
        plain = simplify(strip_lead(text))
        if loud := self._louder(text, plain):
            return loud
        if negated_or_reported(text) or intent_kind(text) != "act" and intent_kind(plain) != "act":
            if not _only_wish(plain) or is_question(text) or negated_or_reported(text):
                return None
        words = _tokens(plain)
        if not 1 <= len(words) <= MAX_WORDS:
            return None
        if _several_ways(words):
            return None
        if words[0] in ("lass", "lasse", "lasst") and words[-1] in _AS_IS:
            return SayAsk("Okay, ich lasse es so.")  # "Lass das Licht an" schaltet nichts
        read = _read_command(words)
        if read is None:
            return None
        command, unit, rest = read
        rest, spared = _spared(rest)
        if not [w for w in rest if w not in _REFER] and (unit or command[0] in "+-"):
            # "Heller", "Auf 40 Prozent": das Gerät von eben, sonst das Licht im Raum
            if last := [s for s, _ in self._devices.last_group(LAST_S)]:
                return self.fit(last, command, unit)
            if unit not in ("prozent", "hell", "farbe") or command[0] not in "+-c":
                return None
            rest = ["licht"]
        specs = self._named(rest, room, unit)
        if not specs:
            return None if spared else self._which_one(rest, room, command, unit)
        if spared:
            without = self._named(spared, room, unit)
            if not without:
                return None
            specs = [s for s in specs if s not in without]
        return self.fit(specs, command, unit)

    def _louder(self, text: str, plain: str) -> SetAsk | None:
        """ "Mach die Yamaha lauter", wenn sie ohne Cats Musik läuft: ihre Lautstärke in openHAB."""
        words = [w for w in _tokens(plain) if w not in _NOISE | _VERBS]
        way = [w for w in words if w in ("lauter", "leiser")]
        name = [w for w in words if w not in way and w not in _LITTLE | _MUCH | {"ein"}]
        if len(way) != 1 or not name or is_question(text) or negated_or_reported(text):
            return None
        volume = _volume_of(self.find(name, None) or self._devices.group_for(" ".join(name)))
        if volume is None:
            return None
        size = LOUD_STEP * (2 if set(words) & _MUCH else 1)
        return SetAsk([volume], [f"{'+' if way[0] == 'lauter' else '-'}{size:g}"])

    def fit(self, specs: list[DeviceSpec], command: str, unit: str) -> SetAsk | SayAsk | None:
        """Der Befehl für diese Geräte, None im Zweifel."""
        if any(s.effective_risk == "high" or not is_controllable(s.type) for s in specs):
            return None
        if volume := _volume_of(specs):  # eine Anlage: Betrieb, Lautstärke, Stumm
            if command in ("on", "off"):  # "Yamaha aus" heißt nicht "stumm aus, Lautstärke null"
                specs = [s for s in specs if _POWER & set(tokenize(s.name))]
                if not specs:
                    return None
            elif unit == "prozent" and command[0] not in "+-":
                if float(command) > LOUD_MAX:
                    return SayAsk(f"Lauter als {LOUD_MAX} Prozent stelle ich die Anlage nicht.")
                specs = [volume]
        if unit == "farbe" and len(specs) > 1:
            specs = [s for s in specs if s.color]  # "Mach das Licht im Bad blau": die es können
        if unit == "farbe" and any(not s.color for s in specs):
            other = [self._colored(s) for s in specs]
            if not all(other):
                return (
                    SayAsk(f"{specs[0].name} kann keine Farben.") if _is_light(specs[0]) else None
                )
            specs = [s for s in other if s]
        if unit in ("prozent", "hell") and command[0] in "+-" or unit == "hell":
            able = [s for s in specs if s.type == "dimmer"]
            if not able:
                if all(_is_light(s) for s in specs):
                    return SayAsk(
                        f"{join_names([s.name for s in specs[:3]])} kann man nicht dimmen."
                    )
                return None
            specs = able
        commands = []
        for spec in specs:
            if unit == "lage" and spec.type != "shutter":
                return None
            if unit == "grad" and spec.type != "thermostat":
                return None
            if unit == "prozent" and spec.type not in ("dimmer", "shutter"):
                return None
            if command[0] in "+-":
                commands.append(command)
                continue
            try:
                commands.append(normalize_command(spec, command))
            except DeviceError:
                return None
        return SetAsk(specs, commands) if specs else None

    def _colored(self, spec: DeviceSpec) -> DeviceSpec | None:
        """In openHAB gibt es eine Lampe oft doppelt: "Lampe OnOff" und "Lampe Farbe"."""
        if spec.color:
            return spec
        mine = _core(spec)
        found = [
            s for s in self._devices.specs if s.color and s.room == spec.room and _core(s) == mine
        ]
        return found[0] if len(found) == 1 else None

    def _named(self, rest: list[str], room: str | None, unit: str) -> list[DeviceSpec]:
        """Alle mit "und" genannten Geräte, leer im Zweifel."""
        specs: list[DeviceSpec] = []
        kind = next((w for w in rest if w in _KINDS), "")
        for part in _split(rest, "und"):
            found = self.find(part, room, unit)
            if not found and kind and self._room(part):
                found = self.find([kind, *part], room, unit)  # "im Flur und in der Küche"
            if not found:
                return []
            specs += [s for s in found if s not in specs]
        return specs

    def _which_one(
        self, rest: list[str], here: str | None, command: str, unit: str
    ) -> SetAsk | WhichAsk | SayAsk | None:
        """ "Mach das Licht an" ohne Raum, "Lampe im Wohnzimmer aus" bei drei Lampen."""
        words = [w for w in rest if w not in _NOISE and w not in _PLACE]
        kinds = [w for w in words if w in _KINDS]
        if unit == "grad" and not words:
            kinds = ["heizung"]
        if len(kinds) != 1 or set(words) & _ALL:
            return None
        others = [w for w in words if w not in kinds]
        room = self._room(others) if others else None
        if others and room is None:
            return None
        options = [
            s
            for s in self._of_kind(kinds[0], room)
            if isinstance(self.fit([s], command, unit), SetAsk)
        ]
        if not options:
            if room and kinds[0] in _LIGHTS and not self._of_kind(kinds[0], room):
                return SayAsk(f"Im Raum {room} kenne ich kein Licht.")
            return None
        if room is None:
            recent = [s for s, _ in self._devices.last_group(LAST_S) if s in options]
            if recent:
                return self.fit(recent, command, unit)
            if command in ("off", "on"):
                now = [s for s in options if _is_on(self._devices.info(s)) == (command == "off")]
                options = now or options
        if len(options) == 1:
            return self.fit(options, command, unit)
        return WhichAsk(kinds[0], command, unit, options)

    def question_for(self, ask: WhichAsk) -> str:
        rooms = list(dict.fromkeys(s.room for s in ask.options))
        names = rooms if len(rooms) > 1 else [s.name for s in ask.options]
        lead = {"m": "Welchen", "f": "Welche", "n": "Welches"}[_GENDER.get(ask.kind, "n")]
        noun = _NOUN.get(ask.kind, "Gerät")
        if len(names) > MAX_OPTIONS:
            return f"{lead} {noun} meinst du? Sag zum Beispiel {join_or(names[:3])} oder alle."
        return f"{lead} {noun} meinst du: {join_or([*names, 'alle'])}?"

    def chosen(self, ask: WhichAsk, text: str) -> SetAsk | WhichAsk | SayAsk | None:
        """Die Antwort auf `question_for`: ein Raum, ein Gerät oder "alle"."""
        words = [w for w in _tokens(strip_lead(text)) if w not in _NOISE | _PLACE | _QUESTION_NOISE]
        names = [w for w in words if w not in _KINDS and w not in ("und", "beide")]
        if not words or len(words) > 8:
            return None
        if set(words) & (_ALL | {"beide", "ueberall"}) and not set(names) - _ALL - {"ueberall"}:
            return self.fit(ask.options, ask.command, ask.unit)
        if not names:
            return None
        picked: list[DeviceSpec] = []
        for part in _split(words, "und"):
            part = [w for w in part if w not in _KINDS]
            room = self._room(part) if part else None
            found = [s for s in ask.options if room and s.room == room] or [
                s for s in ask.options if part and _covered(part, [s])
            ]
            if not found:
                return None
            picked += [s for s in found if s not in picked]
        same_room = len({s.room for s in picked}) == 1
        if len(picked) > 1 and same_room and len({s.room for s in ask.options}) == 1:
            return None
        return self.fit(picked, ask.command, ask.unit)

    # --- Fragen -----------------------------------------------------------------------------------

    def question(self, text: str, room: str | None) -> StateAsk | SayAsk | None:
        if negated_or_reported(text):
            return None
        plain = " ".join(t for t in _tokens(strip_lead(text)) if t not in _QUESTION_NOISE)
        plain = _reworded(plain)
        if len(plain.split()) > MAX_WORDS:
            return None
        if found := _ASK_LIST.match(plain):
            if listed := self._list(
                found["kind"], found["room"] or found["room2"] or found["room3"]
            ):
                return listed
        for pattern, listing in ((_ASK_ANY, "any"), (_ASK_COUNT, "count"), (_ASK_ALL, "all")):
            if found := pattern.match(plain):
                return self._which(found["kind"], found["room"], found["state"], listing)
        if found := _ASK_DONE.match(plain):
            state, who = _DID[found["did"]], found["who"].split()
            kind = next((w for w in who if w in _KINDS), "")
            if len([w for w in who if w not in _NOISE]) == 1 and kind and not room:
                left = "an" if state in ("aus", "an") else "offen"
                how = "any" if state in ("an", "offen") else "left"
                return self._which(kind, None, left, how)
            specs = self.find(who, room, "", control=False)
            return StateAsk(specs, state) if specs and len(specs) <= MAX_LISTED else None
        if found := _ASK_WHICH.match(plain):
            return self._which(found["kind"], found["room"] or found["room2"], found["state"])
        if found := _ASK_WARM.match(plain):
            place = found["room"] or found["room2"] or found["room3"] or room
            told = self._warm(place) if place else None
            if place is room and isinstance(told, SayAsk) and "hier" not in plain.split():
                return None  # ohne Fühler im Raum ist eher das Wetter gemeint
            return told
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

    def _list(self, kind: str, place: str | None) -> SayAsk | None:
        """ "Welche Geräte gibt es in der Küche?" """
        room = self._room(place.split()) if place else None
        if place and room is None:
            return None
        hidden = {t for s in self._devices.specs for t in s.twins}
        listed = [s for s in self._devices.listed_specs if s.item not in hidden]
        rooms = list(dict.fromkeys(s.room for s in listed))
        if kind in ("raeume", "zimmer"):
            return SayAsk(f"Ich kenne {len(rooms)} Räume: {join_names(rooms)}.") if rooms else None
        where = f" ({room})" if room else ""
        if kind == "geraete":
            found = [s for s in listed if is_controllable(s.type) and room in (None, s.room)]
            if room is None and len(found) > MAX_LISTED:
                return SayAsk(
                    f"Ich kann {len(found)} Geräte in {len(rooms)} Räumen steuern. Frag mich zum "
                    f"Beispiel, welche Geräte es in einem Raum gibt: {join_names(rooms[:8])}."
                )
        else:
            found = self._of_kind(kind, room)
        if not found:
            return SayAsk(f"Dazu kenne ich keine Geräte{where}.")
        names = [s.name for s in found]
        more = f" und {len(names) - 12} weitere" if len(names) > 12 else ""
        shown = ", ".join(names[:12]) if more else ", ".join(names[:-1]) + " und " + names[-1]
        if len(names) == 1:
            shown = names[0]
        if room:
            return SayAsk(f"Im Raum {room}: {shown}{more}.")
        return SayAsk(f"Das {'sind' if len(names) > 1 else 'ist'}: {shown}{more}.")

    def _which(
        self,
        kind: str,
        place: str | None,
        state: str | None,
        listing: Literal["which", "any", "count", "all", "left"] = "which",
    ) -> StateAsk | SayAsk | None:
        if kind in _OPENINGS:
            return self._openings(kind, place, state or "offen", listing)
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
        return StateAsk(specs, _STATE[state or "an"], listing, noun)

    def _openings(
        self, kind: str, place: str | None, state: str,
        listing: Literal["which", "any", "count", "all", "left"],
    ) -> StateAsk | SayAsk | None:  # fmt: skip
        """ "Ist irgendwo ein Fenster offen?" Nur lesen, geschaltet wird hier nichts."""
        noun, stem = _OPENINGS[kind]
        room = self._room(place.split()) if place else None
        if _STATE[state] not in ("offen", "zu") or place and room is None:
            return None
        specs = [
            s
            for s in self._devices.listed_specs
            if s.type in ("sensor", "door")
            and re.search(rf"{stem}(?:en|kontakt|status|sensor)?\b", fold(s.name))
            and room in (None, s.room)
            and fold(self._devices.info(s).state or "") in _OPEN_STATES
        ]
        if not specs:
            where = f" im Raum {room}" if room else ""
            return SayAsk(f"Ich kenne{where} keine {noun}, die mir offen oder zu melden.")
        return StateAsk(specs, _STATE[state], listing, noun)

    def _warm(self, place: str) -> StateAsk | SayAsk | None:
        room = self._room(tokenize(place))
        if room is None:
            return None
        found = [
            s
            for s in self._devices.listed_specs
            if s.type == "sensor"
            and s.room == room
            and (
                "°" in (self._devices.info(s).unit or "")
                or (
                    self._devices.info(s).unit is None
                    and fold(s.name).startswith(("temperatur", "raumtemp"))
                )
            )
        ]
        if len(found) > 1:
            found = [s for s in found if fold(s.name).startswith(("temperatur", "raumtemp"))]
        if not found:  # ohne Fühler: der eingestellte Wert der Heizung
            found = [
                s for s in self._devices.listed_specs if s.type == "thermostat" and s.room == room
            ]
        if not found:
            return SayAsk(f"Im Raum {room} kenne ich keinen Temperaturfühler.")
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
        if all(w in _KINDS for w in plain):
            return []  # nur "Licht": die unscharfe Suche fände "Lichterketten", `_which_one` fragt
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
        rooms = {"".join(tokenize(s.room)): s.room for s in self._devices.listed_specs}
        short = key.removesuffix("zimmer")
        for name in (key, key.removesuffix("s"), short, short.removesuffix("e"), f"{key}zimmer"):
            if name and name in rooms:  # "des Flurs", "Badezimmer" heißt in openHAB "Bad"
                return rooms[name]
        return None

    def _of_kind(self, kind: str, room: str | None) -> list[DeviceSpec]:
        hidden = {t for s in self._devices.specs for t in s.twins}

        def fits(spec: DeviceSpec) -> bool:
            if kind in _LIGHTS:
                if HELPER_NAME.search(spec.name):  # "Zeitschaltung Weihnachtsbeleuchtung"
                    return False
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
            # "Rollos runter" ohne Raum: Die Mehrzahl meint alle.
            everything = everything or (room is None and kinds[0] in _PLURAL)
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
        if kinds[0] in _LIGHTS and unit in ("prozent", "hell", "farbe"):
            able = [s for s in found if (s.color if unit == "farbe" else s.type == "dimmer")]
            found = able or found  # "Dimm das Licht": die Lampen, die es können
        if everything or kinds[0] in _PLURAL or len(found) == 1:
            return found
        if kinds[0] != "licht" or unit == "farbe" and not any(s.color for s in found):
            return []
        # "Das Licht im Wohnzimmer": die eine Hauptlampe, sonst alles, was dort leuchtet
        main = [s for s in found if _core(s) <= {fold(s.room), *tokenize(s.room)} | _LONELY]
        if len(main) == 1:
            return main
        return found if len(found) <= MAX_ROOM_LIGHTS else []

    # --- Antworten --------------------------------------------------------------------------------

    def answer(self, ask: StateAsk, infos: list[DeviceInfo]) -> str:
        pairs = list(zip(ask.specs, infos, strict=True))
        if ask.listing:
            hits = [s.name for s, i in pairs if i.state and compare(i.state, "==", ask.state)]
            unknown = [s.name for s, i in pairs if not i.online or i.state is None]
            word = ask.state
            if ask.listing == "all":
                misses = [
                    s.name for s, i in pairs if i.state and not compare(i.state, "==", ask.state)
                ]
                if not misses:
                    return f"Ja, alle {ask.noun} sind {word}." if hits else "Das weiß ich nicht."
                if len(misses) > MAX_LISTED:
                    return f"Nein, bei {len(misses)} {_dative(ask.noun)} ist es anders."
                return (
                    f"Nein, {join_names(misses)} {'ist' if len(misses) == 1 else 'sind'} es nicht."
                )
            if ask.listing == "left":  # "Habe ich das Licht ausgemacht?"
                if not hits:
                    return "Ja, alles ist aus." if word == "an" else "Ja, alles ist zu."
                verb = "ist" if len(hits) == 1 else "sind"
                return f"Nein, {join_names(hits[:MAX_LISTED])} {verb} noch {word}."
            tail = f" Von {join_names(unknown[:3])} kenne ich den Zustand nicht." if unknown else ""
            if not hits:
                lead = "Nein, es" if ask.listing == "any" else "Es"
                return f"{lead} sind keine {ask.noun} {word}.{tail}"
            if ask.listing == "count" and len(hits) > 1:
                shown = f": {join_names(hits)}" if len(hits) <= MAX_LISTED else ""
                return f"{len(hits)} {ask.noun} sind {word}{shown}."
            if len(hits) > MAX_LISTED:
                return f"{len(hits)} {ask.noun} sind {word}, zum Beispiel {join_names(hits[:3])}."
            verb = "ist" if len(hits) == 1 else "sind"
            lead = "Ja, " if ask.listing == "any" else ""
            return f"{lead}{join_names(hits)} {verb} {word}.{tail}"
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


# Gesprochenes Wort -> (Mehrzahl, Wortstamm im Gerätenamen)
_OPENINGS = {
    "fenster": ("Fenster", "fenster"), "fenstern": ("Fenster", "fenster"),
    "tuer": ("Türen", "tuer"), "tueren": ("Türen", "tuer"),
}  # fmt: skip
_OPEN_STATES = frozenset(("open", "closed", "offen", "zu", "geschlossen"))
_KINDS = _LIGHTS | _SHUTTERS | _AWNINGS | _HEATERS
_NOUN = {
    "licht": "Licht", "lampe": "Lampe", "beleuchtung": "Licht", "heizung": "Heizung",
    "thermostat": "Thermostat", "markise": "Markise", "rollo": "Rollo", "jalousie": "Jalousie",
    "rollladen": "Rollladen", "rolladen": "Rollladen",
}  # fmt: skip
_GENDER = {
    "lampe": "f", "heizung": "f", "markise": "f", "jalousie": "f", "rollladen": "m",
    "rolladen": "m",
}  # fmt: skip


def join_or(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} oder {names[-1]}"


def _dative(noun: str) -> str:
    return noun if noun.endswith("n") else f"{noun}n"


def _is_on(info: DeviceInfo) -> bool | None:
    if info.state is None or not info.online:
        return None
    return compare(info.state, "==", "an")


def _volume_of(specs: list[DeviceSpec]) -> DeviceSpec | None:
    """Der Lautstärkeregler, wenn die Geräte zusammen eine Musikanlage sind."""
    if len(specs) < 2:
        return None
    found = [
        s for s in specs if s.type == "dimmer" and {"lautstaerke", "volume"} & set(tokenize(s.name))
    ]
    return found[0] if len(found) == 1 else None


def _is_light(spec: DeviceSpec) -> bool:
    return spec.type in ("light", "dimmer") or _sounds_like_light(spec.name)


_TECH = frozenset("farbe onoff on off only helligkeit dimmer color schalter licht lampe".split())


def _core(spec: DeviceSpec) -> set[str]:
    """Der Name ohne Art und Technik: "Hue Lampe West Farbe" -> {"hue", "west"}."""
    return {t for t in tokenize(spec.name) if t not in _TECH}


def _reworded(plain: str) -> str:
    """Andere Fragestellungen auf die bekannten zurückführen."""
    for pattern, new in _QUESTIONS:
        plain = pattern.sub(new, plain)
    return plain


_QUESTIONS = tuple(
    (re.compile(a), b)
    for a, b in (
        (r"^(?P<x>(?:ist|sind|steht|stehen) .+ (?:an|aus|offen|zu|auf)) oder nicht$", r"\g<x>"),
        (r"^(?:ist|sind|steht|stehen) (?P<x>.+) (?:an|aus|offen|zu|auf) oder (?:an|aus|offen|zu|auf)$", r"wie weit ist \g<x>"),
        (r"^(?:ist|brennt) irgendwo (?:das )?licht(?: an)?$", "ist irgendein licht an"),
        (r"^(?:ist|sind) irgendwo (?:ein |eine |noch )*(rollos?|fenster|tuer|tueren|markisen?) ", r"ist irgendein \1 "),
        (r"^(?:welche temperatur (?:ist|hat|haben wir)|wie ?viel grad (?:sind|ist|hat|haben wir)"
         r"(?: es)?) (?=(?:im|in|am|auf) )", "wie warm ist es "),
        (r"^(?:welche temperatur|wie ?viel grad) hat (?:das |die |der )?(?P<x>.+)$", r"wie warm ist es in \g<x>"),
        (r"^wie (?:warm|kalt) ist (?:das|die) (?P<x>\w+)$", r"wie warm ist es in \g<x>"),
        (r"^wie (?:ist|sind) (?P<x>.+) (?:eingestellt|gestellt)$", r"wie weit ist \g<x>"),
        (r"^wie weit sind (?P<x>.+?)(?: (?:unten|oben|drausen|offen|zu))?$", r"wie weit ist \g<x>"),
        (r"^wo (?:brennt|ist)(?: ueberall)? licht(?: an)?$", "welche lichter sind an"),
        (r"^sind alle (?P<k>fenster|tueren) (?P<s>zu|geschlossen|offen)$", r"sind alle \g<k> \g<s>"),
        (r"^auf wie ?viel (?:grad|prozent) (?:steht|ist) ", "wie weit ist "),
        (r"^(?:was|wie) steht (?P<x>.+)$", r"wie weit ist \g<x>"),
        (r"^sag(?:e|en)? (?:mir )?ob (?P<x>.+) (?P<s>an|aus|offen|zu) (?P<v>ist|sind)$", r"\g<v> \g<x> \g<s>"),
        (r"^ob (?P<x>.+) (?P<s>an|aus|offen|zu) (?P<v>ist|sind)$", r"\g<v> \g<x> \g<s>"),
    )
)  # fmt: skip


def _only_wish(plain: str) -> bool:
    """ "Stehlampe heller", "Leselampe rot": ein Wunsch ohne Schaltwort."""
    words = set(_tokens(plain))
    return bool(words & _STEPS.keys()) or any(color_name(w) for w in words)


def _spared(rest: list[str]) -> tuple[list[str], list[str]]:
    """ "alle Lichter außer Flur" -> (["alle", "lichter"], ["flur"])."""
    if "ausser" not in rest:
        return rest, []
    at = rest.index("ausser")
    return rest[:at], rest[at + 1 :]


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
    if step := next((w for w in rest if w in _STEPS), None):
        return _read_step(rest, step)
    if color := next((w for w in rest if color_name(w)), None):
        left = [w for w in rest if w != color]
        if set(left) & (_ON | _OFF | _UP | _DOWN | _STOP) - {"auf", "an", "zu", "ein"}:
            return None
        if any(_number(w) for w in left) or left[-1:] in (["an"], ["aus"]):
            return None
        at = rest.index(color)
        if at and rest[at - 1] == "auf":
            del left[at - 1]
        return f"{PREFIX}{color_name(color)}", "farbe", left
    for at, word in enumerate(rest):
        after = rest[at + 1] if at + 1 < len(rest) else ""
        number = parse_number(word) if word not in ("ein", "eine") else None
        if number is None:
            continue
        unit = after if after in ("prozent", "grad", "hell") else ""
        leading = at > 0 and rest[at - 1] in ("auf", "zu")
        if not unit and not (leading and not after):
            continue  # "Lampe 2 an": Die Zahl gehört zum Namen
        left = rest[: at - 1 if leading else at] + rest[at + (2 if unit else 1) :]
        if not unit:  # "Licht im Wohnzimmer auf dreißig"
            unit = "grad" if set(left) & _HEATERS else unit
            unit = "prozent" if set(left) & (_LIGHTS | _SHUTTERS | _AWNINGS) else unit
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


def _several_ways(words: list[str]) -> bool:
    """ "Stehlampe an und die Leselampe aus" sind zwei Befehle, nicht zwei Geräte für einen."""
    ways = _ON | _OFF | _UP | _DOWN | _STOP | _STEPS.keys() | {"prozent", "grad"}
    return any(p and (p[-1] in ways or _number(p[-1])) for p in _split(words, "und")[:-1])


def _read_step(rest: list[str], step: str) -> tuple[str, str, list[str]] | None:
    """ "Stehlampe um 20 Prozent heller", "Heizung Bad zwei Grad wärmer"."""
    sign, unit = _STEPS[step]
    size = _STEP_SIZE[unit]
    left = [w for w in rest if w != step]
    if set(left) & _LITTLE:
        size /= 2
    elif set(left) & _MUCH:
        size *= 2
    left = [w for w in left if w not in _LITTLE | _MUCH and w not in ("ein", "um")]
    if unit in left:
        at = left.index(unit)
        number = parse_number(left[at - 1]) if at else None
        if number is None or not 0 < number <= 100:
            return None
        size, left = number, left[: at - 1] + left[at + 1 :]
    if set(left) & (_ON | _OFF | _UP | _DOWN | _STOP | {"prozent", "grad"}) - {"an", "auf", "zu"}:
        return None
    return f"{'+' if sign > 0 else '-'}{size:g}", unit, left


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
