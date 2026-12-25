"""Gerätedienst: Allowlist, Zustände, Steuerung mit Modus, Risikostufen und Bestätigung."""

import asyncio
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import NamedTuple, Protocol

from rapidfuzz import fuzz

from cat.audit import AuditLog
from cat.devices.allowlist import Allowlist
from cat.devices.commands import (
    DeviceError,
    UnknownDevice,
    describe_command,
    is_controllable,
    normalize_command,
)
from cat.devices.confirm import ConfirmManager
from cat.devices.discovery import DiscoverConfig, GroupTerm
from cat.devices.models import Control, DeviceInfo, DeviceSpec
from cat.devices.overrides import DeviceOverride, DeviceOverrides
from cat.devices.scenes import Scene, SceneBook
from cat.intents.lexicon import Lexicon
from cat.intents.text import fold, tokenize
from cat.ws.protocol import DeviceList, DeviceStateEvent, ServerEvent

log = logging.getLogger("cat.devices")

SETTLE_DELAY_S = 0.4


HISTORY = 40  # so viele Schaltungen für "rückgängig" und "was hast du gemacht?"
MOVING_S = 75.0  # so lange kann ein Rollladen noch unterwegs sein


class Recent(NamedTuple):
    """Eine ausgeführte Schaltung im Kurzzeitgedächtnis."""

    device: str
    command: str
    at: float  # time.monotonic()
    before: str | None  # Zustand davor
    turn: int = 0  # Runde des Gesprächs: was der Nutzer mit einem Satz geschaltet hat


@dataclass(frozen=True)
class CommandResult:
    spec: DeviceSpec
    command: str  # kanonischer Befehl
    text: str  # Ergebnistext für das Modell
    info: DeviceInfo


@dataclass(frozen=True)
class RawState:
    state: str | None
    unit: str | None = None


@dataclass(frozen=True)
class Suggestion:
    """Cat hat einen unbekannten Namen mit nahen Geräten beantwortet und wartet auf "ja"."""

    term: str
    names: list[str]
    command: str | None  # der ursprüngliche Befehl ("off"), None bei einer Frage
    at: float


class DeviceBackend(Protocol):
    """Von openHAB- und Home-Assistant-Plugin implementiert."""

    async def read(self, spec: DeviceSpec) -> RawState: ...

    async def send(self, spec: DeviceSpec, command: str) -> None:
        """Sendet den kanonischen Befehl. Wirft DeviceError bei Ablehnung durch das Backend."""
        ...


