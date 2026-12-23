"""Versteht, was der Nutzer mit Skills will: anlegen, starten, ansehen, ändern, löschen.

Reine Textverarbeitung ohne Sprachmodell. Alles hier ist streng: Im Zweifel ist ein Satz kein
Skill-Befehl und geht den normalen Weg.
"""

import re
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from cat.intents.text import FILLERS, fold, is_question, parse_number, tokenize
from cat.skills.model import SLOT, Skill

_NOUN = r"(?:skills?|skils?|f(?:ä|ae)higkeit(?:en)?|skripte?|skripts?|scripts?|routinen?|makros?)"
# "Schreib mir ein Python-Skript" will Code sehen, keinen Skill.
_CODE = re.compile(
    r"\b(?:python|bash|shell|java|javascript|html|powershell|sql|php)\b", re.IGNORECASE
)
_CREATE = re.compile(
    r"\b(?:erstell|bau|leg|mach|schreib|programmier|lern|entwick|entwerf|richt|speicher|nimm|"
    r"f(?:ü|ue)g|brauch|m(?:ö|oe)chte|will|h(?:ä|ae)tte|w(?:ü|ue)nsch)\w*\b[^.!?]{0,30}?"
    rf"\b(?:ein(?:en?)?|neuen?|neues|folgenden?|folgendes)\s+(?:\w+\s+)?{_NOUN}\b"
    rf"|^\W*(?:cat\W+)?neue[rs]?\s+{_NOUN}\b"
    r"|^\W*(?:cat\W+)?bring\s+dir\s+(?:bitte\s+)?bei\b"
    rf"|\b{_NOUN}\s+(?:erstellen|bauen|anlegen|schreiben|programmieren|aufnehmen)\b",
    re.IGNORECASE,
)
# "Ich möchte eine Routine löschen" legt nichts an.
_MANAGE = re.compile(
    rf"\b{_NOUN}\b.{{0,30}}\b(?:l(?:ö|oe)schen|entfernen|(?:ä|ae)ndern|starten|ausf(?:ü|ue)hren|"
    r"stoppen|abbrechen|pausieren|deaktivieren|aktivieren)\W*$",
    re.IGNORECASE,
)
# "Wenn ich Filmabend sage, mach die Rollos runter" ("... meine ich ..." erklärt einen Begriff)
_WHEN_I_SAY = re.compile(
    r"^\W*(?:(?:cat|bitte)\W+)*(?:immer\s+)?wenn\s+ich\s+(?:zu\s+dir\s+)?(?P<phrase>.{2,80}?)\s+sage?\b"
    r"[\s,:]*(?:dann\s+|sollst\s+du\s+|soll\s+)*(?P<wish>.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CALLED = re.compile(
    r"\b(?:namens|mit\s+(?:dem\s+)?namen|der|die|das)?\s*(?:namens|namen|hei(?:ß|ss)t|"
    r"nenn(?:e|en)?\s+(?:ihn|sie|es))\s+[„\"'‚]?(?P<name>[\wäöüß-]+(?:\s+[\wäöüß-]+)?)",
    re.IGNORECASE,
)
_LIST = re.compile(
    rf"\b(?:welche|was\s+f(?:ü|ue)r|zeig\w*|nenn\w*|liste)\b[^.!?]{{0,25}}\b{_NOUN}\b",
    re.IGNORECASE,
)
_HAS_NOUN = re.compile(rf"\b{_NOUN}\b", re.IGNORECASE)
_QUOTES = "„“”\"'‚‘’«»` "

