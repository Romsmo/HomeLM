"""Beibringen und Klarstellen, ohne Sprachmodell: Der Nutzer erklärt Cat etwas.

Das lokale Modell hält "Mit Dach-Rollo meine ich Rollo Roman und Rollo Marius" für einen Befehl und
fährt die Rollläden hoch. Erklärungen, Korrekturen und "merk dir" werden deshalb VOR dem Modell
erkannt und fest verarbeitet (schnell, ohne Fehlschaltung):

- **Begriff erklären:** "Mit Dach-Rollo meine ich Rollo Roman und Rollo Marius." Danach gilt "Mach
  die Dachrollos zu" für beide Geräte (`intents/lexicon.py`). Es zählt nur, wenn alle genannten
  Geräte eindeutig gefunden werden und der Begriff selbst kein Gerät ist.
- **Korrigieren:** "Ähm, bitte schließen, meinte ich." wendet das neue Wort auf die Geräte der
  letzten Schaltung an. Nie bei Türen, Schlössern oder Toren (dort immer ein vollständiger Befehl).
- **Folgeanfragen aus dem Kontext:** "Mach sie wieder auf", "Ich meinte: alle", "Ost und Nord
  auch!" beziehen sich auf die letzte Schaltung (Kurzzeit-Gedächtnis, verfällt nach
  `CAT_CONTEXT_TTL_S`, Standard 10 Minuten). Nie bei Türen, Schlössern oder Toren.
- **Merken:** "Merk dir, dass ..." oder "..., merk dir das" legt eine Notiz an.
- **Füllsatz aufnehmen:** "Nimm folgenden Füllsatz auf: ... (bei Schalten)".
- **Nachfragen:** "Was ist ein Dachrollo?", "Welche Begriffe kennst du?"
"""

import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from cat.devices.commands import DeviceError
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService
from cat.intents.fillers import CATEGORIES, FillerBank, user_phrase
from cat.intents.lexicon import Lexicon
from cat.intents.replies import confirm_many, done_line, state_line
from cat.intents.revise import Reviser, carry, opposite
from cat.intents.text import FILLERS, fold, is_question, negated_or_reported, tokenize
from cat.memory.actions import ActionLog
from cat.memory.notes import NoteError
from cat.memory.service import MemoryService
from cat.people.parse import parse_yes_no

log = logging.getLogger("cat.teach")

_SPLIT = re.compile(r"\s*(?:,|;|\bund\b|\bsowie\b|&|\bplus\b)\s*", re.IGNORECASE)
_ARTICLE = re.compile(r"^(?:der|die|das|den|dem|ein|eine|einen|alle|meine|mein)\s+", re.IGNORECASE)

