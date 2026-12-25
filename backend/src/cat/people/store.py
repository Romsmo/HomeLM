"""Personen, die Cat kennt, und ihre Stimm-Fingerabdrücke (data/people.json, nur für den Eigentümer
lesbar). Gespeichert wird nur, was die Person erlaubt hat; "vergiss mich" löscht alles."""

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from rapidfuzz import fuzz

from cat.intents.text import fold
from cat.voice.speaker import cosine

log = logging.getLogger("cat.people")

MAX_EMBEDDINGS = 8  # je Mikrofon
MAX_MICS = 6
ASK_GAP_S = 24 * 3600.0  # dieselbe Frage frühestens am nächsten Tag, dann immer seltener
ASK_GAP_MAX_S = 30 * 24 * 3600.0
MAX_NEGATIVES = 6
MAX_PEOPLE = 30


@dataclass
class Person:
    id: str
    name: str
    created: float = field(default_factory=time.time)
    last_seen: float = 0.0
    consent_voice: bool = False
    embeddings: list[list[float]] = field(default_factory=list)
    # Zu jedem Fingerabdruck das Mikrofon: Dieselbe Stimme klingt am Echo anders als am Handy.
    mics: list[str] = field(default_factory=list)
    # Stimmen, die dieser Person ausdrücklich NICHT gehören ("Nein, ich bin Roman").
    negatives: list[list[float]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "created": self.created,
            "last_seen": self.last_seen,
            "consent_voice": self.consent_voice,
            "embeddings": self.embeddings,
            "mics": self.mic_list(),
            "negatives": self.negatives,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Person":
        return cls(
            id=str(raw["id"]),
            name=str(raw["name"]),
            created=float(raw.get("created", time.time())),
            last_seen=float(raw.get("last_seen", 0.0)),
            consent_voice=bool(raw.get("consent_voice", False)),
            embeddings=[[float(x) for x in e] for e in raw.get("embeddings", [])],
            mics=[str(m) for m in raw.get("mics", [])],
            negatives=[[float(x) for x in e] for e in raw.get("negatives", [])],
        )

    def public(self) -> dict[str, Any]:
        """Ohne Fingerabdrücke (für die Oberfläche)."""
        return {
            "id": self.id,
            "name": self.name,
            "created": self.created,
            "last_seen": self.last_seen or None,
            "voice": self.consent_voice and bool(self.embeddings),
            "samples": len(self.embeddings),
        }

    def mic_list(self) -> list[str]:
        """Ein Mikrofon je Fingerabdruck; ältere Einträge haben keins ("")."""
        missing = len(self.embeddings) - len(self.mics)
        return [""] * missing + self.mics if missing >= 0 else self.mics[-len(self.embeddings) :]

    def similarity(self, embedding: list[float]) -> float | None:
        """Ähnlichkeit zur Stimme dieser Person: das am besten passende Mikrofon zählt."""
        groups: dict[str, list[list[float]]] = {}
        for vector, mic in zip(self.embeddings, self.mic_list(), strict=True):
            groups.setdefault(mic, []).append(vector)
        centers = [c for g in groups.values() if (c := self._center(g)) is not None]
        return max((cosine(embedding, c) for c in centers), default=None)

    def centroid(self) -> list[float] | None:
        return self._center(self.embeddings)

    @staticmethod
    def _center(embeddings: list[list[float]]) -> list[float] | None:
        if not embeddings:
            return None
        vectors = np.asarray(embeddings, dtype=np.float32)
        if len(vectors) >= 5:  # Ausreißer (z. B. eine fremde Stimme im Gespräch) nicht mitteln
            first = vectors.mean(axis=0)
            first /= np.linalg.norm(first) or 1.0
            sims = vectors @ first / np.linalg.norm(vectors, axis=1)
            keep = sims >= sims.mean() - 0.12
            if keep.sum() >= 3:
                vectors = vectors[keep]
        mean = np.mean(vectors, axis=0)
        norm = float(np.linalg.norm(mean))
        return [float(x) for x in mean / norm] if norm else None


@dataclass(frozen=True)
class Match:
    person: Person | None
    score: float  # Cosinus zum besten Treffer (0, wenn niemand eine Stimme hinterlegt hat)
    runner_up: float  # zum zweitbesten (für den Abstand)


class PeopleStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._people: dict[str, Person] = {}
        self._asked: dict[str, dict[str, float]] = {}  # Frage -> Anzahl und nächster Termin
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self._people = {p["id"]: Person.from_dict(p) for p in raw.get("people", [])}
            self._asked = {
                str(k): {"count": float(v["count"]), "next": float(v["next"])}
                for k, v in raw.get("asked", {}).items()
            }
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("%s ist unlesbar, Cat kennt niemanden", self._path)

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            data = {"people": [p.as_dict() for p in self._people.values()], "asked": self._asked}
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.chmod(tmp, 0o600)  # biometrische Daten: nur der Eigentümer
            os.replace(tmp, self._path)
        except OSError:
            log.warning("Personen konnten nicht gespeichert werden")

    # --- Nachfragen: nicht nerven (auch über Neustarts und neue Verbindungen hinweg) ---

    def may_ask(self, question: str, now: float) -> bool:
        entry = self._asked.get(question)
        return entry is None or now >= entry["next"]

    def asked(self, question: str, now: float, gap_s: float = ASK_GAP_S) -> None:
        """Die Frage wurde gestellt: Mit jedem Mal verdoppelt sich die Pause bis zum nächsten."""
        count = self._asked.get(question, {"count": 0.0})["count"]
        pause = min(gap_s * 2**count, ASK_GAP_MAX_S)
        self._asked[question] = {"count": count + 1, "next": now + pause}
        self.save()

    def answered(self, question: str) -> None:
        if self._asked.pop(question, None) is not None:
            self.save()

    # --- Personen ---

    def all(self) -> list[Person]:
        return sorted(self._people.values(), key=lambda p: p.name.lower())

    def get(self, person_id: str) -> Person | None:
        return self._people.get(person_id)

    def find_by_name(self, name: str) -> Person | None:
        """Gleicher Name (Groß-/Kleinschreibung, Umlaute egal, kleine Tippfehler erlaubt)."""
        key = fold(name)
        best: tuple[float, Person] | None = None
        for person in self._people.values():
            score = fuzz.ratio(key, fold(person.name))
            if best is None or score > best[0]:
                best = (score, person)
        return best[1] if best and best[0] >= 90 else None

    def add(self, name: str) -> Person:
        if len(self._people) >= MAX_PEOPLE:
            raise ValueError("Zu viele Personen.")
        person = Person(uuid.uuid4().hex[:12], name.strip()[:40])
        self._people[person.id] = person
        self.save()
        return person

    def remove(self, person_id: str) -> bool:
        if self._people.pop(person_id, None) is None:
            return False
        self.save()
        return True

    def forget_voice(self, person_id: str) -> bool:
        person = self._people.get(person_id)
        if person is None:
            return False
        person.embeddings.clear()
        person.mics.clear()
        person.consent_voice = False
        self.save()
        return True

    def touch(self, person: Person) -> None:
        person.last_seen = time.time()
        self.save()

    def add_embedding(self, person: Person, embedding: list[float], mic: str = "") -> None:
        """Nur mit Zustimmung (`consent_voice`). Je Mikrofon werden die ältesten ersetzt."""
        if not person.consent_voice:
            return
        rows = [*zip(person.mic_list(), person.embeddings, strict=True), (mic, embedding)]
        kept: list[tuple[str, list[float]]] = []
        count: dict[str, int] = {}
        for name, vector in reversed(rows):  # das Neueste zuerst
            if name not in count and len(count) >= MAX_MICS:
                continue
            count[name] = count.get(name, 0) + 1
            if count[name] <= MAX_EMBEDDINGS:
                kept.append((name, vector))
        kept.reverse()
        person.mics = [name for name, _ in kept]
        person.embeddings = [vector for _, vector in kept]
        self.save()

    # --- Stimme erkennen ---

    def add_negative(self, person: Person, embedding: list[float]) -> None:
        """Diese Stimme gehört NICHT zu `person` (der Nutzer hat "Nein" gesagt)."""
        person.negatives.append(embedding)
        del person.negatives[:-MAX_NEGATIVES]
        self.save()

    def match(self, embedding: list[float]) -> Match:
        scored: list[tuple[float, Person]] = []
        for person in self._people.values():
            score = person.similarity(embedding)
            if score is not None and person.consent_voice:
                if person.negatives and max(cosine(embedding, n) for n in person.negatives) >= min(
                    score, 0.8
                ):
                    score = min(score, 0.40)  # diese Stimme wurde als "nicht diese Person" gemeldet
                scored.append((score, person))
        scored.sort(key=lambda s: -s[0])
        if not scored:
            return Match(None, 0.0, 0.0)
        return Match(scored[0][1], scored[0][0], scored[1][0] if len(scored) > 1 else 0.0)
