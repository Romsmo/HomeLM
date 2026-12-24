"""Einstellungen, die sich in der Verwaltung ändern lassen (docs/admin.md).

Sie liegen in `data/config/settings.json` und gelten vor der `.env`. Änderbar ist nur, was unten in
FIELDS steht: keine Geheimnisse, keine Netzwerk- und Zugriffsregeln, keine Pfade. Die gibt es
weiterhin nur in der `.env` auf dem Server.

Ist die Datei unlesbar, gilt die `.env`, die Gerätesteuerung aber `readonly`: Eine in der
Oberfläche verschärfte Steuerung darf nicht stillschweigend wieder aufgehen.
"""

import json
import logging
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

from cat.config import Settings
from cat.files_atomic import write_atomic

log = logging.getLogger("cat.settings")

Kind = Literal["bool", "int", "float", "text", "choice", "multi"]
CONTROL_ORDER = {"readonly": 0, "test": 1, "full": 2}


@dataclass(frozen=True)
class Field:
    key: str
    group: str
    label: str
    help: str
    kind: Kind
    live: bool = False  # gilt sofort, sonst erst nach einem Neustart von Cat
    options: tuple[tuple[str, str], ...] = ()
    min: float | None = None
    max: float | None = None
    unit: str = ""
    pattern: str = ""
    optional: bool = False