_ALIAS_PATTERNS = (
    re.compile(
        r"^(?:also\s+|nein,?\s+)?(?:mit|unter)\s+(?P<term>.+?)\s+(?:meine|verstehe)\s+ich\s+"
        r"(?:immer\s+|damit\s+)?(?P<tgt>.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^wenn\s+ich\s+(?P<term>.+?)\s+sage,?\s+(?:dann\s+)?meine\s+ich\s+(?P<tgt>.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<term>.+?)\s+(?:ist|sind)\s+(?:die\s+|eine\s+|ein\s+|das\s+)?(?:kurzform|abk(?:ü|ue)rzung|"
        r"synonym|anderer\s+name|anderes\s+wort|andere\s+bezeichnung)\s+(?:f(?:ü|ue)r|von)\s+"
        r"(?P<tgt>.+)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?P<term>.+?)\s+(?:meine\s+ich|ist|sind|bedeutet|bedeuten|heißt|heißen|steht\s+für)\s+"
        r"(?:das\s+gleiche\s+wie\s+|dasselbe\s+wie\s+|gleich\s+)?(?P<tgt>.+)$",
        re.IGNORECASE,
    ),
)
_SYNONYM_PATTERN = 2  # Index von "X ist die Kurzform für Y" in _ALIAS_PATTERNS
_QUOTES = "„“”\"'‚‘’«»` "
_GROUP_LEAD = re.compile(r"^(?:alle|alles|sämtliche|saemtliche)\s+", re.IGNORECASE)
_YES_MEANING = re.compile(
    r"^(?:ja|jap|jo|genau|stimmt|richtig|korrekt|jawohl|ok|okay)?[\s,.!]*"
    r"(?:(?:das|so|die|diese|beide)\s+(?:meine|meinte)\s+ich|das\s+stimmt|das\s+ist\s+richtig)"
    r"[\s.!]*$",
    re.IGNORECASE,
)
_FILLER = re.compile(r"füllsatz|fuellsatz", re.IGNORECASE)
_FILLER_VERB = re.compile(
    r"\b(?:nimm|nehm|nehme|füge|füg|speichere|speicher|ergänze|merk|merke|nehmen)\b", re.IGNORECASE
)
_FILLER_CATEGORY = (
    ("control", ("schalt", "befehl", "steuer", "mach")),
    ("lookup", ("nachsehen", "nachschau", "nachseh", "abfrage", "lesen", "fragen zu")),
    ("memory", ("merk", "notier", "speicher")),
    ("claude", ("claude", "schwer", "nachschlagen")),
    ("think", ("nachdenk", "überleg", "ueberleg", "denk")),
)
_REMEMBER_LEAD = re.compile(
    r"^(?:bitte\s+)?(?:merk(?:e)?(?:\s+dir)?|notier(?:e)?(?:\s+dir)?|schreib(?:e)?\s+(?:dir\s+)?auf|"
    r"speicher(?:e)?(?:\s+dir)?)\s*[,:]?\s*(?:(?:bitte|mal|doch)\s*,?\s*)*(?:dass\s+|folgendes[:,]?\s*)?(?P<fact>.+)$",
    re.IGNORECASE,
)
_REMEMBER_TAIL = re.compile(
    r"^(?P<fact>.+?)[,.;]?\s*(?:bitte\s+)?merk(?:e)?\s+(?:dir\s+)?(?:das|es)(?:\s+bitte)?[.!]?$",
    re.IGNORECASE,
)
_CORRECTION = re.compile(
    r"\b(?:ich\s+meinte|meinte\s+ich|meine\s+ich|ich\s+meine)\b", re.IGNORECASE
)
_EXPLAIN = re.compile(
    r"^(?:was\s+(?:ist|sind|bedeutet|bedeuten|heißt|heißen)|was\s+meinst\s+du\s+mit)\s+"
    r"(?:ein|eine|der|die|das|dem|den)?\s*(?P<term>.+?)\s*\??$",
    re.IGNORECASE,
)
_WHICH_TERMS = re.compile(
    r"\b(?:welche|was\s+für)\s+(?:begriffe|wörter|woerter|namen)\b.*\b(?:kennst|weißt|weisst)\b",
    re.IGNORECASE,
)

