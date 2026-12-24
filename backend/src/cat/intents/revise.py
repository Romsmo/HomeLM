"""Zurücknehmen, abbrechen, berichtigen: "Revidiere das", "Brich das ab", "Nein, hoch".

Menschen berichtigen sich im Gespräch etwa alle anderthalb Minuten, und fast immer geht es um das
eben Gesagte (Quellen in docs/memory.md). Das lokale Modell sieht geschaltete Runden nicht im
Verlauf und behauptete deshalb "Revidiert.", ohne etwas zu tun. Darum läuft das hier fest und
ohne Modell:

- **Zurücknehmen** ("revidiere das", "rückgängig", "doch nicht", "wie vorher") stellt den Zustand
  vor der letzten Handlung wieder her: Geräte, Timer, Listen, Notizen.
- **Abbrechen** ("brich das ab", "stopp", "halt an") hält einen fahrenden Rollladen an. Ist nichts
  mehr in Bewegung, nimmt es die letzte Handlung zurück.
- **Alter:** Bis `context_ttl_s` (10 Minuten) sofort, bis `RECALL_S` (2 Stunden) nach einer
  Rückfrage, die sagt, was gemeint ist. Danach gilt nichts mehr als "das".

Türen, Schlösser und Tore brauchen immer einen vollständigen Befehl.
"""

import re
import time
from typing import Any

from rapidfuzz import fuzz

from cat.devices.colors import PREFIX
from cat.devices.commands import DeviceError
from cat.devices.models import DeviceSpec
from cat.devices.service import DeviceService, Recent
from cat.intents.replies import confirm_many, done_line
from cat.intents.text import ABORT_WORDS, FILLERS, is_abort, tokenize
from cat.memory.actions import Action, ActionLog
from cat.people.parse import parse_yes_no

TRAVEL_S = 75.0  # so lange kann ein Rollladen nach dem Befehl noch fahren
RECALL_S = 2 * 3600.0
OFFER_S = 90.0
MAX_WORDS = 10
RISKY = "Bei Türen, Schlössern und Toren brauche ich immer einen vollständigen Befehl."
NOTHING = "Ich weiß gerade nicht, was ich rückgängig machen soll."

_UNDO_STEMS = ("revidier", "widerruf", "rueckgaeng", "annullier", "undo")
_UNDO_PHRASES = re.compile(
    r"\bnimm\w* (?:\w+ ){0,3}zurueck\b|"
    r"\b(?:mach|stell|setz|fahr|dreh)\w* (?:es|das|sie|ihn|alles) (?:bitte )?(?:wieder )?"
    r"(?:zurueck|hin|her|wie (?:es )?(?:vorher|vorhin|davor|eben|zuvor))\b|"
    r"\bso wie (?:es )?(?:vorher|vorhin|davor|zuvor)\b|\bwie (?:es )?(?:vorher|vorhin) war\b|"
    r"^(?:(?:ach|nein|ne|oh|aeh|ups|cat|dann|das) )*(?:lieber )?doch (?:lieber )?nicht$|"
    r"^(?:bitte )?(?:wieder )?zurueck(?: bitte)?$"
)
_IGNORED = frozenset(
    """
    nochmal noch einmal wieder bitte alles beide sie ihn das es letzte letzten letzter letztes
    befehl aktion schaltung aenderung vorherige vorherigen vorher vorhin davor zuvor eben war so wie
    hin her zurueck nein ne nee ach oh ups doch nicht lieber mach mache stell stelle setz setze fahr
    fahre dreh drehe nimm nehme sofort schnell warte moment ganz dass auch cat rueckwaerts von
    """.split()
)
_RECALL = re.compile(
    r"^(?:was|welche\w*|wen)\b.*\bhast du\b.*\b(?:gemacht|getan|geschaltet|gesteuert|gefahren|"
    r"veraendert|geaendert)$|^was war (?:das|dein) letzte\w*(?: befehl| aktion)?$"
)


def is_undo(text: str) -> bool:
    """ "Revidiere das nochmal", "Mach das rückgängig", "Ach, doch nicht"."""
    tokens = tokenize(text)
    if not tokens or len(tokens) > MAX_WORDS or tokens[0] in ("warum", "wieso", "weshalb", "was"):
        return False
    if any(t.startswith(_UNDO_STEMS) for t in tokens):
        return True
    # Die Spracherkennung kennt das seltene Wort nicht sicher ("revediere", "rividiere").
    if any(len(t) >= 7 and fuzz.ratio(t, "revidiere") >= 78 for t in tokens):
        return True
    return bool(_UNDO_PHRASES.search(" ".join(tokens)))


def ago(seconds: float) -> str:
    if seconds < 90:
        return "gerade eben"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"vor {minutes} Minuten"
    hours = round(seconds / 3600)
    return "vor einer Stunde" if hours == 1 else f"vor {hours} Stunden"


