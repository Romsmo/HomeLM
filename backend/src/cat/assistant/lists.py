"""Einkaufsliste, Aufgabenliste und beliebige weitere Listen."""

import re
from typing import Any

from cat.assistant.store import JsonStore
from cat.assistant.words import count, flat, join, tidy

SHOPPING, TASKS = "Einkaufsliste", "Aufgabenliste"
MAX_ITEMS, MAX_LISTS, MAX_TEXT = 300, 40, 120

_NAME = (
    r"(?P<list>einkaufs?\s?-?\s?liste|einkaufszettel|einkaufsliste|"
    r"(?:to\s?-?\s?do|aufgaben)s?\s?-?\s?liste|liste\s+(?!hinzu|an|ein|auf|vor|leer|runter|raus|weg|setzen|schreiben|packen|tun|nehmen|streichen|loschen|drauf|dazu|bitte|noch)[\w-]+|"
    r"[a-z][\w-]*liste)"
)
_THE = r"(?:(?:die|der|das|den|dem|meine[rnm]?|unsere[rnm]?|eine[rnm]?)\s+)?"
_TO = rf"(?:auf|zu|zur|in|an)\s+{_THE}{_NAME}"
_FROM = rf"(?:von|aus|auf|in)\s+{_THE}{_NAME}"
_VERB_ADD = (
    r"(?:setze?|schreibe?|pack|packe|fuge?|fug|tu|tue|nimm|notiere?|mach|mache|stelle?|leg|lege)"
)
_VERB_DEL = r"(?:streiche?|losche?|losch|entferne?|nimm|hake?|hak|mach|mache|tu)"

_ADD = (
    re.compile(rf"^{_VERB_ADD}\s+(?P<items>.+?)\s+(?:mit\s+)?{_TO}(?:\s+(?:hinzu|drauf|dazu))?$"),
    re.compile(rf"^{_VERB_ADD}\s+{_TO}\s*[:,]?\s*(?P<items>.+?)(?:\s+(?:hinzu|drauf|dazu))?$"),
    re.compile(rf"^{_TO}\s*[:,]\s*(?P<items>.+)$"),
    re.compile(
        rf"^(?P<items>.+?)\s+{_TO}(?:\s+(?:hinzu|drauf|dazu|setzen|schreiben|hinzufugen|packen|tun))?$"
    ),
)
_REMOVE = (
    re.compile(
        # "Tu Bananen auf die Liste" trägt ein, erst "runter" oder "weg" macht daraus ein Streichen
        r"^(?!(?:tu|mach|mache|nimm)\b.*\b(?:auf|in)\b(?!.*\b(?:runter|weg|raus|ab)$))"
        rf"{_VERB_DEL}\s+(?P<items>.+?)\s+{_FROM}(?:\s+(?:runter|weg|raus|ab|streichen|loschen))?$"
    ),
    re.compile(
        rf"^(?P<items>.+?)\s+(?:von|aus)\s+{_THE}{_NAME}\s+(?:streichen|loschen|entfernen|nehmen)$"
    ),
)
_READ = (
    re.compile(
        rf"^(?:was|wie viel|wieviel)\s+(?:steht|stehen|ist|sind|habe ich|haben wir)\s+"
        rf"(?:(?:alles|noch|so|denn|gerade)\s+)*{_FROM}(?:\s+drauf)?$"
    ),
    re.compile(
        rf"^(?:lies|lese|zeige?|nenne?|sage?)\s+(?:(?:mir|uns|bitte|mal)\s+)*{_THE}{_NAME}"
        r"(?:\s+(?:vor|an))?$"
    ),
    re.compile(rf"^{_THE}{_NAME}\s+(?:vorlesen|anzeigen|zeigen)$"),
    re.compile(
        r"^was\s+(?:muss|mussen|soll|sollen)\s+(?:ich|wir)\s+(?:noch\s+|alles\s+)*einkaufen$"
    ),
)
_CLEAR = (
    re.compile(
        rf"^(?:leere?|losche?|losch|mach|entferne?)\s+{_THE}{_NAME}(?:\s+(?:leer|komplett))?$"
    ),
    re.compile(rf"^{_THE}{_NAME}\s+(?:leeren|loschen|leer machen)$"),
    re.compile(rf"^(?:losche?|losch|entferne?|streiche?)\s+(?:alles|alle eintrage)\s+{_FROM}$"),
)
_HAS = re.compile(
    rf"^(?:ist|sind|steht|stehen|habe ich|haben wir)\s+(?P<items>.+?)\s+{_FROM}(?:\s+drauf)?$"
)
_WHICH = re.compile(r"^(?:welche|was fur)\s+listen\s+(?:habe ich|haben wir|gibt es|kennst du).*$")
_SPLIT = re.compile(r"\s*(?:,\s*und\s+|,|\bund\b|;)\s*", re.IGNORECASE)
_ARTICLE = re.compile(
    r"^(?:bitte|noch|mal|auch|die|das|den|der|dem|ein|eine|einen|etwas|ein paar)\s+", re.IGNORECASE
)
_NOT_A_COMMAND = re.compile(
    r"^(?:was|wer|wie|warum|wieso|wo|wann|welche[rs]?|ist|sind|kommt|gibt|habe?n?|hast)\b"
)