_ALSO_WORDS = frozenset("auch ebenso ebenfalls genauso gleichfalls".split())
_REFERENT_WORDS = frozenset("sie es ihn alle alles beide beiden dieselben diese dasselbe".split())
_ALL_WORDS = frozenset("alle alles beide beiden".split())
_GLUE_WORDS = frozenset("von bei mit noch dort da hier".split())
_PERSONAL = frozenset("ich mein meine meinen meinem meiner wir uns unser unsere".split())
_COMPLAINT = re.compile(
    r"nie\s+gesagt|nicht\s+gesagt|(?:das\s+)?wollte\s+ich\s+nicht|nicht\s+gemeint|"
    r"das\s+war\s+(?:falsch|nicht\s+richtig)|\b(?:warum|wieso|weshalb)\s+hast\s+du\b",
    re.IGNORECASE,
)
_CLOSE = ("schliess", "runter", "herunter", "zumach")
_OPEN = ("oeffn", "hoch", "rauf", "aufmach")
MAX_TARGETS = 8
CORRECT_S = 120.0  # "Nein, ..." berichtigt nur, was gerade eben war
_NO_WORDS = frozenset("nein ne nee noe quatsch falsch sondern nicht".split())
_WRONG_LEAD = frozenset("das die der den doch lieber bitte ich in im war mach mache".split())
_ELLIPSIS = (
    frozenset(
        "wieder zurueck umgekehrt andersrum andersherum hoch runter herunter rauf auf zu an aus "
        "bitte doch mach mache fahr fahre ganz jetzt lieber".split()
    )
    | FILLERS
)
_NUDGE_FILL = frozenset(
    "ein mal kleines bisschen etwas noch weiter stueck "
    "wenig mach mache fahr fahre stell stelle dreh wieder "
    "bitte nochmal".split()
)
# Wort -> (Gerätetyp, Richtung, braucht "etwas" oder "weiter")
_NUDGES: dict[str, tuple[str, int, bool]] = {
    "heller": ("dimmer", 1, False),
    "dunkler": ("dimmer", -1, False),
    "waermer": ("thermostat", 1, False),
    "kaelter": ("thermostat", -1, False),
    "kuehler": ("thermostat", -1, False),
    "runter": ("shutter", 1, True),
    "herunter": ("shutter", 1, True),
    "tiefer": ("shutter", 1, False),
    "zu": ("shutter", 1, True),
    "hoch": ("shutter", -1, True),
    "rauf": ("shutter", -1, True),
    "hoeher": ("shutter", -1, False),
    "auf": ("shutter", -1, True),
}
SUGGESTION_TTL_S = 180  # so lange gilt "ja, das meine ich" nach einem Vorschlag


@dataclass(frozen=True)
class Taught:
    text: str