FIELDS: tuple[Field, ...] = (
    Field(
        "device_control",
        "Geräte",
        "Gerätesteuerung",
        "Was Cat schalten darf. Türen, Schlösser und Garagen fragen immer nach.",
        "choice",
        live=True,
        options=(
            ("readonly", "Nur lesen"),
            ("test", "Nur Testgeräte"),
            ("full", "Alle freigegebenen Geräte"),
        ),
    ),
    Field(
        "context_ttl_s",
        "Geräte",
        "Gedächtnis für Folgeanfragen",
        "So lange bezieht sich „mach sie wieder auf“ auf die letzte Schaltung.",
        "int",
        live=True,
        min=0,
        max=3600,
        unit="s",
    ),
    Field(
        "voice",
        "Sprache",
        "Sprachfunktion",
        "Mikrofon und Satelliten. Braucht etwa 600 MB Arbeitsspeicher.",
        "bool",
    ),
    Field(
        "wake_required",
        "Sprache",
        "Aktivierungsphrase im Browser nötig",
        "Ohne Phrase antwortet Cat im Browser auf alles, was es hört. Satelliten haben ein "
        "eigenes Wake-Word.",
        "bool",
        live=True,
    ),
    Field(
        "wake_phrases",
        "Sprache",
        "Aktivierungsphrasen",
        "Mit Komma getrennt.",
        "text",
        live=True,
        max=200,
    ),
    Field(
        "wake_followup_s",
        "Sprache",
        "Weiterreden ohne Phrase",
        "So lange nach einer Antwort braucht es keine neue Phrase.",
        "int",
        live=True,
        min=0,
        max=120,
        unit="s",
    ),
    Field(
        "vad_silence_s",
        "Sprache",
        "Pause bis zum Satzende",
        "Kürzer antwortet schneller, schneidet aber eher ab.",
        "float",
        min=0.3,
        max=3,
        unit="s",
    ),
    Field(
        "stt_model",
        "Sprache",
        "Spracherkennung",
        "Modell für Sprache zu Text. „small“ versteht besser, „base“ ist schneller.",
        "choice",
        options=(("small", "small"), ("base", "base")),
    ),
    Field(
        "tts_engine",
        "Sprache",
        "Sprachausgabe",
        "Supertonic klingt natürlicher, Piper antwortet schneller. Fällt Supertonic aus, spricht "
        "Piper.",
        "choice",
        options=(("supertonic", "Supertonic"), ("piper", "Piper")),
    ),
    Field(
        "supertonic_voice",
        "Sprache",
        "Supertonic-Stimme",
        "Wer spricht, wenn Supertonic gewählt ist.",
        "choice",
        live=True,
        options=tuple(
            (f"{kind.lower()}-{n}", f"{kind} {n}") for kind in ("Frau", "Mann") for n in range(1, 6)
        ),
    ),
    Field(
        "tts_voice",
        "Sprache",
        "Piper-Stimme",
        "Name einer Piper-Stimme. Eine neue Stimme lädt Cat beim Neustart herunter.",
        "text",
        max=60,
        pattern=r"[a-z]{2}_[A-Z]{2}-[a-z0-9_]+-(x_low|low|medium|high)",
    ),
    Field(
        "quick",
        "Antworten",
        "Quick-Response",
        "Feste Sätze und Gerätebefehle beantwortet Cat sofort, ohne auf die KI zu warten.",
        "bool",
        live=True,
    ),
    Field(
        "filler",
        "Antworten",
        "Füllsätze beim Nachdenken",
        "Cat sagt „Moment, ich schaue nach“, wenn die Antwort dauert.",
        "bool",
        live=True,
    ),
    Field(
        "filler_delay_s",
        "Antworten",
        "Füllsatz nach",
        "Wartezeit bis zum ersten Füllsatz.",
        "float",
        live=True,
        min=0.3,
        max=10,
        unit="s",
    ),
    Field(
        "claude_daily_limit",
        "Claude",
        "Tageslimit",
        "So viele Fragen gehen pro Tag höchstens an Claude. 0 schaltet Claude ab.",
        "int",
        live=True,
        min=0,
        max=500,
        unit="Fragen",
    ),
    Field(
        "claude_model",
        "Claude",
        "Claude-Modell",
        "Größere Modelle verbrauchen das Abo-Limit schneller.",
        "choice",
        options=(("haiku", "Haiku"), ("sonnet", "Sonnet"), ("opus", "Opus")),
    ),
    Field(
        "claude_supervise",
        "Claude",
        "Aufseher-Modus",
        "Claude darf Cats Werkzeuge nutzen, wenn das lokale Modell nicht weiterweiß. Dabei geht "
        "die Geräteliste an Anthropic.",
        "bool",
    ),
    Field(
        "claude_max_rounds",
        "Claude",
        "Runden je Anfrage",
        "Höchstzahl der Rückfragen zwischen Cat und Claude.",
        "int",
        min=1,
        max=8,
    ),
    Field(
        "claude_memory",
        "Claude",
        "Notizen freigeben",
        "Claude darf Cats Notizen lesen.",
        "bool",
    ),
    Field(
        "learn",
        "Lernen und Gedächtnis",
        "Kurzbefehle lernen",
        "Wiederholte Anfragen beantwortet Cat danach ohne Sprachmodell.",
        "bool",
        live=True,
    ),
    Field(
        "learn_after",
        "Lernen und Gedächtnis",
        "Lernen nach",
        "So oft muss dieselbe Anfrage gleich gelöst werden.",
        "int",
        min=1,
        max=10,
        unit="Mal",
    ),
    Field(
        "teach",
        "Lernen und Gedächtnis",
        "Erklärungen verstehen",
        "„Mit Dachrollos meine ich …“ und Korrekturen.",
        "bool",
    ),
    Field(
        "reflect",
        "Lernen und Gedächtnis",
        "Fakten selbst merken",
        "Cat legt Dauerhaftes aus Gesprächen als Notiz ab.",
        "bool",
    ),
    Field(
        "session_log",
        "Lernen und Gedächtnis",
        "Gespräche speichern",
        "Der Verlauf bleibt auf dem Server.",
        "bool",
    ),
    Field(
        "people",
        "Personen",
        "Personen kennen",
        "Cat merkt sich, wer im Haushalt lebt, und spricht dich mit Namen an.",
        "bool",
    ),
    Field(
        "speaker",
        "Personen",
        "An der Stimme erkennen",
        "Nur mit ausdrücklichem Ja der Person. Die Stimme bleibt auf dem Server.",
        "bool",
    ),
    Field(
        "people_voice_ask",
        "Personen",
        "Unbekannte Stimmen ansprechen",
        "Cat fragt nach dem Namen.",
        "bool",
    ),
    Field(
        "people_chat_ask",
        "Personen",
        "Im Chat nach dem Namen fragen",
        "Nur, wenn noch niemand bekannt ist.",
        "bool",
    ),
    Field(
        "music_duck",
        "Musik",
        "Musik beim Sprechen leiser",
        "Solange du mit Cat sprichst, wird die Musik auf der Anlage und auf dem Echo leiser. Aus: "
        "Sie bleibt gleich laut, dann versteht dich der Echo bei lauter Musik schlechter.",
        "bool",
        live=True,
    ),
    Field("weather_name", "Wetter", "Ort", "Nur zur Anzeige.", "text", max=60),
    Field(
        "weather_lat",
        "Wetter",
        "Breitengrad",
        "Zum Beispiel 52,52. Geht an den Wetterdienst Open-Meteo.",
        "float",
        min=-90,
        max=90,
        unit="°",
        optional=True,
    ),
    Field(
        "weather_lon",
        "Wetter",
        "Längengrad",
        "Zum Beispiel 13,40.",
        "float",
        min=-180,
        max=180,
        unit="°",
        optional=True,
    ),
)
_BY_KEY = {f.key: f for f in FIELDS}