def canonical(name: str) -> str:
    plain = flat(name).replace("-", "").replace(" ", "")
    if plain.startswith("einkauf"):
        return SHOPPING
    if plain.startswith(("todo", "aufgabe")):
        return TASKS
    name = " ".join(name.split()).removeprefix("Liste ").removeprefix("liste ")
    return name[:1].upper() + name[1:]


def split_items(text: str) -> list[str]:
    out: list[str] = []
    for part in _SPLIT.split(text):
        item = tidy(part)
        while lead := _ARTICLE.match(item):
            item = item[lead.end() :]
        if item:
            out.append((item[:1].upper() + item[1:])[:MAX_TEXT])
    return out


def _the(name: str) -> str:
    return f"der {name}" if name.lower().endswith("liste") else f"der Liste „{name}“"


class Lists:
    """`pending_clear` wird vom Dienst nach einem Ja ausgeführt."""

    def __init__(self, store: JsonStore) -> None:
        self._store = store
        self.lists: dict[str, list[str]] = {}
        for name, items in (store.load().get("lists") or {}).items():
            if isinstance(items, list):
                self.lists[str(name)] = [str(i) for i in items]

    async def save(self) -> None:
        await self._store.save({"lists": self.lists})

    def _find(self, name: str) -> str | None:
        return next((n for n in self.lists if flat(n) == flat(name)), None)

    async def handle(self, text: str) -> tuple[str, str | None] | None:
        """(Antwort, zu leerende Liste) oder None. `text` ohne Anrede und Satzzeichen."""
        plain = flat(text)
        if "liste" not in plain and "einkaufen" not in plain and "zettel" not in plain:
            return None
        if _WHICH.match(plain):
            return self._overview(), None
        for pattern in _READ:
            if found := pattern.match(plain):
                name = SHOPPING if "list" not in pattern.groupindex else self._name(text, found)
                return self._read(name), None
        for pattern in _CLEAR:
            if found := pattern.match(plain):
                return self._ask_clear(self._name(text, found))
        if found := _HAS.match(plain):
            return self._has(self._name(text, found), self._items(text, found)), None
        for pattern in _REMOVE:
            if found := pattern.match(plain):
                return await self._remove(self._name(text, found), self._items(text, found)), None
        if _NOT_A_COMMAND.match(plain):
            return None
        for pattern in _ADD:
            if found := pattern.match(plain):
                return await self.add(self._name(text, found), self._items(text, found)), None
        return None

    @staticmethod
    def _name(text: str, found: re.Match[str]) -> str:
        return canonical(text[found.start("list") : found.end("list")])

    @staticmethod
    def _items(text: str, found: re.Match[str]) -> list[str]:
        return split_items(text[found.start("items") : found.end("items")])

    async def add(self, name: str, items: list[str]) -> str:
        if not items:
            return "Was soll auf die Liste?"
        known = self._find(name)
        if known is None and len(self.lists) >= MAX_LISTS:
            return "Es gibt schon zu viele Listen. Lösch bitte erst eine."
        rows = self.lists.setdefault(known or name, [])
        have = {flat(i) for i in rows}
        fresh = [i for i in dict.fromkeys(items) if flat(i) not in have]
        if len(rows) + len(fresh) > MAX_ITEMS:
            return "Die Liste ist voll. Lösch bitte erst etwas."
        rows += fresh
        await self.save()
        if not fresh:
            verb = "steht" if len(items) == 1 else "stehen"
            return f"{join(items)} {verb} schon auf {_the(known or name)}."
        verb = "steht" if len(fresh) == 1 else "stehen"
        new = (
            " Die Liste habe ich neu angelegt."
            if known is None and name not in (SHOPPING, TASKS)
            else ""
        )
        return f"Okay, {join(fresh)} {verb} auf {_the(known or name)}.{new}"

    def _read(self, name: str) -> str:
        known = self._find(name)
        rows = self.lists.get(known or "", [])
        if known is None and name not in (SHOPPING, TASKS):
            return f"Eine Liste „{name}“ gibt es nicht. {self._overview()}"
        if not rows:
            return f"Auf {_the(known or name)} steht nichts."
        verb = "steht" if len(rows) == 1 else "stehen"
        return f"Auf {_the(known or name)} {verb}: {join(rows)}."

    def _overview(self) -> str:
        used = [
            f"{n} mit {count(len(i), 'einem Eintrag', 'Einträgen')}"
            for n, i in self.lists.items()
            if i
        ]
        return f"Du hast diese Listen: {join(used)}." if used else "Alle Listen sind leer."

    def _has(self, name: str, items: list[str]) -> str:
        rows = self.lists.get(self._find(name) or "", [])
        hits = [r for i in items for r in self._matches(rows, i)]
        if hits:
            return f"Ja, {join(hits)} {'steht' if len(hits) == 1 else 'stehen'} drauf."
        return f"Nein, {join(items)} {'steht' if len(items) == 1 else 'stehen'} nicht drauf."

    @staticmethod
    def _matches(rows: list[str], wanted: str) -> list[str]:
        """Genau gleich, sonst als ganzes Wort enthalten ("Milch" findet "2 Liter Milch")."""
        same = [r for r in rows if flat(r) == flat(wanted)]
        return same or [r for r in rows if re.search(rf"\b{re.escape(flat(wanted))}\b", flat(r))]

    async def _remove(self, name: str, items: list[str]) -> str:
        rows = self.lists.get(self._find(name) or "", [])
        gone: list[str] = []
        missing: list[str] = []
        for item in items:
            hits = self._matches(rows, item)
            if len(hits) > 1:
                return f"Was genau: {join(hits, 'oder')}? Sag es bitte mit dem ganzen Namen."
            if hits:
                rows.remove(hits[0])
                gone.append(hits[0])
            else:
                missing.append(item)
        if gone:
            await self.save()
        lost = (
            f"{join(missing)} {'steht' if len(missing) == 1 else 'stehen'} nicht auf {_the(name)}."
        )
        if not gone:
            return lost
        return f"Okay, {join(gone)} ist gestrichen." + (f" {lost}" if missing else "")

    def _ask_clear(self, name: str) -> tuple[str, str | None]:
        known = self._find(name)
        rows = self.lists.get(known or "", [])
        if known is None or not rows:
            return f"Auf {_the(name)} steht nichts.", None
        amount = count(len(rows), "den einen Eintrag", "Einträge")
        amount = amount if len(rows) == 1 else f"alle {amount}"
        return f"Soll ich wirklich {amount} von {_the(known)} löschen?", known

    async def clear(self, name: str) -> str:
        if name in (SHOPPING, TASKS):
            self.lists[name] = []
        else:
            self.lists.pop(name, None)
        await self.save()
        return f"Okay, {'die' if name.lower().endswith('liste') else 'die Liste'} {name} ist leer."

    async def drop(self, name: str, item: str) -> bool:
        """Aus der Oberfläche: genau diesen Eintrag entfernen."""
        rows = self.lists.get(name, [])
        if item not in rows:
            return False
        rows.remove(item)
        if not rows and name not in (SHOPPING, TASKS):
            del self.lists[name]
        await self.save()
        return True

    def listing(self) -> list[dict[str, Any]]:
        return [{"name": n, "items": list(i)} for n, i in self.lists.items() if i]
