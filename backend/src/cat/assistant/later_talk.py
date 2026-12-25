"""Geräte später schalten: "Mach das Licht in 10 Minuten aus", "Schließ die Rollos um 20 Uhr".

Ohne das würde das Modell die Zeitangabe übergehen und sofort schalten. Allowlist, Modus und
Risikostufe gelten wie immer (`DeviceService.command`). Türen, Schlösser und Garagen gehen nicht:
Zur Bestätigung müsste dann jemand da sein. Wiederkehrendes ist ein Skill (docs/skills.md).
"""

import re

from cat.assistant import timeparse as tp
from cat.assistant.clock import Clock, Entry
from cat.assistant.turn import Done, Turn
from cat.assistant.words import NUM, flat, tidy
from cat.devices.commands import DeviceError, describe_command, normalize_command
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService
from cat.intents.replies import confirm_many, join_names
from cat.intents.teach import command_word, fit_command
from cat.intents.text import intent_kind, negated_or_reported, tokenize
from cat.quick.house import HouseParser, SetAsk

# "auf 20" ist eine Helligkeit: Als Uhrzeit zählt nur, was eindeutig eine ist.
_CLEAR_TIME = re.compile(r"uhr|halb|viertel|\d:\d|mitternacht")
_AT = re.compile(
    rf"\bum {NUM}(?! ?(?:prozent|%|grad|stufen?|punkte))(?!.*\b(?:heller|dunkler|warmer|kalter|kuhler|hoher|tiefer))"
)
_NOT_A_NAME = frozenset(
    """mach mache schalte schalt stell stelle dreh drehe fahr fahre setz setze lass lasse dimm dimme
    an aus ein auf zu hoch runter herunter rauf ab offen machen ausmachen anmachen ausschalten
    anschalten einschalten abschalten schalten stellen fahren hochfahren runterfahren aufmachen
    zumachen offne offnen schliese schliesen schlies prozent bitte mal dann wieder das die der den dem
    alle alles auch mir uns doch einfach""".split()
)
_PAST = re.compile(r"\b(?:ging|gingen|war|waren|wurde|wurden|hat|hatte|haben|habe|kam)\b")
_ASKS = re.compile(
    r"^(?:was|welche(?:s|r)?(?: \w+)?) (?:ist|sind) (?:noch )?geplant$|"
    r"^welche (?:geplanten )?schaltungen (?:gibt es|sind geplant|habe ich)$"
)
_CANCEL = re.compile(
    r"^(?:losche?|losch|storniere?|entferne?)\b.*\bgeplanten?\b.*\bschaltung(?:en)?$"
)


class LaterTalk:
    def __init__(self, clock: Clock, devices: DeviceService) -> None:
        self.clock = clock
        self._devices = devices
        self._parser = HouseParser(devices)

    async def handle(self, turn: Turn) -> Done | None:
        plain = turn.plain
        planned = self.clock.of("switch")
        if _ASKS.match(plain) or _CANCEL.match(plain):
            if not planned:
                return Done("Es ist keine Schaltung geplant.", "switch_query")
            rows = ". ".join(self.clock.describe(e) for e in planned)
            if _ASKS.match(plain):
                return Done(f"{rows}.", "switch_query")
            await self.clock.remove(planned)
            return Done(f"Okay, gelöscht: {rows}.", "switch_cancel")
        now = self.clock.now()
        when = tp.parse_when(plain, now)
        clear = when.hour is not None and (
            any(_CLEAR_TIME.search(plain[a:b]) for a, b in when.spans)
            or (
                "," not in plain and bool(_AT.search(plain))
            )  # "um acht", aber nicht "um 20 Prozent heller"
        )
        if when.repeat or not (when.delta is not None or clear):
            return None
        rest = tidy(tp.cut(turn.text, when.spans))
        command = command_word(tokenize(rest), rest)
        if command is None or negated_or_reported(rest) or intent_kind(rest) != "act":
            return None
        if _PAST.search(flat(rest)) or not self._devices.mentions_device(rest):
            return None
        moment = tp.resolve(when, now, guess_evening=True)
        if moment is None:
            return Done("Diese Zeit ist schon vorbei.", "switch_set")
        read = self._parser.command(rest, turn.room)  # "die Rollos", "alle Lichter außer Flur"
        if (
            isinstance(read, SetAsk)
            and len(set(read.commands)) == 1
            and read.commands[0][0] not in "+-"
        ):
            return await self._plan(turn, read.specs, read.commands[0], moment.timestamp())
        words = [
            w for w in re.findall(r"[\w-]+", rest) if flat(w) not in _NOT_A_NAME and not w.isdigit()
        ]
        name = " ".join(words)
        specs = self._find(name, turn.room)
        if not specs:

            async def again(answer: Turn) -> Done | None:
                found = self._find(tidy(answer.text), None)
                return await self._plan(turn, found, command, moment.timestamp()) if found else None

            return Done(f"Welches Gerät genau meinst du mit „{name}“?", "ask", again)
        return await self._plan(turn, specs, command, moment.timestamp())

    def _find(self, name: str, room: str | None) -> list[DeviceSpec]:
        if not name:
            return []
        for ref in (name, f"{name} {room}") if room else (name,):
            try:
                return self._devices.resolve_many(ref, control=True)
            except DeviceError:
                continue
        return []

    async def _plan(self, turn: Turn, specs: list[DeviceSpec], word: str, due: float) -> Done:
        if self._devices.control == "readonly":
            return Done("Steuern ist ausgeschaltet, ich kann Geräte nur lesen.", "switch_set")
        if any(s.effective_risk == "high" for s in specs):
            return Done(
                "Türen, Schlösser und Garagen schalte ich nicht zeitversetzt, weil du sie jedes Mal "
                "bestätigen musst.",
                "rejected",
            )
        command = fit_command(specs[0], word)
        try:
            commands = {normalize_command(s, command or word) for s in specs}
        except DeviceError as exc:
            return Done(str(exc), "switch_set")
        if len(commands) != 1:
            return Done(
                "Diese Geräte brauchen verschiedene Befehle, sag sie bitte einzeln.", "switch_set"
            )
        command = commands.pop()
        names = join_names([s.name for s in specs])
        label = describe_command(specs[0], command).replace(f"'{specs[0].name}'", names)
        entry = await self.clock.add(
            "switch", label, turn.room, due, devices=tuple(s.id for s in specs), command=command
        )
        return Done(f"Okay, {self.clock.when(entry)}: {label}.", "switch_set")

    async def run(self, entry: Entry) -> str:
        """Führt die geplante Schaltung aus und gibt den Hinweis für den Chat zurück."""
        done: list[tuple[DeviceSpec, str]] = []
        problems: list[str] = []
        known = {s.id: s for s in self._devices.specs}
        for device_id in entry.devices:
            spec = known.get(device_id)
            if spec is None or spec.effective_risk == "high":
                problems.append(f"Das Gerät {device_id} schalte ich nicht mehr.")
                continue
            try:
                await self._devices.command(device_id, entry.command, source="assistant")
                done.append((spec, entry.command))
            except DeviceError as exc:
                problems.append(str(exc))
        return " ".join(["Wie geplant:", *confirm_many(done), *problems])