class DeviceService:
    def __init__(
        self,
        allowlist: Allowlist,
        control: Control,
        emit: Callable[[ServerEvent], Awaitable[None]],
        audit: AuditLog,
        confirm: ConfirmManager,
        overrides: DeviceOverrides | None = None,
    ) -> None:
        self._allowlist = allowlist
        # Anpassungen aus der Verwaltung (Name, Raum, Sperre), siehe devices/overrides.py
        self.overrides = overrides or DeviceOverrides()
        self._base: dict[str, DeviceSpec] = {}  # ohne Anpassungen
        self._control: Control = control
        self._emit = emit
        self._audit = audit
        self._confirm = confirm
        self._backends: dict[str, DeviceBackend] = {}
        self._states: dict[str, RawState] = {}
        self._offline: set[str] = set()
        self.settle_delay = SETTLE_DELAY_S
        self._settling: set[asyncio.Task[None]] = set()
        self._discovered: list[DeviceSpec] = []
        self._all: list[DeviceSpec] = []
        self._by_item: dict[tuple[str, str], list[DeviceSpec]] = {}
        self._stems: set[str] = set()
        self._groups: list[GroupTerm] = []
        # Szenarien (devices/scenes.py) und der Weg, sie zu starten (vom openHAB-Plugin gesetzt).
        # Letzter Vorschlag nach einem unbekannten Namen ("Mit X meine ich A und B"): Antwortet der
        # Nutzer gleich mit "ja, das meine ich", lernt Cat den Begriff (intents/teach.py).
        self.suggestion: Suggestion | None = None
        self.scenes = SceneBook()
        self.trigger_scene: Callable[[Scene], Awaitable[None]] | None = None
        self.lexicon: Lexicon | None = None  # vom Nutzer erklärte Begriffe (intents/lexicon.py)
        # Meldungen des Backends mitlesen (Gerät, Zustand davor, Zustand danach): skills/service.py
        self.state_listeners: list[Callable[[DeviceSpec, RawState | None, RawState], None]] = []
        self.recent: list[Recent] = []  # verfällt nach `context_ttl_s`
        # Verfällt nicht nach Zeit: Älteres nimmt Cat nur nach einer Rückfrage zurück.
        self.history: deque[Recent] = deque(maxlen=HISTORY)
        self.turn = 0  # zählt dialog.py mit jeder Nutzernachricht hoch
        # Kurzzeit-Gedächtnis des Gesprächs: Folgeanfragen ("mach sie wieder auf", "Ost auch")
        # beziehen sich auf die letzte Schaltung. Es verfällt nach `context_ttl_s` Sekunden.
        self.context_ttl_s = 600.0
        self._last_device: str | None = None  # zuletzt bedientes oder abgefragtes Gerät (id)
        self._last_device_at = 0.0
        # Vom openHAB-Plugin gesetzt: liest alle Items neu (siehe refresh_catalog).
        self.rediscover: Callable[[], Awaitable[int]] | None = None
        self._last_catalog_refresh = -1e9
        self._rebuild()

    def _rebuild(self) -> None:
        """Von Hand eingetragene Geräte gelten vor erkannten (gleiches Item oder gleiche id)."""
        explicit = list(self._allowlist.specs)
        items = {(s.backend, s.item) for s in explicit}
        ids = {s.id for s in explicit}
        merged = list(explicit)
        for spec in self._discovered:
            if (spec.backend, spec.item) in items or spec.id in ids:
                continue
            merged.append(spec)
            ids.add(spec.id)
        self._base = {s.id: s for s in merged}
        merged = [self.overrides.apply(s) for s in merged]
        self._all = merged
        index: dict[tuple[str, str], list[DeviceSpec]] = {}
        for spec in merged:
            index.setdefault((spec.backend, spec.item), []).append(spec)
            for twin in spec.twins:
                index.setdefault((spec.backend, twin), []).append(spec)
        self._by_item = index
        stems: set[str] = set()
        for spec in merged:
            if spec.listed:
                for text in (spec.name, spec.room, *spec.synonyms):
                    stems.update(_stems(text))
        stems.update(TYPE_STEMS)
        self._stems = stems

    # --- Verwaltung ---

    def base(self, device_id: str) -> DeviceSpec | None:
        """Das Gerät ohne Anpassungen (Name und Raum aus openHAB bzw. devices.yaml)."""
        return self._base.get(device_id)

    def room_of(self, base: DeviceSpec) -> str:
        """Der Raum ohne eigene Anpassung des Geräts, aber mit umbenannten Räumen."""
        return self.overrides.room_name(base.room)

    def is_explicit(self, device_id: str) -> bool:
        return self._allowlist.by_id(device_id) is not None

    async def set_override(self, device_id: str, override: DeviceOverride) -> None:
        self.overrides.set_device(device_id, override)
        self._rebuild()
        await self._emit(self.list_event())

    async def rename_room(self, old: str, new: str) -> None:
        self.overrides.rename_room(old, new, {s.room for s in self._base.values()})
        self._rebuild()
        await self._emit(self.list_event())

    async def set_control(self, control: Control) -> None:
        self._control = control
        await self._emit(self.list_event())

    def is_offline(self, device_id: str) -> bool:
        return device_id in self._offline

    @property
    def backends(self) -> list[str]:
        return sorted(self._backends)

    @property
    def errors(self) -> list[str]:
        return [e for e in (self._allowlist.error, self.overrides.error) if e]

    def set_discovered(self, specs: list[DeviceSpec]) -> None:
        """Vom Backend erkannte Geräte (docs/devices.md). Ersetzt die vorige Erkennung."""
        self._discovered = list(specs)
        self._rebuild()
        known = {s.id for s in self._all}
        for stale in set(self._states) - known:
            self._states.pop(stale, None)
            self._offline.discard(stale)

    def seed_states(self, backend: str, states: dict[str, RawState]) -> None:
        """Zustände aus einer Sammelabfrage übernehmen (Item -> Zustand), ohne Einzelabfragen."""
        for spec in self._all:
            if spec.backend != backend or spec.item not in states:
                continue
            raw = states[spec.item]
            if raw.state is None:  # Zwilling mit Wert nehmen
                raw = next(
                    (states[t] for t in spec.twins if t in states and states[t].state is not None),
                    raw,
                )
            self._states[spec.id] = raw
            self._offline.discard(spec.id)

    def discover_config(self, backend: str) -> DiscoverConfig | None:
        """Einstellungen der automatischen Erkennung, falls eingeschaltet."""
        cfg = self._allowlist.discover.get(backend)
        return cfg if cfg is not None and cfg.enabled else None

    def explicit_items(self, backend: str) -> set[str]:
        """Items, die von Hand in devices.yaml stehen (die Erkennung lässt sie in Ruhe)."""
        return {s.item for s in self._allowlist.specs if s.backend == backend}

    def mentions_device(self, text: str) -> bool:
        """Kommt ein Wort aus Gerätenamen, Räumen oder Synonymen im Text vor (auf den ersten
        Buchstaben genau)? Dann geht es vermutlich um Geräte: Das Modell muss dafür ein Werkzeug
        benutzen, statt aus dem Kopf zu antworten. Die Wörter stammen aus dem Haus, nicht aus
        einer festen Liste."""
        if self.lexicon is not None and self.lexicon.mentions(text):
            return True
        return not self._stems.isdisjoint(_stems(text))

    def topic_words(self, text: str) -> str | None:
        """Das Gerätewort der Anfrage ("Markisen", "Roman") für Füllsätze wie "Ich schaue kurz
        bei Markisen nach". Allgemeine Wörter wie "Zimmer" zählen nicht."""
        for match in re.finditer(r"[A-Za-zÄÖÜäöüß]{4,}", text):
            word = match.group(0)
            if not word[0].isupper() or not match.start():
                continue  # "ein weiches Ei" ist keine Weiche, "Rolle" am Satzanfang kein Rollo
            stem = fold(word)[:5]
            if stem in self._stems and stem not in _GENERIC_STEMS:
                return word[0].upper() + word[1:]
        return None

    def resolve_many(self, ref: str, control: bool = False) -> list[DeviceSpec]:
        """Ein Gerät oder mehrere: ein vom Nutzer erklärter Begriff ("Dachrollos") oder ein
        Sammelwort für Rollläden im selben Raum ("die Markisen").

        Mit `control=True` (Befehle) zählen **steuerbare Geräte zuerst**: Heißt ein Sensor
        ("Markise Nord Position Manuell") fast wie der Rollladen, bekommt trotzdem der Rollladen
        den Befehl. Gibt es nichts Steuerbares, kommt wie bisher die Antwort zum Sensor."""
        term = self.lexicon.lookup(ref) if self.lexicon is not None else None
        if term is not None:
            known = {s.id: s for s in self._all}
            specs = [known[i] for i in term.ids if i in known]
            if specs:
                return specs
        if control:
            group = self.shutter_group(ref)
            if group:
                return group
            try:
                return [self.resolve(ref, only_controllable=True)]
            except UnknownDevice:
                pass  # vielleicht nur ein Sensor oder eine Gruppe: unten weiter
            if group := self.group_for(ref):
                return group  # "Weihnachtsbeleuchtung außen": die Items der openHAB-Gruppe
        return [self.resolve(ref)]

    def named_group(self, ref: str) -> list[DeviceSpec]:
        """Mehrere Geräte unter einem Namen (zum Lesen und Schalten): ein erklärter Begriff, ein
        Sammelwort für Rollläden oder eine openHAB-Gruppe. Leer, wenn der Name keine Gruppe ist."""
        term = self.lexicon.lookup(ref) if self.lexicon is not None else None
        if term is not None:
            known = {s.id: s for s in self._all}
            specs = [known[i] for i in term.ids if i in known]
            if len(specs) > 1:
                return specs
        if group := self.shutter_group(ref):
            return group
        try:
            self.resolve(ref)
        except UnknownDevice:
            return self.group_for(ref)  # nur wenn kein einzelnes Gerät so heißt
        except DeviceError:
            return []
        return []

    def shutter_group(self, ref: str) -> list[DeviceSpec]:
        """ "Markisen", "Terrassenmarkisen", "Alle Rollos": alle steuerbaren Rollläden, die so
        heißen, wenn es mehrere sind und sie im selben Raum stehen oder der Nutzer "alle" sagt.
        Über mehrere Räume ohne "alle" ("Rollos") wird nicht geraten (das bleibt eine Rückfrage)."""
        # Kurze Wörter zählen mit ("Markise Ost" ist EINE Markise, nicht "die Markisen"), außer
        # Artikeln und Füllwörtern.
        words = [
            t
            for t in tokenize(ref)
            if len(t) >= 3
            and t not in _GROUP_FILLER
            and t not in _ALL_WORDS
            and t not in _SHORT_FILLER
        ]
        # Auch Zusammensetzungen ("Terrassenmarkisen"): das Stammwort darf irgendwo vorkommen.
        if not words or not all(any(s in t for s in SHUTTER_STEMS) for t in words):
            return []
        awning = any("marki" in t for t in words)
        hidden = {t for s in self._all for t in s.twins}  # Technik-Zwilling: der schöne Name gilt
        found = [
            s
            for s in self._all
            if s.type == "shutter"
            and s.item not in hidden
            and s.listed
            and ("marki" in fold(f"{s.name} {s.room}")) == awning
        ]
        if len(found) < 2:
            return []
        # "Alle Rollos" meint alle, auch über mehrere Räume. Ohne "alle" bleibt es bei einem Raum.
        everywhere = any(t in _ALL_WORDS for t in tokenize(ref))
        if everywhere or len({s.room for s in found}) == 1:
            return found
        return []

    def set_groups(self, groups: list[GroupTerm]) -> None:
        """Gruppen aus openHAB ("Weihnachtsbeleuchtung"): Namen, die kein einzelnes Gerät sind."""
        self._groups = list(groups)

    def group_for(self, ref: str) -> list[DeviceSpec]:
        """Die steuerbaren Geräte einer openHAB-Gruppe, wenn der Name nur zu ihr passt
        ("Weihnachtsbeleuchtung außen"). Nur als Ausweg, wenn kein Gerät so heißt."""
        words = [
            fold(t)[:5]
            for t in tokenize(ref)
            if len(t) >= 4 and fold(t) not in _GROUP_FILLER and fold(t) not in _AREA_WORDS
        ]
        if not words:
            return []
        best: tuple[int, GroupTerm] | None = None
        for group in self._groups:
            have = {fold(t)[:5] for t in tokenize(group.label) if len(t) >= 4}
            if have and all(w in have for w in words):
                extra = len(have) - len(words)
                if best is None or extra < best[0]:
                    best = (extra, group)
        if best is None:
            return []
        out: list[DeviceSpec] = []
        for item in best[1].items:
            for spec in self._by_item.get(("openhab", item), []):
                if spec not in out and is_controllable(spec.type):
                    out.append(spec)
        return out

    @property
    def last_device(self) -> str | None:
        """Das zuletzt bediente oder abgefragte Gerät; nach `context_ttl_s` vergessen."""
        if self._last_device and time.monotonic() - self._last_device_at > self.context_ttl_s:
            self._last_device = None
        return self._last_device

    @last_device.setter
    def last_device(self, device_id: str | None) -> None:
        self._last_device = device_id
        self._last_device_at = time.monotonic()

    def forget_context(self) -> None:
        """Vergisst das Kurzzeit-Gedächtnis (letzte Schaltungen und letztes Gerät)."""
        self.recent = []
        self.history.clear()
        self._last_device = None

    def _prune_context(self) -> None:
        """Wirft Schaltungen weg, die länger als `context_ttl_s` her sind."""
        now = time.monotonic()
        self.recent = [r for r in self.recent if now - r.at <= self.context_ttl_s]

    def context_family(self, group: list[tuple[DeviceSpec, str]]) -> list[DeviceSpec]:
        """Geräte "derselben Sorte" wie die der letzten Schaltung: gleicher Typ und Raum
        ("die anderen Markisen"). Technik-Zwillinge und unlistete Geräte zählen nicht."""
        hidden = {t for s in self._all for t in s.twins}
        kinds = {(s.type, s.room) for s, _ in group}
        return [
            s for s in self._all if (s.type, s.room) in kinds and s.listed and s.item not in hidden
        ]

    def last_group(self, max_age_s: float | None = None) -> list[tuple[DeviceSpec, str]]:
        """Die Geräte der letzten Schaltung (alle, die kurz hintereinander kamen) mit Befehl."""
        self._prune_context()
        now = time.monotonic()
        limit = self.context_ttl_s if max_age_s is None else max_age_s
        if not self.recent or now - self.recent[-1].at > limit:
            return []
        known = {s.id: s for s in self._all}
        return [(known[r.device], r.command) for r in _batch(self.recent) if r.device in known]

    def spec(self, device_id: str) -> DeviceSpec | None:
        return next((s for s in self._all if s.id == device_id), None)

    def is_name(self, text: str) -> bool:
        """Heißt ein Gerät genau so ("Terrassenlicht" oder "Terrassen Licht")?"""
        key = "".join(tokenize(text))
        return any(key == "".join(tokenize(n)) for s in self._all for n in (s.name, *s.synonyms))

    def last_batch(self, max_age_s: float) -> list[Recent]:
        """Die letzte Schaltung zum Zurücknehmen (alle Geräte eines Satzes). Ein Anhalten zählt
        nicht: Nach "Stopp" meint "rückgängig" die Fahrt davor."""
        rows = [r for r in self.history if r.command != "stop"]
        if not rows or time.monotonic() - rows[-1].at > max_age_s:
            return []
        return _batch(rows)

    def has_item(self, backend: str, item: str) -> bool:
        return (backend, item) in self._by_item

    # --- Registrierung und Sicht ---

    def register_backend(self, name: str, backend: DeviceBackend) -> None:
        self._backends[name] = backend

    async def refresh_catalog(self, min_gap_s: float = 15.0) -> bool:
        """Liest die Geräteliste des Backends (openHAB) sofort neu, wenn ein Name nicht passt:
        Ein neu angelegtes Item steht dann gleich zur Verfügung, ohne auf die regelmäßige
        Erkennung (alle 10 Minuten) zu warten. Höchstens alle `min_gap_s` Sekunden.
        Gibt zurück, ob neu gelesen wurde."""
        hook = self.rediscover
        now = time.monotonic()
        if hook is None or now - self._last_catalog_refresh < min_gap_s:
            return False
        self._last_catalog_refresh = now
        try:
            await hook()
        except DeviceError as exc:
            log.warning("Geräteliste neu lesen fehlgeschlagen: %s", exc)
            return False
        return True

    @property
    def control(self) -> Control:
        return self._control

    @property
    def specs(self) -> list[DeviceSpec]:
        """Alle Geräte (von Hand eingetragene und erkannte)."""
        return self._all

    @property
    def listed_specs(self) -> list[DeviceSpec]:
        """Die Geräte, die in Listen, Dashboard und Sprachhinweisen erscheinen."""
        return [s for s in self._all if s.listed]

    def specs_for(self, backend: str) -> list[DeviceSpec]:
        return [s for s in self._all if s.backend == backend]

    def _controllable(self, spec: DeviceSpec) -> bool:
        if spec.locked or not is_controllable(spec.type) or spec.backend not in self._backends:
            return False
        if self._control == "full":
            return True
        return self._control == "test" and spec.test

    def info(self, spec: DeviceSpec) -> DeviceInfo:
        raw = self._states.get(spec.id)
        return DeviceInfo(
            id=spec.id,
            name=spec.name,
            room=spec.room,
            type=spec.type,
            risk=spec.effective_risk,
            state=raw.state if raw else None,
            unit=raw.unit if raw else None,
            online=spec.id not in self._offline,
            controllable=self._controllable(spec),
            test=spec.test,
        )

    def snapshot(self, room: str | None = None, include_unlisted: bool = False) -> list[DeviceInfo]:
        wanted = room.strip().lower() if room else None
        return [
            self.info(s)
            for s in (self._all if include_unlisted else self.listed_specs)
            if wanted is None or s.room.lower() == wanted
        ]

    def search(self, query: str, limit: int = 20) -> list[DeviceInfo]:
        """Unscharfe Suche über Name, Raum und Synonyme aller Geräte (auch technische)."""
        key = fold(query)
        if not key:
            return []
        scored: list[tuple[float, DeviceSpec]] = []
        for spec in self._all:
            texts = [spec.name, spec.room, f"{spec.room} {spec.name}", *spec.synonyms]
            best = max(
                max(fuzz.WRatio(key, fold(t)), fuzz.partial_ratio(key, fold(t)) * 0.95)
                for t in texts
            )
            if best >= 72:
                scored.append((best, spec))
        scored.sort(key=lambda x: (-x[0], not x[1].listed, x[1].name))
        # Zwillings-Items (Technik-Name) nicht zusätzlich zum Gerät mit dem schönen Namen zeigen.
        twins = {t for _, spec in scored for t in spec.twins}
        top = [spec for _, spec in scored if spec.item not in twins]
        return [self.info(spec) for spec in top[:limit]]

    def list_event(self) -> DeviceList:
        return DeviceList(
            control=self._control, error=next(iter(self.errors), None), devices=self.snapshot()
        )

    def resolve(self, ref: str, only_controllable: bool = False) -> DeviceSpec:
        """Findet ein Gerät über id oder Namen. Mehrdeutiges wird nicht geraten.
        `only_controllable`: nur unter Geräten suchen, die Befehle annehmen (keine Sensoren)."""
        key = ref.strip().lower()
        specs = (
            [s for s in self._all if is_controllable(s.type)] if only_controllable else self._all
        )
        exact = [s for s in specs if s.id == key]
        if not exact:
            exact = [s for s in specs if s.name.lower() == key]
        if not exact:
            exact = [s for s in specs if key in (syn.lower() for syn in s.synonyms)]
        if not exact:
            exact = self._resolve_loose(fold(ref), specs)
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            names = ", ".join(f"{s.name} ({s.room}, id {s.id})" for s in exact[:6])
            raise DeviceError(f"'{ref}' ist mehrdeutig: {names}. Bitte die id angeben.")
        near = self.search(ref, 4)
        hint = (
            " Ähnliche Geräte: " + "; ".join(f"{i.name} ({i.room}, id {i.id})" for i in near) + "."
            if near
            else ""
        )
        raise UnknownDevice(
            f"Das Gerät '{ref}' gibt es nicht (oder es ist nicht freigegeben).{hint} "
            "list_devices mit query sucht in allen Geräten.",
            ref,
            [i.name for i in near if i.controllable and i.type != "sensor"],
        )

    def similar_with_state(self, info: DeviceInfo) -> list[DeviceInfo]:
        """Ähnlich benannte Geräte gleichen Typs im selben Raum, die einen Zustand melden.

        In openHAB gibt es oft zwei Items für dasselbe Gerät (eines ohne Wert, eines mit). Ist der
        Zustand unbekannt, zeigt das den Fund, ohne zu raten, welches das "richtige" ist."""
        if info.state is not None:
            return []
        mine = fold(info.name)
        found: list[tuple[float, DeviceInfo]] = []
        for other in self.snapshot(info.room, include_unlisted=True):
            if other.id == info.id or other.type != info.type or other.state is None:
                continue
            score = fuzz.partial_token_sort_ratio(mine, fold(other.name))
            if score >= 90:
                found.append((score, other))
        found.sort(key=lambda x: -x[0])
        return [i for _, i in found[:3]]

    def resolve_exact(self, ref: str) -> DeviceSpec | None:
        """Nur bei genau gleicher Bezeichnung (id, Name oder Synonym, ohne Groß-/Kleinschreibung,
        Umlaute und Satzzeichen), nie unscharf. Für Gelerntes: lieber nichts als das falsche."""
        if not ref:
            return None
        direct = [s for s in self._all if s.id == ref]
        if len(direct) == 1:
            return direct[0]
        key = " ".join(tokenize(ref))
        if not key:
            return None
        found = [
            s
            for s in self._all
            if key in {" ".join(tokenize(n)) for n in (s.name, s.id.replace("_", " "), *s.synonyms)}
        ]
        return found[0] if len(found) == 1 else None

    def last_device_hint(self) -> str:
        """Für den Kontext des Modells: worauf sich "es" oder "das Licht" gerade bezieht."""
        spec = next((s for s in self._all if s.id == self.last_device), None)
        if spec is None:
            return ""
        return f"Zuletzt bedient oder abgefragt: {spec.name} ({spec.room}, id {spec.id})."

    def _resolve_loose(
        self, key: str, candidates: list[DeviceSpec] | None = None
    ) -> list[DeviceSpec]:
        """Gleiche Schreibweise ohne Umlaute, Groß-/Kleinschreibung und Unterstriche, sonst das
        eindeutig beste unscharfe Ergebnis (nie raten, wenn zwei fast gleich gut sind)."""
        if not key:
            return []
        folded = [
            (spec, [fold(spec.name), *(fold(syn) for syn in spec.synonyms), fold(spec.id)])
            for spec in (self._all if candidates is None else candidates)
        ]
        same = [spec for spec, names in folded if key in names]
        if same:
            return same
        # Gleiche Wortanfänge in anderer Reihenfolge ("Rollos Roman" = "Romans Rollo").
        wanted = _stems(key)
        if len(wanted) >= 2:
            ordered = [spec for spec, names in folded if any(_stems(n) == wanted for n in names)]
            if ordered:
                return ordered
            # Alle Wörter kommen in genau einem Gerät vor ("Rollo Treppenhaus" in "Rollo
            # Treppenhaus Treppenhaus Control", dem Namen des Items): das ist es. Der
            # Technik-Zwilling zählt nicht mit (der schöne Name gilt).
            contained = [spec for spec, names in folded if any(wanted <= _stems(n) for n in names)]
            hidden = {t for s in self._all for t in s.twins}
            primary = [s for s in contained if s.item not in hidden] or contained
            if len(primary) == 1:
                return primary
            pool = self._all if candidates is None else candidates
            by_kind = [s for s in pool if s.item not in hidden and _kind_and_place(s, key)]
            if len(by_kind) == 1:
                return by_kind
        scored = sorted(
            ((max(fuzz.WRatio(key, n) for n in names), spec) for spec, names in folded),
            key=lambda x: -x[0],
        )
        if scored and scored[0][0] >= 90 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 6):
            return [scored[0][1]]
        return []

    # --- Lesen ---

    async def refresh_one(self, spec: DeviceSpec, notify: bool = True) -> DeviceInfo:
        backend = self._backends.get(spec.backend)
        if backend is None:
            self._offline.add(spec.id)
        else:
            try:
                self._states[spec.id] = await backend.read(spec)
                self._offline.discard(spec.id)
            except DeviceError as exc:
                log.warning("Lesen von %s fehlgeschlagen: %s", spec.id, exc)
                self._offline.add(spec.id)
        info = self.info(spec)
        if notify and spec.listed:
            await self._emit(
                DeviceStateEvent(id=info.id, state=info.state, unit=info.unit, online=info.online)
            )
        return info

    async def refresh_all(self, backend: str | None = None, skip_known: bool = False) -> None:
        """Alle Zustände neu lesen. `skip_known`: nur Geräte ohne bekannten Zustand (nach einer
        Sammelabfrage sind die erkannten Geräte schon aktuell)."""
        for spec in self._all:
            if backend is not None and spec.backend != backend:
                continue
            if skip_known and spec.id in self._states and spec.id not in self._offline:
                continue
            await self.refresh_one(spec, notify=False)
        await self._emit(self.list_event())

    async def get_state(self, ref: str) -> DeviceInfo:
        spec = self.resolve(ref)
        self.last_device = spec.id
        return await self.refresh_one(spec)

    async def on_state_change(self, backend: str, item: str, raw: RawState) -> None:
        """Vom Backend bei Änderungen aufgerufen (SSE bzw. WebSocket)."""
        for spec in self._by_item.get((backend, item), []):
            before = self._states.get(spec.id)
            self._states[spec.id] = raw
            self._offline.discard(spec.id)
            for listener in self.state_listeners:
                listener(spec, before, raw)
            if spec.listed:  # technische Geräte melden sich nicht ständig beim Browser
                await self._emit(
                    DeviceStateEvent(id=spec.id, state=raw.state, unit=raw.unit, online=True)
                )

    async def set_offline(self, backend: str) -> None:
        """Backend nicht erreichbar: alle seine Geräte als offline markieren."""
        changed = False
        for spec in self.specs_for(backend):
            if spec.id not in self._offline:
                self._offline.add(spec.id)
                changed = True
        if changed:
            await self._emit(self.list_event())

    # --- Steuern ---

    async def _settle(self, spec: DeviceSpec) -> None:
        await asyncio.sleep(self.settle_delay)
        await self.refresh_one(spec)

    async def command(self, ref: str, raw_command: str, source: str = "agent") -> str:
        """Wie `command_detailed`, gibt nur den Ergebnistext zurück."""
        return (await self.command_detailed(ref, raw_command, source)).text

    def _before(self, spec: DeviceSpec) -> str | None:
        """Der Zustand vor einem Befehl. Fährt ein Rollladen noch, zählt sein Ziel und nicht die
        Stelle, an der er gerade zufällig ist."""
        if spec.type == "shutter":
            last = next((r for r in reversed(self.history) if r.device == spec.id), None)
            if last and last.command != "stop" and time.monotonic() - last.at <= MOVING_S:
                return {"up": "0", "down": "100"}.get(last.command, last.command)
        raw = self._states.get(spec.id)
        return raw.state if raw else None

    async def command_detailed(
        self, ref: str, raw_command: str, source: str = "agent", settle: bool = True
    ) -> CommandResult:
        """Führt einen Befehl aus. Wirft DeviceError, wenn er nicht ausgeführt wurde.
        `settle=False`: nicht auf den neuen Zustand warten, er wird danach im Hintergrund gelesen
        (Stufe 1 antwortet so sofort; ob der Befehl ankam, steht vorher schon fest).

        Die Prüfreihenfolge ist fest und gilt für Chat, Sprache und Oberfläche gleichermaßen:
        Allowlist, Modus, Befehl, Bestätigung (nur bei "high"), erst dann das Backend.
        """
        spec = self.resolve(ref)
        command = normalize_command(spec, raw_command)
        self.last_device = spec.id
        what = describe_command(spec, command)

        if self._control == "readonly":
            raise DeviceError(
                "Steuern ist ausgeschaltet (CAT_DEVICE_CONTROL=readonly). Ich kann nur lesen."
            )
        if self._control == "test" and not spec.test:
            raise DeviceError(
                f"'{spec.name}' ist kein Testgerät. Echte Geräte sind noch nicht freigegeben."
            )
        if spec.locked:
            raise DeviceError(
                f"'{spec.name}' ist in der Verwaltung gesperrt. Ich kann es nur lesen."
            )
        backend = self._backends.get(spec.backend)
        if backend is None:
            raise DeviceError(f"Das Backend '{spec.backend}' ist nicht aktiv.")

        if spec.effective_risk == "high":
            approved = await self._confirm.request(
                device=spec.id,
                command=command,
                summary=f"Soll ich {what}?",
            )
            await self._audit.record(
                "confirm",
                {"device": spec.id, "command": command, "risk": "high"},
                "bestätigt" if approved else "abgelehnt oder nicht beantwortet",
                ok=approved,
                source=source,
            )
            if not approved:
                raise DeviceError(
                    f"Nicht ausgeführt: Bestätigung für '{spec.name}' fehlt oder wurde abgelehnt."
                )

        before = self._before(spec)
        await backend.send(spec, command)
        entry = Recent(spec.id, command, time.monotonic(), before, self.turn)
        self.recent = [*self.recent[-15:], entry]
        self.history.append(entry)
        if not settle:
            task = asyncio.create_task(self._settle(spec))
            self._settling.add(task)
            task.add_done_callback(self._settling.discard)
            return CommandResult(spec, command, f"Befehl gesendet: {what}.", self.info(spec))
        await asyncio.sleep(self.settle_delay)
        info = await self.refresh_one(spec)
        shown = f"{info.state} {info.unit or ''}".strip() if info.state is not None else "unbekannt"
        text = f"Befehl gesendet: {what}. Zustand jetzt: {shown}."
        return CommandResult(spec, command, text, info)