class TeachService:
    def __init__(
        self,
        devices: DeviceService,
        lexicon: Lexicon,
        fillers: FillerBank,
        memory: MemoryService,
        audit: Any | None = None,
        speaker_name: Callable[[], str | None] = lambda: None,
        enabled: bool = True,
        actions: ActionLog | None = None,
    ) -> None:
        self._devices = devices
        self._lexicon = lexicon
        self._fillers = fillers
        self._memory = memory
        self._audit = audit
        self._speaker = speaker_name
        self.enabled = enabled
        self._actions = actions or ActionLog()
        self.reviser = Reviser(devices, self._actions, audit)  # "revidiere das", "brich ab"

    async def intercept(self, text: str) -> str | None:
        """Eine feste Antwort, wenn der Text etwas beibringt oder klarstellt, sonst None."""
        if not self.enabled:
            return None
        clean = " ".join(text.split()).strip()
        if not clean:
            return None
        for handler in (
            self.reviser.intercept,
            self._suggestion,
            self._complaint,
            self._filler,
            self._explain,
            self._correction,
            self._contradiction,
            self._nudge,
            self._followup,
            self._remember,
            self._alias,
        ):
            reply = handler(clean)
            if isinstance(reply, Awaitable):
                reply = await reply
            if reply is not None:
                return reply
        return None

    # --- Antwort auf einen Vorschlag ("Mit X meine ich A und B") ---

    async def _suggestion(self, text: str) -> str | None:
        """Cat hat bei einem unbekannten Namen vorgeschlagen, was gemeint sein könnte. "Ja, das
        meine ich" lernt den Begriff und führt den ursprünglichen Befehl aus."""
        offer = self._devices.suggestion
        if offer is None:
            return None
        if time.monotonic() - offer.at > SUGGESTION_TTL_S:
            self._devices.suggestion = None
            return None
        short = len(tokenize(text)) <= 4
        answer = parse_yes_no(text)
        if answer is False and short:
            self._devices.suggestion = None
            return f"Okay, dann erkläre es mir bitte: „Mit {offer.term} meine ich ...“."
        if not (_YES_MEANING.match(text) or (answer is True and short)):
            return None
        self._devices.suggestion = None
        specs = self._targets(" und ".join(offer.names))
        if not specs:
            return None
        try:
            self._lexicon.add(offer.term, [s.id for s in specs])
        except ValueError as exc:
            return str(exc)
        reply = f"Okay, ab jetzt verstehe ich „{offer.term}“ als {_join([s.name for s in specs])}."
        done: list[tuple[DeviceSpec, str]] = []
        errors: list[str] = []
        for spec in specs if offer.command else []:
            command = carry(spec, offer.command or "")
            if command is None or spec.effective_risk == "high":
                continue
            try:
                result = await self._devices.command_detailed(spec.id, command, source="teach")
            except DeviceError as exc:
                errors.append(str(exc))
                continue
            done.append((result.spec, result.command))
        if self._audit is not None:
            await self._audit.record(
                "alias_learned",
                {"term": offer.term, "devices": [s.id for s in specs], "command": offer.command},
                reply,
                source="teach",
            )
        return "\n".join([reply, *confirm_many(done), *errors])

    # --- Entschuldigung ---

    def _complaint(self, text: str) -> str | None:
        if _COMPLAINT.search(text) is None:
            return None
        specs = self.reviser.offer_undo()
        if not specs:
            return "Entschuldige, das war ein Missverständnis. Ich habe zuletzt nichts geschaltet."
        return (
            "Entschuldige, das war ein Missverständnis. Zuletzt habe ich "
            f"{_join([s.name for s in specs])} geschaltet. Soll ich das rückgängig machen?"
        )

    # --- Füllsatz aufnehmen ---

    def _filler(self, text: str) -> str | None:
        if not (_FILLER.search(text) and _FILLER_VERB.search(text)):
            return None
        body = text.split(":", 1)[1] if ":" in text else ""
        if not body.strip():
            return ASK_FILLER
        hint = ""
        if match := re.search(r"\(([^)]*)\)\s*[.!]?\s*$", body):
            hint = match.group(1)
            body = body[: match.start()]
        elif match := re.search(r"\b(?:bei|für|fuer)\s+([\wäöüß ]+)$", body, re.IGNORECASE):
            hint = match.group(1)
            body = body[: match.start()]
        category = _category(hint or text.split(":", 1)[0])
        phrase = user_phrase(body)
        if phrase is None:
            return BAD_FILLER
        if not self._fillers.add_user(category, phrase):
            return "Diesen Füllsatz kenne ich schon."
        return f"Okay, neuer Füllsatz ({_CATEGORY_NAME[category]}): „{phrase}“"

    # --- Merken ---

    def _remember(self, text: str) -> str | None:
        match = _REMEMBER_TAIL.match(text) or _REMEMBER_LEAD.match(text)
        if match is None:
            return None
        fact = match.group("fact").strip().rstrip(".!")
        if len(fact) < 6:
            return None
        # "Merk dir: Alle Rollos sind A, B und C" ist eine Begriffserklärung: wirklich lernen
        # (wie "Mit X meine ich ..."), nicht nur als Notiz ablegen, die beim Schalten nichts nützt.
        if (learned := self._alias(fact)) is not None:
            return learned
        definition = bool(
            re.search(r"entspricht|bedeutet|heißt|ist gleich|meine ich|=", fact, re.I)
        )
        if not definition and set(tokenize(fact)) & _PERSONAL:
            return (
                None  # persönliche Fakten ("ich trinke ...") schreibt das Modell in dritter Person
            )
        who = self._speaker()
        title = " ".join(fact.split()[:5])[:40]
        topic = (
            "wortschatz"
            if re.search(r"entspricht|bedeutet|heißt|ist gleich", fact, re.I)
            else "allgemein"
        )
        tags = ["gemerkt", *([who] if who else [])]
        try:
            before = {n.path for n in self._memory.list_notes()}
            path = self._memory.remember(title, f"{who or 'Der Nutzer'} sagt: {fact}.", topic, tags)
        except NoteError as exc:
            return str(exc)

        async def forget() -> None:
            self._memory.delete(path)

        self._actions.add(f"die Notiz „{title}“", None if path in before else forget)
        extra = ""
        if re.search(r"rollo|rollladen|rolladen|markise|prozent", fact, re.I):
            extra = " Für Rollläden gilt bei mir: 0 Prozent ist offen, 100 Prozent ist zu."
        return f"Okay, ich habe mir gemerkt: {fact}.{extra}"

    # --- Begriffe erklären ---

    def _targets(self, raw: str) -> list[DeviceSpec] | None:
        parts = [p for p in _SPLIT.split(raw.strip().rstrip(".!?")) if p.strip()]
        if not 1 <= len(parts) <= MAX_TARGETS:
            return None
        specs: list[DeviceSpec] = []
        for part in parts:
            name = _ARTICLE.sub("", part.strip())
            try:
                try:
                    spec = self._devices.resolve(name, only_controllable=True)
                except DeviceError:
                    spec = self._devices.resolve(name)  # vielleicht nur ein Sensor
            except DeviceError:
                return None  # nur wenn ALLE Geräte eindeutig gefunden werden
            if not _covers(spec, name):
                return None  # unscharfer Treffer ("Haus" -> "Haustür"): nicht raten
            if spec not in specs:
                specs.append(spec)
        return specs

    def _alias(self, text: str) -> str | None:
        for index, pattern in enumerate(_ALIAS_PATTERNS):
            match = pattern.match(text.rstrip(".! "))
            if match is None:
                continue
            raw = match.group("term").strip(_QUOTES)
            # "Alle Rollos" (Sammelbezeichnung) und "X ist die Kurzform für Y" (ausdrücklich ein
            # anderes Wort) sind Erklärungen, auch wenn X einem Gerätenamen ähnelt.
            group_word = bool(_GROUP_LEAD.match(raw)) or index == _SYNONYM_PATTERN
            term = _ARTICLE.sub("", raw).strip(_QUOTES)
            if not term or len(term.split()) > 4 or term.lower().split()[0] in _QUESTION_WORDS:
                continue
            if not group_word:
                try:
                    spec = self._devices.resolve(term)
                    if _covers(spec, term):
                        continue  # der Begriff ist selbst ein Gerät: keine Erklärung
                except DeviceError:
                    pass
            specs = self._targets(match.group("tgt").strip(_QUOTES))
            if not specs:
                continue
            try:
                key = self._lexicon.add(term, [s.id for s in specs]).key
            except ValueError as exc:
                return str(exc)

            async def unlearn(key: str = key) -> None:
                self._lexicon.remove(key)

            self._actions.add(f"den Begriff „{term}“", unlearn)
            names = _join([s.name for s in specs])
            return f"Okay, ab jetzt verstehe ich „{term}“ als {names}."
        return None

    def _explain(self, text: str) -> str | None:
        if _WHICH_TERMS.search(text):
            rows = self._lexicon.listing()
            if not rows:
                return NO_TERMS
            return "Ich kenne: " + "; ".join(f"„{r['term']}“" for r in rows) + "."
        match = _EXPLAIN.match(text)
        if match is None:
            return None
        term = self._lexicon.lookup(match.group("term"))
        if term is None:
            return None
        known = {s.id: s.name for s in self._devices.specs}
        names = _join([known[i] for i in term.ids if i in known])
        return f"„{term.term}“ habe ich von dir als {names} gelernt."

    # --- Folgeanfragen aus dem Kontext ---

    def _scope(
        self, group: list[tuple[DeviceSpec, str]], tokens: list[str]
    ) -> list[tuple[DeviceSpec, str]]:
        """ "Alle" nach einer Schaltung an nur ein Gerät meint alle der gleichen Sorte im Raum."""
        if not set(tokens) & _ALL_WORDS or len(group) != 1:
            return group
        family = self._devices.context_family(group)
        if len(family) <= 1:
            return group
        return [(s, group[0][1]) for s in family]

    async def _followup(self, text: str) -> str | None:
        """Auf die letzte Schaltung bezogen: "Mach sie wieder auf", "Alle auch", "Ost und Nord auch"

        Nur mit frischem Kontext (letzte Schaltung nicht älter als `CAT_CONTEXT_TTL_S`), kurzen
        Sätzen und ohne Verneinung. Alles andere läuft wie bisher über das Modell."""
        if len(text.split()) > 12 or negated_or_reported(text):
            return None
        tokens = tokenize(text)
        if not tokens:
            return None
        if tokens[0] == "und" and "?" in text and not set(tokens) & _ALSO_WORDS:
            return await self._and_read(tokens)
        group = self._devices.last_group()
        if not group:
            return None
        if set(tokens) & _ALSO_WORDS:
            return await self._also(text, tokens, group)
        command = command_word(tokens, text)
        again = bool(set(tokens) & {"wieder", "zurueck", "umgekehrt", "andersrum"})
        # "Wieder hoch" ohne "es": Menschen lassen weg, was gerade klar ist.
        bare = again and set(tokens) <= _ELLIPSIS
        referent = bool(set(tokens) & _REFERENT_WORDS) or bare
        if (
            not referent
            or not (command or again)
            or (is_question(text) and "?" not in text)
            or self._devices.mentions_device(text)
        ):
            return None
        group = self._scope(group, tokens)
        pairs: list[tuple[DeviceSpec, str | None]] = []
        for spec, last in group:
            wanted = fit_command(spec, command) if command else opposite(spec, last)
            pairs.append((spec, wanted))
        return await self._run(pairs, "followup", text)

    # --- Widerspruch und Nachstellen ---

    async def _contradiction(self, text: str) -> str | None:
        """ "Nein, hoch!", "Nein, andersrum", "Nein, Marius Rollo": gleich nach einer Schaltung
        ohne "ich meinte". Beim falschen Gerät wird es zurückgesetzt und das richtige geschaltet."""
        tokens = tokenize(text)
        if len(tokens) < 2 or len(tokens) > 8 or tokens[0] not in _NO_WORDS or "?" in text:
            return None
        group = self._devices.last_group(CORRECT_S)
        if not group or any(s.effective_risk == "high" for s, _ in group):
            return None
        rest = [t for t in tokens[1:] if t not in _NO_WORDS]
        command = command_word(rest, text)
        if set(rest) <= _ELLIPSIS | _REFERENT_WORDS:
            if command is None and not set(rest) & {"andersrum", "umgekehrt", "andersherum"}:
                return None
            pairs = [(s, fit_command(s, command) if command else opposite(s, c)) for s, c in group]
            return await self._run(pairs, "correction", text)
        name = " ".join(
            w
            for w in re.findall(r"[\wäöüÄÖÜß-]+", text)[1:]
            if fold(w) not in _NO_WORDS | _WRONG_LEAD
        )
        specs = self._targets(name) if name and command is None else None
        if not specs or any(s.effective_risk == "high" for s in specs):
            return None
        if {s.id for s in specs} & {s.id for s, _ in group}:
            return None
        last = group[0][1]
        batch = self._devices.last_batch(CORRECT_S)
        undone = await self.reviser.undo_devices(batch)
        done = await self._run([(s, carry(s, last)) for s in specs], "correction", text)
        return f"{done}\n{done_line(undone)}" if done else undone

    async def _nudge(self, text: str) -> str | None:
        """ "Etwas heller", "Noch ein bisschen runter": vom jetzigen Stand aus nachstellen."""
        tokens = tokenize(text)
        if not tokens or len(tokens) > 7 or "?" in text or re.search(r"\d", text):
            return None
        rest = set(tokens) - _NUDGE_FILL - _REFERENT_WORDS - FILLERS
        if len(rest) != 1 or (step := _NUDGES.get(rest.pop())) is None:
            return None
        kind, sign, needs_more = step
        if needs_more and not set(tokens) & {"bisschen", "etwas", "weiter", "stueck", "wenig"}:
            return None  # "Runter" allein ist ein ganzer Befehl
        group = [(s, c) for s, c in self._devices.last_group() if s.type == kind]
        if not group:
            return None
        pairs: list[tuple[DeviceSpec, str | None]] = []
        for spec, _ in group:
            info = await self._devices.refresh_one(spec, notify=False)
            try:
                now = float(info.state or "")
            except ValueError:
                return None
            low, high, size = (5, 30, 1) if kind == "thermostat" else (0, 100, 20)
            pairs.append((spec, f"{min(high, max(low, now + sign * size)):g}"))
        return await self._run(pairs, "followup", text)

    async def _and_read(self, tokens: list[str]) -> str | None:
        """ "Und Ost?" nach einer Frage oder Schaltung: der Zustand des genannten Geräts
        (gleiche Sorte im Raum wie das zuletzt besprochene)."""
        last_id = self._devices.last_device
        last = next((s for s in self._devices.specs if s.id == last_id), None)
        if last is None:
            return None
        words = [t for t in tokens[1:] if t not in FILLERS and t not in _GLUE_WORDS]
        if not words:
            return None
        found = [s for s in self._devices.context_family([(last, "")]) if _names_match(s, words)]
        if len(found) != 1:
            return None
        spec = found[0]
        info = await self._devices.get_state(spec.id)
        return state_line(spec, info)

    async def _also(
        self, text: str, tokens: list[str], group: list[tuple[DeviceSpec, str]]
    ) -> str | None:
        """ "Ost und Nord auch": denselben Befehl wie eben an die genannten Geräte."""
        command = command_word(tokens, text)
        parts = [p for p in _SPLIT.split(text.strip().rstrip(".!?")) if p.strip()]
        family = self._devices.context_family(group)
        targets: list[DeviceSpec] = []
        for part in parts:
            words = [
                t
                for t in tokenize(part)
                if t not in FILLERS and t not in _ALSO_WORDS and t not in _GLUE_WORDS
            ]
            if not words:
                continue
            found = [s for s in family if _names_match(s, words)]
            if not found:
                try:
                    spec = self._devices.resolve(_ARTICLE.sub("", part.replace("auch", "").strip()))
                except DeviceError:
                    return None
                if not _covers(spec, " ".join(words)):
                    return None
                found = [spec]
            if len(found) != 1:
                return None  # nicht raten: das Modell oder eine Rückfrage übernimmt
            if found[0] not in targets:
                targets.append(found[0])
        if not targets:
            return None
        last = group[0][1]
        pairs = [(s, fit_command(s, command) if command else carry(s, last)) for s in targets]
        return await self._run(pairs, "followup", text)

    async def _run(
        self, pairs: list[tuple[DeviceSpec, str | None]], source: str, text: str
    ) -> str | None:
        lines: list[str] = []
        done: list[tuple[DeviceSpec, str]] = []
        for spec, wanted in pairs:
            if spec.effective_risk == "high":
                return (
                    "Bei Türen, Schlössern und Toren brauche ich immer einen vollständigen Befehl."
                )
            if wanted is None:
                continue
            try:
                result = await self._devices.command_detailed(spec.id, wanted, source=source)
            except DeviceError as exc:
                lines.append(str(exc))
                continue
            done.append((result.spec, result.command))
        lines = [*confirm_many(done), *lines]
        if not lines:
            return None  # passt nicht zu den Geräten von eben: normaler Weg
        if self._audit is not None:
            await self._audit.record(source, {"text": text}, " ".join(lines), source="teach")
        return "\n".join(lines)

    # --- Korrigieren ---

    async def _correction(self, text: str) -> str | None:
        if _CORRECTION.search(text) is None:
            return None
        tokens = tokenize(text)
        command = command_word(tokens, text)
        if command is None:
            return None
        group = self._devices.last_group()
        if not group:
            return "Ich weiß gerade nicht, welches Gerät du meinst. Sag es bitte als ganzen Befehl."
        group = self._scope(group, tokens)
        lines: list[str] = []
        done: list[tuple[DeviceSpec, str]] = []
        for spec, _ in group:
            if spec.effective_risk == "high":
                return (
                    "Bei Türen, Schlössern und Toren brauche ich immer einen vollständigen Befehl."
                )
            wanted = fit_command(spec, command)
            if wanted is None:
                continue
            try:
                result = await self._devices.command_detailed(spec.id, wanted, source="correction")
            except DeviceError as exc:
                lines.append(str(exc))
                continue
            done.append((result.spec, result.command))
        lines = [*confirm_many(done), *lines]
        if not lines:
            return "Das passt nicht zu den Geräten von eben. Sag es bitte als ganzen Befehl."
        if self._audit is not None:
            await self._audit.record(
                "correction", {"text": text, "command": command}, " ".join(lines), source="teach"
            )
        return "\n".join(lines)