Verb = Literal["run", "stop", "delete", "pause", "resume", "explain", "change", "retry"]
_VERBS: tuple[tuple[Verb, re.Pattern[str]], ...] = (
    ("retry", re.compile(r"\b(?:noch\s*mal|nochmal|erneut|fertig)\b.*|\bversuch\w*", re.I)),
    ("stop", re.compile(r"\b(?:stopp?\w*|beende\w*|brich|abbrechen|h(?:ö|oe)r\s+auf)\b", re.I)),
    ("delete", re.compile(r"\b(?:l(?:ö|oe)sch\w*|entfern\w*|vergiss)\b", re.I)),
    ("pause", re.compile(r"\b(?:pausier\w*|deaktivier\w*|schalt\w*\b.*\b(?:aus|ab))\b", re.I)),
    ("resume", re.compile(r"\b(?:aktivier\w*|reaktivier\w*|schalt\w*\b.*\b(?:ein|an))\b", re.I)),
    ("change", re.compile(r"\b(?:(?:ä|ae)nder|bearbeit|erg(?:ä|ae)nz|erweiter)\w*", re.I)),
    ("run", re.compile(r"\b(?:starte?n?|f(?:ü|ue)hre?|ausf(?:ü|ue)hren|spiel\w*|mach)\b", re.I)),
    ("explain", re.compile(r"\b(?:was\s+(?:macht|tut|kann)|erkl(?:ä|ae)r|beschreib)", re.I)),
)  # fmt: skip


@dataclass(frozen=True)
class Creation:
    wish: str
    phrase: str = ""  # ausdrücklich genannter Startsatz
    name: str = ""
    change: str = ""  # bei einer Änderung nur deren Text
    empty: bool = False  # nur "Erstelle einen Skill", ohne zu sagen, was er tun soll


def parse_creation(text: str) -> Creation | None:
    """Der Nutzer wünscht sich einen neuen Skill."""
    when = _WHEN_I_SAY.match(text)
    if when:
        phrase, wish = when.group("phrase").strip(_QUOTES + ","), when.group("wish").strip()
        if re.match(r"meine?\b", wish, re.IGNORECASE):
            return None  # Begriff erklären: intents/teach.py
        if len(tokenize(wish)) >= 2:
            return Creation(text, phrase, phrase)
    found = _CREATE.search(text)
    if (
        not found
        or _CODE.search(text)
        or _MANAGE.search(text)
        or re.match(r"\W*(?:wie|warum|wann|wer)\b", text, re.I)
    ):
        return None
    if re.search(r"\b(?:nicht|kein\w*)\b", found.group(0), re.IGNORECASE):
        return None
    inner = re.search(r"\bwenn\s+ich\s+(.{2,60}?)\s+sage?\b", text, re.IGNORECASE)
    called = _CALLED.search(text)
    phrase = inner.group(1).strip(_QUOTES + ",") if inner else ""
    name = called.group("name").strip(_QUOTES) if called else ""
    rest = [t for t in tokenize(text[: found.start()] + " " + text[found.end() :])]
    said = [t for t in rest if t not in FILLERS and t not in tokenize(name) and t != "namens"]
    return Creation(text, phrase, name, empty=len(said) < 2)


def wants_list(text: str) -> bool:
    return bool(_LIST.search(text)) and not _CREATE.search(text)


def _words(text: str) -> str:
    return " ".join(t for t in tokenize(SLOT.sub(" ", text)) if t not in FILLERS)


def named(text: str, skills: list[Skill]) -> list[Skill]:
    """Skills, deren Name oder Startsatz im Text vorkommt (der längste Name gewinnt), sonst die
    eindeutig ähnlichste Schreibweise (die Spracherkennung verhört sich)."""
    said = f" {_words(text)} "
    hits = [
        (len(key), s)
        for s in skills
        for key in {_words(n) for n in (s.name, *s.phrases)}
        if key and f" {key} " in said
    ]
    if hits:
        longest = max(length for length, _ in hits)
        return list({s.id: s for length, s in hits if length == longest}.values())
    scored = sorted(
        ((fuzz.partial_ratio(_words(s.name), said), s) for s in skills if len(_words(s.name)) >= 5),
        key=lambda x: -x[0],
    )
    if scored and scored[0][0] >= 82 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 8):
        return [scored[0][1]]
    return []


def parse_command(text: str) -> Verb | None:
    """Ein Befehl zu einem Skill: nur, wenn das Wort Skill (Routine, Skript ...) fällt."""
    if not _HAS_NOUN.search(text):
        return None
    if re.search(r"\b(?:nicht|kein\w*)\b", text, re.IGNORECASE):
        return None
    for verb, pattern in _VERBS:
        if pattern.search(text):
            return verb
    return "explain" if is_question(text) else None