# Allgemeine Gerätewörter (Wortanfänge), auch wenn sie in keinem Gerätenamen vorkommen.
TYPE_STEMS = frozenset(
    "licht lampe leuch rolla rollo jalou schal dimme heizu therm tuer tuere schlo garag steck "
    "fenst gerae".split()
)


_GENERIC_STEMS = frozenset({"zimme", "haus", "gerae", "licht", "schal"})
# Wortanfänge für Rollläden, Rollos, Jalousien und Markisen (Markisen heißen nicht "Rollo").
SHUTTER_STEMS = frozenset({"rollo", "rolla", "rolll", "jalou", "marki"})
_GROUP_FILLER = frozenset("oder sowie auch alle alles ganzen ganze samt".split())
_SHORT_FILLER = frozenset("die der das den dem des und ein bei auf mal mir uns".split())
_ALL_WORDS = frozenset("alle alles saemtliche samtliche sämtliche jede jeden".split())
# Ortsangaben, die einen Gruppennamen nicht ändern ("Weihnachtsbeleuchtung außen").
_AREA_WORDS = frozenset(
    "aussen außen draussen draußen aussenbereich außenbereich drinnen innen haus im der die das "
    "den bei auf in am".split()
)


def _kind_and_place(spec: DeviceSpec, key: str) -> bool:
    """ "Rollladen Treppenhaus" ist das "Treppenrollo": Die Art stimmt (jedes Wort für Rollladen
    ist gleich gut), und der Rest des Namens nennt seinen Ort."""
    words = [t for t in tokenize(key) if len(t) >= 4]
    kinds = [w for w in words if w[:5] in SHUTTER_STEMS and not w.startswith("marki")]
    places = {w[:5] for w in words if w not in kinds}
    if spec.type != "shutter" or not kinds or not places or "marki" in fold(spec.name):
        return False
    have = _stems(f"{spec.name} {spec.room}")
    return places <= have


def _batch(rows: list[Recent]) -> list[Recent]:
    """Was zusammen mit der letzten Schaltung kam: dieselbe Runde, kurz hintereinander."""
    last = rows[-1]
    span = 15.0 if last.turn else 8.0  # das Modell braucht zwischen zwei Geräten manchmal Zeit
    return [r for r in rows if r.turn == last.turn and last.at - r.at < span]


def _stems(text: str) -> set[str]:
    """Wortanfänge (5 Zeichen) der Wörter ab 4 Buchstaben ("Rollos" und "Rollo" gleich)."""
    return {t[:5] for t in tokenize(text) if len(t) >= 4 and not t.isdigit()}