ASK_FILLER = (
    "Welchen Füllsatz soll ich aufnehmen? Sag zum Beispiel: Nimm folgenden Füllsatz auf: "
    "Ich bin gleich so weit (bei Schalten)."
)
BAD_FILLER = (
    "Den Satz nehme ich nicht auf: Er soll kurz sein (höchstens 9 Wörter) und ohne Zahlen oder "
    "Sonderzeichen."
)
NO_TERMS = (
    "Ich kenne noch keine Begriffe von dir. Erkläre mir zum Beispiel: Mit Dachrollos meine ich "
    "Romans Rollo und Marius Rollo."
)
_QUESTION_WORDS = frozenset("was wer wie wo wann warum wieso welche welcher welches ob".split())
_CATEGORY_NAME = {
    "control": "Schalten",
    "lookup": "Nachsehen",
    "memory": "Merken",
    "think": "Nachdenken",
    "claude": "Claude",
}


def _covers(spec: DeviceSpec, name: str) -> bool:
    """Kommen alle Wörter der Eingabe (auf 5 Buchstaben genau) im Gerätenamen oder Raum vor?"""
    have = {t[:5] for t in tokenize(f"{spec.name} {spec.room} {' '.join(spec.synonyms)}")}
    wanted = [t[:5] for t in tokenize(name) if len(t) >= 3]
    return bool(wanted) and all(w in have for w in wanted)


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " und " + names[-1]


