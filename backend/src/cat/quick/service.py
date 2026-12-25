"""Quick-Response: die erste Stufe vor lokalem Modell und Claude (docs/quick.md).

Eigene Sätze des Nutzers gehen vor den eingebauten. Trifft nichts genau, gibt es None zurück, und
das Modell ist dran. Aktionen laufen über denselben Weg wie Skills (Allowlist, Risikostufen,
Bestätigung, Sandbox), Antworten kommen ohne Wartezeit aus einer Liste.
"""

import asyncio
import logging
import re
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace

from cat.assistant.turn import Done, Turn
from cat.audit import AuditLog
from cat.devices.colors import PREFIX
from cat.devices.commands import DeviceError, describe_command
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService
from cat.intents.replies import confirm_group, confirm_many
from cat.intents.text import fold, tokenize
from cat.quick.check import compile_draft, read_phrases
from cat.quick.house import HouseParser, SayAsk, SetAsk, StateAsk, WhichAsk
from cat.quick.model import Builtin, DeviceReplies, Draft, Entry
from cat.quick.patterns import Match, Resolver, compile_pattern, example, match
from cat.quick.replies import DEVICE_LABELS, DEVICE_REPLIES, Job, Picker
from cat.quick.store import MAX_ENTRIES, QuickStore
from cat.scripts.model import Script
from cat.scripts.service import ScriptLibrary
from cat.skills.check import SkillError
from cat.skills.describe import Describer
from cat.skills.model import SayStep, ScriptStep, Skill, Step, walk
from cat.skills.runner import dry_run
from cat.skills.service import QuickRun, SkillService
from cat.skills.speech import match_start

log = logging.getLogger("cat.quick")

MANY = 4  # ab so vielen Geräten nennt die Antwort nur die Anzahl
MAX_CHARS = 300
PARALLEL = 6


@dataclass(frozen=True)
class Area:
    """Ein eingebauter Bereich, der ohne Modell antwortet."""

    key: str
    label: str
    examples: tuple[str, ...]
    fixed: bool = False  # lässt sich nicht abschalten: Das Modell könnte es nicht ersetzen


AREAS = (
    Area(
        "geraete",
        "Geräte schalten",
        ("Mach das Licht im Flur an", "Rollo Büro auf 50 Prozent", "Alle Lichter aus"),
    ),
    Area(
        "zustaende",
        "Zustände abfragen",
        ("Ist das Rollo zu?", "Welche Lichter sind an?", "Wie warm ist es im Bad?"),
    ),
    Area(
        "auskunft",
        "Uhrzeit, Datum, Rechnen, Umrechnen, Zufall",
        ("Wie spät ist es?", "Was ist 12 mal 7?", "Wirf eine Münze"),
    ),
    Area("wetter", "Wetter", ("Wie wird das Wetter morgen?",)),
    Area(
        "internet",
        "Ort, Lexikon, Bundesliga und Websuche",
        ("Wo wohne ich?", "Wer war Albert Einstein?", "Google mal, wann es schneit"),
    ),
    Area("smalltalk", "Danke, Hallo und Ähnliches", ("Danke", "Guten Morgen")),
    Area(
        "unterhaltung",
        "Witze, Rätsel, Spiele",
        ("Erzähl einen Witz", "Gib mir ein Rätsel", "Schere, Stein, Papier"),
    ),
    Area("hilfe", "Hilfe", ("Was kannst du?", "Was kannst du mit Timern?")),
    Area(
        "grenzen",
        "Sofort sagen, was Cat nicht kann",
        ("Ruf Mama an", "Bestell Waschmittel"),
    ),
    Area(
        "zeit",
        "Timer, Wecker und Erinnerungen",
        ("Stell einen Timer auf 10 Minuten", "Weck mich morgen um 7"),
        fixed=True,
    ),
    Area("listen", "Listen", ("Setz Milch auf die Einkaufsliste",), fixed=True),
    Area(
        "haus",
        "Durchsagen, Lautstärke und Ton",
        ("Sag in der Küche, dass das Essen fertig ist", "Leiser"),
        fixed=True,
    ),
    Area(
        "kalender",
        "Kalender",
        ("Welche Termine habe ich morgen?", "Wann ist der Zahnarzt?"),
        fixed=True,
    ),
    Area("szenarien", "Szenarien und Skills", ("Filmabend",), fixed=True),
    Area(
        "rueckgaengig",
        "Rückgängig, Korrekturen und Begriffe",
        ("Mach das rückgängig", "Mit Dachrollos meine ich ..."),
        fixed=True,
    ),
)
_OPTIONAL = {a.key for a in AREAS if not a.fixed}