def change_text(text: str) -> str:
    """ "Ändere den Skill Filmabend, das Licht auf 10 Prozent" -> der Text der Änderung."""
    parts = re.split(r"[,:]\s*|\bso\s+dass\b|\bsodass\b", text, maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


_START = frozenset("starte start starten startet spiele spiel".split())


def match_start(text: str, skills: list[Skill]) -> tuple[Skill, dict[str, str]] | None:
    """Passt der ganze Satz auf einen Startsatz? Nur Füllwörter dürfen abweichen, nie der Sinn."""
    said = [t for t in tokenize(text) if t not in FILLERS]
    if not said:
        return None
    bare = [t for t in said if t not in _START]
    if "fuehre" in bare and "aus" in bare:
        bare = [t for t in bare if t not in ("fuehre", "aus")]
    for skill in skills:
        for phrase in skill.phrases:
            if not SLOT.search(phrase) and _words(phrase) == " ".join(said):
                return skill, {}
        if len(bare) < len(said) and " ".join(bare) in {
            _words(n) for n in (skill.name, *skill.phrases) if not SLOT.search(n)
        }:
            return skill, {}
    for skill in skills:
        for phrase in skill.phrases:
            if SLOT.search(phrase) and (value := _slot(phrase, text)) is not None:
                return skill, value
    return None


def _slot(phrase: str, text: str) -> dict[str, str] | None:
    """ "Trinkgeld für {zahl} Euro" gegen den gesprochenen Satz."""
    found = SLOT.search(phrase)
    assert found is not None
    name = found.group(1)

    def side(part: str) -> str:
        words = re.findall(r"\w+", part)
        return r"[\s,.:]+".join(re.escape(w) for w in words)

    before, after = side(phrase[: found.start()]), side(phrase[found.end() :])
    value = r"(?P<v>\d+(?:[.,]\d+)?|\w+)" if name == "zahl" else r"(?P<v>.+?)"
    pattern = r"^\W*(?:(?:hey|cat|bitte|ok|okay)\W+)*"
    pattern += (before + r"[\s,.:]+" if before else "") + value
    pattern += (r"[\s,.:]*" + after if after else "") + r"(?:\W+bitte)?\W*$"
    match = re.match(pattern, text, re.IGNORECASE)
    if match is None:
        return None
    said = match.group("v").strip()
    if name == "text":
        return {"text": said[:500]}
    number = parse_number(fold(said))
    return None if number is None else {"zahl": f"{number:g}"}


# --- Antwort auf "Soll ich den Skill so speichern?" --------------------------------------------

_YES = frozenset(
    "ja jap jo jawohl klar gerne gern okay ok passt genau richtig stimmt super".split()
)
_YES_VERBS = ("speicher", "sicher")
_NO = frozenset("nein nee noe abbrechen verwerfen verwirf vergiss abbruch lass".split())
_CHANGE = re.compile(
    r"^\W*(?:nein|nee|ja|okay|ok|fast)?\W*(?:aber|sondern|lieber|statt|ohne|noch|auch|au(?:ß|ss)erdem|"
    r"und|nur|(?:ä|ae)nder\w*|f(?:ü|ue)g\w*|nimm|nenn\w*|nicht|zus(?:ä|ae)tzlich|das\s+(?:soll|ist)|"
    r"er\s+soll|es\s+soll|der\s+(?:satz|name)|die|den|das|der)\b",
    re.IGNORECASE,
)


def parse_answer(text: str) -> Literal["yes", "no", "change"] | None:
    """Ja, Nein oder eine Änderung. Alles andere ist eine neue Anfrage (None)."""
    tokens = tokenize(text)
    if not tokens or text.rstrip().endswith("?"):
        return None
    short = len(tokens) <= 5
    yes = tokens[0] in _YES or tokens[0].startswith(_YES_VERBS)
    no = tokens[0] in _NO
    if no and len(tokens) <= 3:
        return "no"
    if yes and short and not set(tokens) & {"aber", "nicht", "statt", "ohne", "nur", "lieber"}:
        rest = [t for t in tokens[1:] if t not in _YES and not t.startswith(_YES_VERBS)]
        allowed = FILLERS | {"so", "ist", "gut", "mach", "ihn", "skill", "ab"}
        return "yes" if set(rest) <= allowed else "change"
    if no or yes or _CHANGE.match(text):
        return "change"
    return None