def _category(hint: str) -> str:
    folded = fold(hint)
    for category, words in _FILLER_CATEGORY:
        if any(w in folded for w in words):
            return category if category in CATEGORIES else "think"
    return "think"


def command_word(tokens: list[str], text: str) -> str | None:
    """Das neue Wort der Korrektur: schließen, öffnen, an, aus oder eine Prozentzahl."""
    if match := re.search(r"(\d{1,3})\s*(?:%|prozent)", text, re.IGNORECASE):
        return match.group(1)
    if any(t.startswith(_CLOSE) or t == "zu" for t in tokens):
        return "close"
    if any(t.startswith(_OPEN) or t in ("auf", "offen") for t in tokens):
        return "open"
    if "aus" in tokens or any(t.startswith(("ausmach", "ausschalt", "abschalt")) for t in tokens):
        return "off"
    if (
        "an" in tokens
        or "ein" in tokens
        or any(t.startswith(("anmach", "anschalt", "einschalt")) for t in tokens)
    ):
        return "on"
    return None


def fit_command(spec: DeviceSpec, command: str) -> str | None:
    """Das Wort als Befehl, der zum Gerätetyp passt (sonst None)."""
    if command.isdigit():
        return command if spec.type in ("shutter", "dimmer", "thermostat") else None
    if spec.type == "shutter":
        return {"close": "down", "open": "up"}.get(command)
    if spec.type in ("light", "switch", "dimmer"):
        return command if command in ("on", "off") else None
    return None


def _names_match(spec: DeviceSpec, words: list[str]) -> bool:
    """Passen alle Wörter ("Ost", "Markise") zum Gerätenamen oder Raum (auf den Anfang genau)?"""
    have = tokenize(f"{spec.name} {spec.room}")
    return all(any(h.startswith(w) or w.startswith(h) for h in have) for w in words)