def _reply_kind(spec: DeviceSpec, command: str) -> str:
    if command in DEVICE_REPLIES:
        return command
    return "grad" if spec.type == "thermostat" else "prozent"


class QuickService:
    def __init__(
        self,
        store: QuickStore,
        devices: DeviceService,
        skills: SkillService,
        scripts: ScriptLibrary,
        audit: AuditLog,
        enabled: Callable[[], bool],
    ) -> None:
        self.store = store
        self.scripts = scripts
        self._devices = devices
        self._skills = skills
        self._audit = audit
        self._enabled = enabled
        self._house = HouseParser(devices)
        self._picker = Picker()
        skills.phrase_taken = self.phrase_taken

    @property
    def enabled(self) -> bool:
        return self._enabled()

    def on(self, area: str) -> bool:
        """Antwortet dieser eingebaute Bereich ohne Modell?"""
        return not self.enabled or area not in self.store.builtin.off

    # --- Gespräch: eigene Einträge ----------------------------------------------------------------

    async def intercept(self, text: str, room: str | None) -> str | None:
        """Antwort eines eigenen Eintrags, sonst None."""
        if not self.enabled or len(text) > MAX_CHARS:
            return None
        found = self.find(text)
        if found is None:
            return None
        entry, got = found
        return await self.run(entry, got, room)

    def find(self, text: str, entries: list[Entry] | None = None) -> tuple[Entry, Match] | None:
        """Der genaueste passende Eintrag. Erst wörtlich, dann mit kleinen Hörfehlern."""
        rows = [
            (compile_pattern(phrase), entry)
            for entry in (self.store.all() if entries is None else entries)
            if entry.enabled
            for phrase in entry.phrases
        ]
        # Ohne Platzhalter zuerst, danach mit dem meisten festen Text
        rows.sort(key=lambda row: (bool(row[0].slots), -row[0].weight))
        resolver = Resolver(self._devices_in, self._room)
        for fuzzy in (False, True):
            for pattern, entry in rows:
                if got := match(pattern, text, resolver, fuzzy):
                    return entry, got
        return None

    def _devices_in(self, said: str) -> list[tuple[str, str]]:
        found = self._house.find(tokenize(said), None, control=False)
        return [(s.id, s.name) for s in found]

    def _room(self, said: str) -> str | None:
        key = "".join(
            tokenize(re.sub(r"^(?:der|die|das|dem|den)\s+", "", said.strip(), flags=re.I))
        )
        rooms = {s.room for s in self._devices.listed_specs}
        return next((r for r in rooms if "".join(tokenize(r)) == key), None)

    async def run(self, entry: Entry, got: Match, room: str | None) -> str:
        reply = self._picker.pick(entry.id, self._texts(entry))
        skill = Skill(id=f"quick-{entry.id}", name=entry.name, steps=entry.steps)
        text = await self._skills.run_now(skill, got.values, room, QuickRun(reply, got.devices))
        if self.store.get(entry.id) is entry:
            entry.uses += 1
            entry.last_used = time.time()
            await asyncio.to_thread(self.store.save)
        return text

    @staticmethod
    def _texts(entry: Entry) -> list[str]:
        return [*entry.replies, *(entry.variants if entry.creative else [])]

    # --- Gespräch: Geräte -------------------------------------------------------------------------

    async def house(self, text: str, room: str | None) -> Done | None:
        """Geräte schalten oder abfragen, wenn der Satz eindeutig ist, sonst None. Fehlt nur,
        welches Gerät gemeint ist, fragt die Antwort danach."""
        if not self.enabled or len(text) > MAX_CHARS:
            return None
        if self.on("geraete") and (ask := self._house.command(text, room)):
            return await self._do(ask)
        if self.on("zustaende") and (asked := self._house.question(text, room)):
            told = asked.text if isinstance(asked, SayAsk) else await self._read(asked)
            return Done(told, "state")
        return None

    async def _do(self, ask: SetAsk | WhichAsk | SayAsk) -> Done:
        if isinstance(ask, SayAsk):
            return Done(ask.text, "device")
        if isinstance(ask, SetAsk):
            return Done(await self._set(ask), "device")
        if self._devices.control == "readonly":
            return Done("Steuern ist ausgeschaltet, ich kann Geräte nur lesen.", "device")

        async def chosen(turn: Turn) -> Done | None:
            picked = self._house.chosen(ask, turn.text)
            return await self._do(picked) if picked else None

        return Done(self._house.question_for(ask), "ask", chosen)

    def room_in(self, text: str) -> str | None:
        """Der Raum, den ein Satz nennt ("Mach in der Küche das Licht an")."""
        said = "".join(tokenize(text))
        words = set(tokenize(text))
        rooms = sorted({s.room for s in self._devices.listed_specs}, key=len, reverse=True)
        for room in rooms:
            key = tokenize(room)
            if (len(key) == 1 and key[0] in words) or (len(key) > 1 and "".join(key) in said):
                return room
        return None

    def needs_choice(self, text: str, room: str | None) -> bool:
        """Verstanden bis auf das Gerät: "Mach das Licht an" bei mehreren Lampen."""
        return (
            self.enabled
            and self.on("geraete")
            and isinstance(self._house.command(text, room), WhichAsk)
        )

    def preview_house(self, text: str, room: str | None = None) -> tuple[str, str] | None:
        """Was `house` ohne Rückfrage täte, ohne es zu tun: (Bereich, Geräte)."""
        if not self.enabled:
            return None
        if self.on("geraete") and (ask := self._house.command(text, room)):
            if not isinstance(ask, SetAsk):
                return None
            what = ", ".join(
                f"{s.name} {c}" if c[0] in "+-" else describe_command(s, c)
                for s, c in zip(ask.specs, ask.commands, strict=True)
            )
            return "Geräte schalten", what[:300]
        if self.on("zustaende") and (asked := self._house.question(text, room)):
            names = (
                asked.text if isinstance(asked, SayAsk) else ", ".join(s.name for s in asked.specs)
            )
            return "Zustände abfragen", names[:300]
        return None

    async def _absolute(self, spec: DeviceSpec, command: str) -> str:
        """ "+20" vom jetzigen Stand aus. Wirft DeviceError, wenn der Stand unbekannt ist."""
        if command[0] not in "+-":
            return command
        info = await self._devices.refresh_one(spec, notify=False)
        raw = {"ON": "100", "OFF": "0"}.get((info.state or "").upper(), info.state or "")
        try:
            now = float(raw)
        except ValueError:
            raise DeviceError(
                f"Wie {spec.name} gerade steht, weiß ich nicht. Sag mir bitte den genauen Wert."
            ) from None
        low, high = (5.0, 30.0) if spec.type == "thermostat" else (0.0, 100.0)
        wanted = min(high, max(low, now + float(command)))
        if spec.type == "dimmer" and wanted == 0 and now > 5:
            wanted = 5.0  # "dunkler" schaltet nicht ganz aus
        if wanted == now:
            edge = "schon am Anschlag" if now else "schon aus"
            if spec.type == "dimmer" and now >= 100:
                edge = "schon ganz hell"
            raise DeviceError(f"{spec.name} ist {edge}.")
        return f"{wanted:g}"

    async def _set(self, ask: SetAsk) -> str:
        limit = asyncio.Semaphore(PARALLEL)

        async def send(spec: DeviceSpec, wanted: str) -> tuple[str, str | None]:
            async with limit:
                try:
                    command = await self._absolute(spec, wanted)
                    await self._devices.command_detailed(
                        spec.id, command, source="quick", settle=False
                    )
                except DeviceError as exc:
                    return wanted, str(exc)
            return command, None

        results = await asyncio.gather(
            *(send(s, c) for s, c in zip(ask.specs, ask.commands, strict=True))
        )
        done = [
            (spec, command)
            for spec, (command, problem) in zip(ask.specs, results, strict=True)
            if problem is None
        ]
        failed = list(dict.fromkeys(p for _, p in results if p))
        lines = [self._confirm(done)] if done else []
        await self._audit.record(
            "quick_device",
            {"devices": [s.id for s in ask.specs], "command": ask.commands[0]},
            " ".join([*lines, *failed]),
            ok=not failed,
            source="quick",
        )
        return " ".join([*lines, *failed[:3]])

    def _confirm(self, done: list[tuple[DeviceSpec, str]]) -> str:
        if len(done) == 1 and not done[0][1].startswith(PREFIX):
            spec, command = done[0]
            kind = _reply_kind(spec, command)
            text = self._picker.pick(f"device-{kind}", self.device_texts(kind))
            return text.replace("{geraet}", spec.name).replace("{wert}", command.replace(".", ","))
        if len({c for _, c in done}) == 1 and len(done) > MANY:
            return confirm_group([s for s, _ in done], done[0][1])
        return " ".join(confirm_many(done))

    async def _read(self, ask: StateAsk) -> str:
        if ask.listing:  # viele Geräte: der zuletzt gemeldete Zustand reicht
            infos = [self._devices.info(s) for s in ask.specs]
        else:
            infos = list(await asyncio.gather(*(self._devices.refresh_one(s) for s in ask.specs)))
            if len(ask.specs) == 1:
                self._devices.last_device = ask.specs[0].id  # "Mach es aus"
        text = self._house.answer(ask, infos)
        await self._audit.record(
            "quick_state", {"devices": [s.id for s in ask.specs][:20]}, text, source="quick"
        )
        return text

    # --- Eingebaute Antworten ---------------------------------------------------------------------

    def device_texts(self, kind: str) -> list[str]:
        own = self.store.builtin.replies.get(kind) or DeviceReplies()
        texts = own.texts or list(DEVICE_REPLIES[kind])
        return [*texts, *(own.variants if self.store.builtin.creative else [])]

    def builtin_view(self) -> dict[str, object]:
        builtin = self.store.builtin
        areas = [
            {
                "key": a.key,
                "label": a.label,
                "examples": list(a.examples),
                "fixed": a.fixed,
                "on": a.fixed or a.key not in builtin.off,
            }
            for a in AREAS
        ]
        replies = [
            {
                "kind": kind,
                "label": DEVICE_LABELS[kind],
                "texts": (own.texts if own else []) or list(DEVICE_REPLIES[kind]),
                "changed": bool(own and own.texts),
                "variants": own.variants if own else [],
            }
            for kind in DEVICE_REPLIES
            for own in [builtin.replies.get(kind)]
        ]
        return {"areas": areas, "creative": builtin.creative, "replies": replies}

    async def save_builtin(
        self, off: list[str], creative: bool, texts: dict[str, list[str]]
    ) -> None:
        """`texts`: eigene Antworten je Befehl, leer = Vorgabe."""
        if unknown := set(off) - _OPTIONAL:
            raise SkillError(f"Den Bereich {sorted(unknown)[0]} kann man nicht abschalten.")
        replies = dict(self.store.builtin.replies)
        for kind, rows in texts.items():
            if kind not in DEVICE_REPLIES:
                raise SkillError(f"Den Befehl {kind} gibt es nicht.")
            allowed = {"geraet", *(["wert"] if kind in ("prozent", "grad") else [])}
            for row in rows:
                if set(re.findall(r"\{([^{}]*)\}", row)) - allowed:
                    names = " und ".join(f"{{{a}}}" for a in sorted(allowed))
                    raise SkillError(f"In „{row}“ geht nur {names}.")
            old = replies.get(kind) or DeviceReplies()
            rows = [] if rows == list(DEVICE_REPLIES[kind]) else rows
            # Andere Vorlagen: Die dazugeschriebenen Formulierungen passen vielleicht nicht mehr.
            keep = rows == old.texts
            replies[kind] = DeviceReplies(
                texts=rows, variants=old.variants if keep else [], banned=old.banned
            )
        self.store.builtin = Builtin(off=sorted(set(off)), creative=creative, replies=replies)
        self.store.save()
        await self._audit.record("quick_builtin", {"off": off}, "gespeichert", source="ui")

    def drop_variant(self, where: str, text: str) -> bool:
        """Eine dazugeschriebene Formulierung löschen. `where`: Befehl oder id eines Eintrags."""
        target = self.store.get(where) or self.store.builtin.replies.get(where)
        if target is None or text not in target.variants:
            return False
        target.variants.remove(text)
        target.banned = [*target.banned, text][-100:]
        self.store.save()
        return True

    def jobs(self) -> list[Job]:
        """Wofür das Modell im Leerlauf neue Formulierungen schreiben soll."""
        if not self.enabled:
            return []
        out = [
            Job(f"Der Nutzer sagt „{example(compile_pattern(e.phrases[0]).nodes)}“.", e.replies, e)
            for e in self.store.all()
            if e.enabled and e.creative and e.replies
        ]
        builtin = self.store.builtin
        if builtin.creative and self.on("geraete"):
            for kind, defaults in DEVICE_REPLIES.items():
                own = builtin.replies.setdefault(kind, DeviceReplies())
                label = DEVICE_LABELS[kind].lower()
                situation = f"Ein Gerät im Haus hat gerade den Befehl „{label}“ bekommen."
                out.append(Job(situation, own.texts or list(defaults), own))
        return out

    # --- Verwalten --------------------------------------------------------------------------------

    def compile(
        self,
        draft: Draft,
        previous: Entry | None = None,
        scripts: ScriptLibrary | None = None,
        leaving: Collection[str] = (),
    ) -> Draft:
        """Prüft einen Entwurf. Wirft SkillError mit einer verständlichen Meldung. `leaving`: ids
        von Einträgen, die gleichzeitig gelöscht werden und keinen Satz mehr belegen."""
        ready = compile_draft(draft, self._devices, scripts or self.scripts)
        for phrase in ready.phrases:
            key = phrase_key(phrase)
            for entry in self.store.all():
                if (previous is not None and entry.id == previous.id) or entry.id in leaving:
                    continue
                if key in {phrase_key(p) for p in entry.phrases}:
                    raise SkillError(f"„{phrase}“ steht schon bei „{entry.name}“.")
            active = [s for s in self._skills.store.all() if s.status == "active"]
            if skill := match_start(phrase, active):
                raise SkillError(f"„{phrase}“ startet schon den Skill „{skill[0].name}“.")
        return ready

    def phrase_taken(self, phrase: str) -> str | None:
        """Für neue Skills: Ist der Startsatz schon vergeben?"""
        if not self.enabled or "{" in phrase:
            return None
        found = self.find(phrase)
        return f"„{phrase}“ ist schon die Quick-Response „{found[0].name}“." if found else None

    async def save(
        self, draft: Draft, previous: Entry | None = None, origin: str = "user"
    ) -> Entry:
        if previous is None and len(self.store.all()) >= MAX_ENTRIES:
            raise SkillError(f"Mehr als {MAX_ENTRIES} Einträge gehen nicht.")
        ready = self.compile(draft, previous)
        entry = Entry(
            **ready.model_dump(by_alias=True), origin="claude" if origin == "claude" else "user"
        )
        if previous is not None:
            same = previous.replies == entry.replies
            entry = entry.model_copy(
                update={
                    "id": previous.id,
                    "enabled": previous.enabled,
                    "origin": previous.origin,
                    "created": previous.created,
                    "uses": previous.uses,
                    "last_used": previous.last_used,
                    "variants": previous.variants if same else [],
                    "banned": previous.banned,
                }
            )
        self.store.put(entry)
        await self._audit.record(
            "quick_save",
            {"id": entry.id, "name": entry.name},
            "; ".join(entry.phrases),
            source="ui",
        )
        return entry

    async def delete(self, entry: Entry) -> None:
        self.store.delete(entry.id)
        await self._audit.record("quick_delete", {"name": entry.name}, "gelöscht", source="ui")

    async def try_out(self, draft: Draft, scripts: ScriptLibrary | None = None) -> list[str]:
        """Probelauf ohne Wirkung mit Beispielwerten: was der Eintrag sagen würde."""
        ready = compile_draft(draft, self._devices, scripts or self.scripts)
        values = {"zahl": "10", "text": "Beispiel", "geraet": "Beispielgerät", "raum": "Küche"}
        used = {s for p in read_phrases(ready.phrases) for s in p.slots}
        sample = {s: values[s.rstrip("0123456789")] for s in used}
        steps: list[Step] = list(ready.steps)
        if ready.replies:
            steps.append(SayStep(do="say", text=ready.replies[0]))
        runner = self._skills.runner
        if scripts is not None:
            runner = replace(runner, scripts=scripts)
        return await dry_run(runner, steps, sample)

    def describe(self, steps: list[Step], scripts: ScriptLibrary | None = None) -> list[str]:
        describer = Describer(self._devices, scripts or self.scripts)
        return [describer.step(s) for s in steps]

    # --- Skripte ----------------------------------------------------------------------------------

    def users_of(self, script: Script) -> list[str]:
        """Namen der Quick-Responses und Skills, die ein Skript verwenden."""
        rows: list[Entry | Skill] = [*self.store.all(), *self._skills.store.all()]
        return [
            row.name
            for row in rows
            if any(isinstance(s, ScriptStep) and s.script == script.id for s, _ in walk(row.steps))
        ]

    def broken_by(self, script: Script) -> list[str]:
        """Wer das Skript mit Werten aufruft, die es nach einer Änderung nicht mehr versteht."""
        params = {p.name: p for p in script.params}
        rows: list[Entry | Skill] = [*self.store.all(), *self._skills.store.all()]
        out = []
        for row in rows:
            for step, _ in walk(row.steps):
                if not isinstance(step, ScriptStep) or step.script != script.id:
                    continue
                missing = any(p.required and not step.args.get(n) for n, p in params.items())
                if missing or (params and set(step.args) - set(params)):
                    out.append(row.name)
        return list(dict.fromkeys(out))


def phrase_key(phrase: str) -> str:
    return " ".join(fold(phrase).split()).strip(" .!?")