class Reviser:
    def __init__(self, devices: DeviceService, actions: ActionLog, audit: Any | None) -> None:
        self._devices = devices
        self._actions = actions
        self._audit = audit
        self._offer: tuple[float, list[Recent] | Action] | None = None

    async def intercept(self, text: str) -> str | None:
        if (reply := await self._offered(text)) is not None:
            return reply
        if _RECALL.match(" ".join(tokenize(text))):
            return self._recall()
        abort = is_abort(text)
        if not abort and not is_undo(text):
            return None
        rest = [t for t in tokenize(text) if t not in FILLERS and t not in _IGNORED]
        rest = [t for t in rest if t not in ABORT_WORDS or not abort]
        rest = [t for t in rest if not is_undo(t) and t != "ab"]
        return await self._revise(rest, abort)

    # --- Was ist "das"? ---

    def _named(self, words: list[str]) -> list[Recent]:
        """ "Revidiere das Rollo in der Küche": nur dieses Gerät, wenn es kürzlich dran war."""
        batch = self._devices.last_batch(RECALL_S)
        if not words:
            return batch
        hits = [r for r in batch if self._matches(r, words)]
        if hits:
            return hits
        for row in reversed(self._devices.history):
            if time.monotonic() - row.at <= RECALL_S and self._matches(row, words):
                return [row]
        return []

    def _matches(self, row: Recent, words: list[str]) -> bool:
        spec = self._devices.spec(row.device)
        if spec is None:
            return False
        have = tokenize(f"{spec.name} {spec.room} {' '.join(spec.synonyms)}")
        kind = {"shutter": ("rollo", "rolla", "jalou", "marki"), "light": ("licht", "lampe")}
        stems = kind.get(spec.type, ())
        return all(
            w.startswith(stems or ("\0",))
            or any(h.startswith(w[:5]) or w.startswith(h[:5]) for h in have if len(h) >= 3)
            for w in words
        )

    async def _revise(self, words: list[str], abort: bool) -> str | None:
        batch = self._named(words)
        action = self._actions.last() if not words else None
        now = time.monotonic()
        if action and now - action.at > RECALL_S:
            action = None
        if action and (not batch or action.at > batch[-1].at):
            if action.undo is None:
                return f"Das lässt sich nicht zurücknehmen: {action.label}."
            if now - action.at > self._devices.context_ttl_s:
                return self._ask(action, action.label, now - action.at)
            return await self.undo_action(action)
        if not batch:
            if words:
                return None  # es geht um etwas anderes: normaler Weg
            return "Es läuft gerade nichts, was ich abbrechen könnte." if abort else NOTHING
        age = now - batch[-1].at
        if abort and age <= TRAVEL_S and (reply := await self._halt(batch)) is not None:
            return reply
        if age > self._devices.context_ttl_s or (abort and age > TRAVEL_S):
            return self._ask(batch, self._describe(batch), age)
        return await self.undo_devices(batch)

    # --- Rückfrage bei Älterem ---

    def _ask(self, what: "list[Recent] | Action", label: str, age: float) -> str:
        self._offer = (time.monotonic(), what)
        return f"Meinst du {ago(age)}: {label}? Soll ich das rückgängig machen?"

    def offer_undo(self) -> list[DeviceSpec]:
        """Nach einer Beschwerde ("Das wollte ich nicht"): die Geräte der letzten Schaltung, für
        die ein "ja" sie zurücksetzt. Leer, wenn es nichts gibt."""
        batch = self._devices.last_batch(self._devices.context_ttl_s)
        if batch:
            self._offer = (time.monotonic(), batch)
        return self._specs(batch)

    async def _offered(self, text: str) -> str | None:
        if self._offer is None:
            return None
        at, what = self._offer
        self._offer = None
        if time.monotonic() - at > OFFER_S:
            return None
        answer = parse_yes_no(text)
        if answer is False or (answer is None and is_abort(text)):
            return "Okay, ich lasse es so."
        if answer is None or len(text.split()) > 6:
            return None
        if isinstance(what, Action):
            return await self.undo_action(what)
        return await self.undo_devices(what)

    # --- Ausführen ---

    def _specs(self, batch: list[Recent]) -> list[DeviceSpec]:
        ids = dict.fromkeys(r.device for r in batch)
        return [s for i in ids if (s := self._devices.spec(i)) is not None]

    def _describe(self, batch: list[Recent]) -> str:
        pairs = [(s, r.command) for r in batch if (s := self._devices.spec(r.device))]
        return " ".join(done_line(line) for line in confirm_many(pairs)).rstrip(".")

    async def undo_action(self, action: Action) -> str:
        assert action.undo is not None
        self._actions.drop(action)
        await action.undo()
        reply = f"Okay, zurückgenommen: {action.label}."
        await self._record("undo", reply)
        return reply

    async def _halt(self, batch: list[Recent]) -> str | None:
        """Rollläden in Fahrt anhalten. None, wenn nichts davon fährt."""
        moving = [
            (spec, r)
            for r in batch
            if (spec := self._devices.spec(r.device)) and spec.type == "shutter"
        ]
        if not moving or any(s.effective_risk == "high" for s, _ in moving):
            return None
        done, errors = await self._send([(spec, "stop") for spec, _ in moving], "abort")
        others = [r for r in batch if r.device not in {s.id for s, _ in moving}]
        lines = [*confirm_many(done), *errors]
        if others:
            lines.append(await self.undo_devices(others))
        reply = "\n".join(lines)
        await self._record("abort", reply)
        return reply

    async def undo_devices(self, batch: list[Recent]) -> str:
        pairs: list[tuple[DeviceSpec, str]] = []
        seen: set[str] = set()
        for row in batch:  # der älteste Zustand je Gerät zählt
            spec = self._devices.spec(row.device)
            if spec is None or spec.id in seen:
                continue
            seen.add(spec.id)
            if spec.effective_risk == "high":
                return RISKY
            # Meldet das Gerät keinen Zustand, hilft das Gegenteil ("runter" -> "hoch").
            if row.command.startswith(PREFIX):
                continue  # die Farbe davor meldet Cat niemand: lieber ehrlich passen
            wanted = restore_command(spec, row.before) or opposite(spec, row.command)
            if wanted is not None:
                pairs.append((spec, wanted))
        if not pairs:
            return "Den vorherigen Zustand kenne ich nicht, deshalb kann ich es nicht zurücksetzen."
        done, errors = await self._send(pairs, "undo")
        reply = "\n".join([*confirm_many(done), *errors])
        await self._record("undo", reply)
        return reply

    async def _send(
        self, pairs: list[tuple[DeviceSpec, str]], source: str
    ) -> tuple[list[tuple[DeviceSpec, str]], list[str]]:
        done: list[tuple[DeviceSpec, str]] = []
        errors: list[str] = []
        for spec, command in pairs:
            try:
                result = await self._devices.command_detailed(spec.id, command, source=source)
            except DeviceError as exc:
                errors.append(str(exc))
                continue
            done.append((result.spec, result.command))
        return done, errors

    async def _record(self, tool: str, reply: str) -> None:
        if self._audit is not None:
            await self._audit.record(tool, {}, reply, source="teach")

    # --- Erinnern ---

    def _recall(self) -> str:
        """ "Was hast du gerade gemacht?": aus dem Kurzzeitgedächtnis, nie geraten."""
        now = time.monotonic()
        rows: list[tuple[float, str]] = [(a.at, a.label) for a in self._actions.since(RECALL_S)]
        turns: dict[int, list[Recent]] = {}
        for row in self._devices.history:
            if now - row.at <= RECALL_S:
                turns.setdefault(row.turn, []).append(row)
        rows += [(b[-1].at, self._describe(b)) for b in turns.values()]
        if not rows:
            return "In den letzten zwei Stunden habe ich nichts geschaltet oder geändert."
        rows.sort(key=lambda r: -r[0])
        line = "; ".join(f"{ago(now - at)}: {label}" for at, label in rows[:3])
        return f"{line[0].upper()}{line[1:]}."


