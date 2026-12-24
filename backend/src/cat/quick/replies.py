"""Antworten der Quick-Responses: abwechseln und neue Formulierungen vom Modell prüfen.

Die Aktion läuft immer zuerst und wartet nie auf das Modell. Neue Formulierungen schreibt das lokale
Modell im Leerlauf (`Workshop`), danach stehen sie sofort bereit.
"""

import logging
import random
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from cat.intents.text import fold, tokenize
from cat.quick.model import MAX_VARIANTS, DeviceReplies, Entry

log = logging.getLogger("cat.quick")

Generate = Callable[[str], Awaitable[str]]

# {geraet} ist der Name, {wert} die Zahl. Bei mehreren Geräten gilt der feste Satz.
DEVICE_REPLIES: dict[str, tuple[str, ...]] = {
    "on": ("Okay, {geraet} ist an.", "{geraet} ist an.", "Ist an: {geraet}."),
    "off": ("Okay, {geraet} ist aus.", "{geraet} ist aus.", "Ist aus: {geraet}."),
    "up": ("Okay, {geraet} fährt hoch.", "{geraet} fährt hoch."),
    "down": ("Okay, {geraet} fährt runter.", "{geraet} fährt runter."),
    "stop": ("Okay, {geraet} hält an.", "{geraet} hält an."),
    "prozent": ("Okay, {geraet} steht auf {wert} Prozent.", "{geraet} auf {wert} Prozent."),
    "grad": ("Okay, {geraet} ist auf {wert} Grad gestellt.", "{geraet} auf {wert} Grad."),
}
DEVICE_LABELS = {
    "on": "Einschalten", "off": "Ausschalten", "up": "Hochfahren", "down": "Herunterfahren",
    "stop": "Anhalten", "prozent": "Auf Prozent stellen", "grad": "Temperatur stellen",
}  # fmt: skip
_REF = re.compile(r"\{[a-z0-9_]+\}")
# Wörter, die sagen, was passiert ist. Eine neue Formulierung darf keins davon dazuerfinden.
_CLAIMS = frozenset(
    "an ein aus auf zu hoch runter herunter rauf offen geschlossen gestoppt angehalten halt "
    "eingeschaltet ausgeschaltet hochgefahren heruntergefahren runtergefahren geoeffnet "
    "nicht kein keine nie leider fehler".split()
)


def valid_variant(raw: str, sources: list[str]) -> str | None:
    """Eine neue Formulierung zählt nur, wenn sie nichts anderes behauptet als die Vorlage."""
    text = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw).strip().strip("\"„“”'")
    if not 2 <= len(text) <= 200 or re.search(r"[*_#`<>|{}]", _REF.sub(" ", text)):
        return None
    words = tokenize(_REF.sub(" ", text))
    if not 1 <= len(words) <= 24 or not re.search(r"[.!?]$", text):
        return None
    if re.search(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", text):
        return None
    for source in sources:
        if sorted(_REF.findall(source)) != sorted(_REF.findall(text)):
            continue
        plain = _REF.sub(" ", source)
        have = set(tokenize(plain))
        numbers = {w for w in words if w[0].isdigit()}
        claims = set(words) & _CLAIMS
        # Die Aussage muss bleiben ("aus") und darf nicht kippen ("an").
        if numbers <= have and claims == have & _CLAIMS:
            return text
    return None


class Picker:
    """Wechselt die Antworten ab: nie zweimal hintereinander dieselbe."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._last: dict[str, str] = {}

    def pick(self, key: str, texts: Iterable[str]) -> str:
        pool = list(dict.fromkeys(t for t in texts if t))
        if not pool:
            return ""
        fresh = [t for t in pool if t != self._last.get(key)] or pool
        self._last[key] = self._rng.choice(fresh)
        return self._last[key]


@dataclass
class Job:
    """Wofür neue Formulierungen gebraucht werden."""

    situation: str
    sources: list[str]
    target: DeviceReplies | Entry


def job_prompt(job: Job) -> str:
    shown = "\n".join(f"- {t}" for t in job.sources[:4])
    return (
        f"Ein freundlicher Heimassistent antwortet kurz. Situation: {job.situation}\n"
        f"Seine Antworten bisher:\n{shown}\n\n"
        "Schreibe 5 neue Antworten mit genau derselben Aussage, natürlich, locker und jede etwas "
        "anders, höchstens 12 Wörter. Wörter in geschweiften Klammern wie {geraet} übernimmst du "
        "unverändert. Keine neuen Zahlen oder Tatsachen, keine Emojis, kein Markdown. Jede "
        "Antwort in einer eigenen Zeile mit Satzzeichen am Ende, sonst nichts."
    )


class Workshop:
    """Schreibt im Leerlauf neue Formulierungen, höchstens `per_day` Läufe."""

    def __init__(
        self,
        jobs: Callable[[], list[Job]],
        save: Callable[[], None],
        generate: Generate,
        idle: Callable[[], bool],
        per_day: int = 6,
    ) -> None:
        self._jobs, self._save = jobs, save
        self._generate, self._idle, self._per_day = generate, idle, per_day
        self._runs: list[float] = []
        self._tried: dict[str, float] = {}

    async def run_once(self) -> list[str]:
        now = time.time()
        self._runs = [t for t in self._runs if now - t < 86400]
        if len(self._runs) >= self._per_day or not self._idle():
            return []
        # Zuerst, was am wenigsten Auswahl hat. Klappt etwas nicht, ist es heute nicht mehr dran.
        waiting = [
            j
            for j in self._jobs()
            if j.sources
            and len(j.target.variants) < MAX_VARIANTS
            and now - self._tried.get(j.situation, 0) > 86400
        ]
        if not waiting:
            return []
        job = min(waiting, key=lambda j: len(j.target.variants))
        self._runs.append(now)
        self._tried[job.situation] = now
        try:
            text = await self._generate(job_prompt(job))
        except Exception:
            log.info("Neue Formulierungen: Das Modell war nicht erreichbar, später wieder")
            self._tried.pop(job.situation)
            return []
        known = {fold(t) for t in (*job.sources, *job.target.variants, *job.target.banned)}
        added: list[str] = []
        for line in text.splitlines():
            clean = valid_variant(line, job.sources)
            if clean is None or fold(clean) in known:
                continue
            if len(job.target.variants) >= MAX_VARIANTS:
                break
            known.add(fold(clean))
            job.target.variants.append(clean)
            added.append(clean)
        if added:
            self._save()
            log.info("Neue Formulierungen (%s): %s", job.situation, " | ".join(added))
        return added