def _number(field: Field, value: Any) -> float | None:
    if value is None and field.optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{field.label}: Bitte eine Zahl eingeben")
    if field.kind == "int" and value != int(value):
        raise ValueError(f"{field.label}: Bitte eine ganze Zahl eingeben")
    if (field.min is not None and value < field.min) or (
        field.max is not None and value > field.max
    ):
        raise ValueError(f"{field.label}: Erlaubt ist {field.min:g} bis {field.max:g}")
    return int(value) if field.kind == "int" else float(value)


def check(key: str, value: Any) -> Any:
    """Prüft einen Wert und gibt ihn bereinigt zurück. Wirft ValueError mit deutscher Meldung."""
    field = _BY_KEY.get(key)
    if field is None:
        raise ValueError(f"Die Einstellung '{key}' lässt sich hier nicht ändern")
    if field.kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{field.label}: Bitte an oder aus wählen")
        return value
    if field.kind in ("int", "float"):
        return _number(field, value)
    if not isinstance(value, str):
        raise ValueError(f"{field.label}: Ungültiger Wert")
    if field.kind == "choice":
        if value not in {o for o, _ in field.options}:
            raise ValueError(f"{field.label}: Diese Auswahl gibt es nicht")
        return value
    text = " ".join(value.split())
    if len(text) > (field.max or 200):
        raise ValueError(f"{field.label}: Höchstens {field.max:g} Zeichen")
    if field.pattern and not re.fullmatch(field.pattern, text):
        raise ValueError(f"{field.label}: Dieses Format kennt Cat nicht")
    if key == "wake_phrases" and not any(p.strip() for p in text.split(",")):
        raise ValueError(f"{field.label}: Mindestens eine Phrase angeben")
    return text


class SettingsStore:
    """`base` kommt aus der .env, `values` aus der Verwaltung, `running` ist gerade in Kraft."""

    def __init__(self, base: Settings) -> None:
        self.base = base
        self.path = base.ui_settings_file
        self.values: dict[str, Any] = {}
        self.error: str | None = None
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.values = {k: check(k, v) for k, v in raw.items()}
            except (OSError, ValueError, AttributeError) as exc:
                self.values = {"device_control": "readonly"}
                self.error = (
                    "settings.json ist unlesbar. Es gilt die .env, Steuern ist ausgeschaltet."
                )
                log.error("%s (%s)", self.error, exc)
        self.running = base.model_copy(update=self.values)

    def desired(self, key: str) -> Any:
        return self.values.get(key, getattr(self.base, key))

    def loosens(self, changes: dict[str, Any]) -> bool:
        """Darf Cat danach mehr schalten als jetzt? Dann ist das Passwort nötig."""
        if "device_control" not in changes:
            return False
        new = changes["device_control"] or self.base.device_control
        return CONTROL_ORDER[new] > CONTROL_ORDER[self.running.device_control]

    def save(self, changes: dict[str, Any], reset: list[str]) -> list[str]:
        """Speichert geprüfte Werte. Gibt die Schlüssel zurück, die sofort gelten."""
        if self.error:
            raise ValueError(f"{self.error} Bitte zuerst die Datei korrigieren.")
        values = {k: v for k, v in {**self.values, **changes}.items() if k not in reset}
        write_atomic(self.path, json.dumps(values, ensure_ascii=False, indent=1))
        self.values = values
        live = [k for k in {*changes, *reset} if _BY_KEY[k].live]
        for key in live:
            setattr(self.running, key, self.desired(key))
        return live

    def pending(self) -> list[str]:
        """Einstellungen, die erst nach einem Neustart gelten."""
        return [f.key for f in FIELDS if self.desired(f.key) != getattr(self.running, f.key)]

    def listing(self) -> list[dict[str, Any]]:
        waiting = set(self.pending())
        return [
            {
                **{k: v for k, v in asdict(f).items() if k != "pattern"},
                "options": [{"value": v, "label": label} for v, label in f.options],
                "value": self.desired(f.key),
                "default": getattr(self.base, f.key),
                "changed": f.key in self.values,
                "pending": f.key in waiting,
            }
            for f in FIELDS
        ]