def restore_command(spec: DeviceSpec, before: str | None) -> str | None:
    """Der Befehl, der den Zustand vor der Schaltung wiederherstellt (sonst None)."""
    if before is None:
        return None
    raw = before.strip().upper()
    if raw in ("ON", "OFF") and spec.type in ("light", "switch", "dimmer"):
        return raw.lower()
    try:
        number = float(before.replace(",", "."))
    except ValueError:
        return None
    if spec.type in ("shutter", "dimmer", "thermostat"):
        return f"{number:g}"
    return None


def carry(spec: DeviceSpec, last: str) -> str | None:
    """Den Befehl von eben für dieses Gerät, wenn er zum Typ passt (up/down, on/off, Zahl)."""
    if last in ("up", "down"):
        return last if spec.type == "shutter" else None
    if last.startswith(PREFIX):
        return last if spec.color else None
    if last in ("on", "off"):
        return last if spec.type in ("light", "switch", "dimmer") else None
    if last.replace(".", "", 1).isdigit():
        return last if spec.type in ("shutter", "dimmer", "thermostat") else None
    return None


def opposite(spec: DeviceSpec, last: str) -> str | None:
    """Das Gegenteil des letzten Befehls ("wieder auf" nach "zu")."""
    flip = {"up": "down", "down": "up", "on": "off", "off": "on"}
    if last in flip:
        return carry(spec, flip[last])
    if spec.type == "shutter" and last.replace(".", "", 1).isdigit():
        return "up" if float(last) >= 50 else "down"
    return None
