"""Wissensfragen aus Wikipedia und Wikidata. Das ist schneller als das lokale Modell und erfindet
nichts. Findet sich nichts Passendes, kommt None zurück, dann ist das Modell dran."""

import re
from datetime import date
from typing import Any

from cat.assistant import timeparse as tp
from cat.assistant.words import flat, german
from cat.web.fetch import Fetcher

WIKI_URL = "https://de.wikipedia.org/w/api.php"
DATA_URL = "https://www.wikidata.org/w/api.php"
KEEP_S = 6 * 3600.0
MAX_SPOKEN = 340
MAX_ENTITIES = 3

# --- Wikipedia ---

_PARENS = re.compile(r"\s*\([^()]*\)|\s*\[[^\[\]]*\]")
# Kein Satzende nach "14.", "z. B.", "Dr.", "v. Chr."
_ABBREVIATION = re.compile(
    r"(?:\b\d{1,2}|\b\w|\b(?:bzw|ca|Dr|Prof|St|Nr|Chr|usw|etc|geb|gest|engl|lat|vgl|Jh|Mio|Mrd|evtl|sog))\.$"
)
_SMALL = frozenset(
    "der die das den dem des ein eine einen einem einer von vom zu und in im am the of".split()
)


def shorten(text: str, limit: int = MAX_SPOKEN) -> str:
    """Die ersten ein bis zwei Sätze einer Einleitung, ohne Klammern, zum Vorlesen."""
    text = " ".join(text.split("\n\n")[0].split())
    for _ in range(4):  # verschachtelte Klammern von innen nach außen
        text = _PARENS.sub("", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    sentences: list[str] = []
    start = 0
    for found in re.finditer(r"[.!?](?=\s+[A-ZÄÖÜ0-9„]|$)", text):
        if found.end() < len(text) and _ABBREVIATION.search(text[start : found.end()]):
            continue
        sentences.append(text[start : found.end()].strip())
        start = found.end()
    if not sentences:
        return text[:limit]
    out = sentences[0]
    if len(sentences) > 1 and len(out) + len(sentences[1]) < limit:
        out += f" {sentences[1]}"
    return out


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", flat(text))) - _SMALL


def _pages(data: Any) -> list[dict[str, Any]]:
    query = data.get("query") if isinstance(data, dict) else None
    pages = query.get("pages") if isinstance(query, dict) else None
    return pages if isinstance(pages, list) else []


async def lookup(fetch: Fetcher, term: str) -> tuple[str, str] | None:
    """(Titel, Kurzfassung) des passenden Artikels. Wirft WebError."""
    wanted = _words(term)
    if not wanted:
        return None
    params = {
        "action": "query", "format": "json", "formatversion": 2, "redirects": 1,
        "generator": "search", "gsrsearch": term, "gsrlimit": 4, "gsrnamespace": 0,
        "prop": "extracts|pageprops", "exintro": 1, "explaintext": 1, "exlimit": 4,
        "ppprop": "disambiguation",
    }  # fmt: skip
    pages = _pages(await fetch.json(WIKI_URL, params, KEEP_S, lambda d: bool(_pages(d))))
    if not pages:  # Die Suche liefert ab und zu grundlos nichts, beim zweiten Mal dann doch.
        pages = _pages(await fetch.json(WIKI_URL, params, KEEP_S, lambda d: bool(_pages(d))))
    good: list[tuple[int, int, str, str]] = []
    for page in pages:
        title, text = str(page.get("title") or ""), str(page.get("extract") or "")
        if not text or "disambiguation" in (page.get("pageprops") or {}):
            continue
        # Der Begriff muss im Titel stehen, sonst antwortet Cat an der Frage vorbei.
        plain = re.sub(r"\s*\(.*\)$", "", title)
        rest = _words(plain) - wanted
        if not wanted <= _words(plain) and not wanted <= _words(text[:120]):
            continue
        good.append((0 if wanted <= _words(plain) else 1, len(rest), title, text))
    if not good:
        return None
    # Der genaueste Titel zuerst, bei Gleichstand die Reihenfolge der Suche ("index").
    order = {str(p.get("title")): int(p.get("index") or 99) for p in pages}
    _, _, title, text = min(good, key=lambda g: (g[0], g[1], order.get(g[2], 99)))
    return title, shorten(text)


# --- Wikidata ---

_METRES = {"Q11573": 1.0, "Q174728": 0.01, "Q828224": 1000.0, "Q3710": 0.3048}
_AREA = {"Q712226": 1.0, "Q25343": 1e-6, "Q35852": 0.01}

_X = r"(?P<x>[^,?]{2,50})"
FACTS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), kind)
    for pattern, kind in (
        (rf"^wie alt (?:ist|war|wurde|wird) {_X}$", "age"),
        (rf"^wann (?:ist|wurde|war) {_X} geboren(?: worden)?$", "born"),
        (rf"^wann hat {_X} geburtstag$", "born"),
        (rf"^wo (?:ist|wurde) {_X} geboren(?: worden)?$", "birthplace"),
        (rf"^wann (?:ist|starb) {_X}(?: gestorben)?$", "died"),
        (rf"^wie hoch ist {_X}$", "height"),
        (rf"^wie gros (?:ist|war) {_X}$", "size"),
        (rf"^wie lang ist {_X}$", "length"),
        (rf"^wie viele (?:einwohner|menschen) (?:hat|leben in|wohnen in|gibt es in) {_X}$", "people"),
        (rf"^(?:was|wie) (?:ist|heist|lautet) die hauptstadt (?:von|der|des) {_X}$", "capital"),
        (rf"^(?:die )?hauptstadt (?:von|der|des) {_X}$", "capital"),
    )
)  # fmt: skip


def asks_fact(plain: str) -> tuple[str, int, int] | None:
    """(Art, Anfang, Ende) des Namens in einem geglätteten Satz."""
    for pattern, kind in FACTS:
        if found := pattern.match(plain):
            if kind == "died" and not re.search(r"\bstarb\b|\bgestorben$", plain):
                continue
            return kind, found.start("x"), found.end("x")
    return None


def _best(claims: Any) -> dict[str, Any] | None:
    """Die gültige Angabe: bevorzugter Rang, sonst die mit dem jüngsten Stand."""
    rows = [c for c in claims if isinstance(c, dict) and c.get("rank") != "deprecated"]
    rows = [c for c in rows if (c.get("mainsnak") or {}).get("datavalue")]
    rows = [c for c in rows if c["rank"] == "preferred"] or rows

    def as_of(claim: dict[str, Any]) -> str:
        try:
            return str(claim["qualifiers"]["P585"][0]["datavalue"]["value"]["time"])
        except (KeyError, IndexError, TypeError):
            return ""

    # max nimmt bei Gleichstand die erste Zeile
    return max(rows, key=as_of)["mainsnak"]["datavalue"]["value"] if rows else None


class Facts:
    def __init__(self, fetch: Fetcher) -> None:
        self._fetch = fetch

    async def _entities(self, name: str) -> list[tuple[str, str]]:
        """Die besten Treffer mit demselben Namen: "Rhein" ist zuerst ein Familienname."""
        params = {"action": "wbsearchentities", "search": name, "language": "de", "uselang": "de",
                  "type": "item", "limit": 5, "format": "json"}  # fmt: skip
        data = await self._fetch.json(DATA_URL, params, ttl_s=KEEP_S)
        rows = data.get("search") if isinstance(data, dict) else None
        found = [(str(r["id"]), str(r.get("label") or name)) for r in rows or []]
        return [e for e in found if flat(e[1]) == flat(found[0][1])][:MAX_ENTITIES]

    async def _claim(self, entity: str, prop: str) -> Any:
        params = {"action": "wbgetclaims", "entity": entity, "property": prop, "format": "json"}
        data = await self._fetch.json(DATA_URL, params, ttl_s=KEEP_S)
        return _best((data.get("claims") or {}).get(prop) or [])

    async def _label(self, entity: str) -> str:
        params = {"action": "wbgetentities", "ids": entity, "props": "labels", "languages": "de",
                  "format": "json"}  # fmt: skip
        data = await self._fetch.json(DATA_URL, params, ttl_s=KEEP_S)
        return str(data["entities"][entity]["labels"]["de"]["value"])

    async def _amount(self, entity: str, prop: str, units: dict[str, float]) -> float | None:
        value = await self._claim(entity, prop)
        if not value:
            return None
        factor = units.get(str(value.get("unit", "")).rsplit("/", 1)[-1])
        return None if factor is None else float(value["amount"]) * factor

    async def answer(self, kind: str, name: str, today: date) -> str | None:
        """Wirft WebError. None, wenn Wikidata dazu nichts Eindeutiges weiß."""
        for entity, label in await self._entities(name):
            try:
                if reply := await self._answer(kind, entity, label, today):
                    return reply
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                continue
        return None

    async def _answer(self, kind: str, entity: str, label: str, today: date) -> str | None:
        if kind in ("age", "born", "died"):
            return await self._life(kind, entity, label, today)
        if kind in ("capital", "birthplace"):
            value = await self._claim(entity, "P36" if kind == "capital" else "P19")
            if not value:
                return None
            place = await self._label(str(value["id"]))
            if kind == "capital":
                return f"Die Hauptstadt von {label} ist {place}."
            return f"{label} wurde in {place} geboren."
        if kind == "people":
            value = await self._claim(entity, "P1082")
            return f"{label} hat {say_many(float(value['amount']))} Einwohner." if value else None
        if kind == "length":
            metres = await self._amount(entity, "P2043", _METRES)
            return f"{label} ist {say_metres(metres)} lang." if metres else None
        if kind == "size" and (area := await self._amount(entity, "P2046", _AREA)):
            return f"{label} ist {say_many(area) if area >= 1000 else german(area, 1)} Quadratkilometer groß."
        metres = await self._amount(entity, "P2048", _METRES)
        if metres is None and kind == "height":
            metres = await self._amount(entity, "P2044", _METRES)
        if not metres:
            return None
        return f"{label} ist {say_metres(metres)} {'groß' if kind == 'size' else 'hoch'}."

    async def _life(self, kind: str, entity: str, label: str, today: date) -> str | None:
        born = _day(await self._claim(entity, "P569"))
        died = _day(await self._claim(entity, "P570"))
        if kind == "born":
            return f"{label} wurde {born[1]} geboren." if born else None
        if kind == "died":
            if died:
                return f"{label} ist {died[1]} gestorben."
            return f"Von einem Tod von {label} weiß ich nichts." if born else None
        if born is None or born[0] is None:
            return None
        end = died[0] if died else today
        if end is None:
            return None
        years = end.year - born[0].year - ((end.month, end.day) < (born[0].month, born[0].day))
        if died:
            return f"{label} wurde {years} Jahre alt und ist {died[1]} gestorben."
        return f"{label} ist {years} Jahre alt, geboren {born[1]}."


def _day(value: Any) -> tuple[date | None, str] | None:
    """(Tag, gesprochen). Bei ungenauen Angaben nur das Jahr, ohne Tag."""
    if not value:
        return None
    found = re.match(r"^\+(\d{4})-(\d\d)-(\d\d)T", str(value["time"]))
    if found is None:
        return None
    year, month, day = map(int, found.groups())
    if int(value.get("precision", 0)) < 11:
        return None, f"im Jahr {year}"
    return date(year, month, day), f"am {day}. {tp.MONTH_NAMES[month - 1]} {year}"


def say_many(value: float) -> str:
    """83 456 000 -> "rund 83,5 Millionen"."""
    if value >= 1e9:
        return f"rund {german(value / 1e9, 1)} Milliarden"
    if value >= 1e6:
        amount = german(value / 1e6, 1)
        return "rund eine Million" if amount == "1" else f"rund {amount} Millionen"
    if value >= 10_000:
        return f"rund {round(value / 1000)}.000"
    return f"{value:.0f}"


def say_metres(value: float) -> str:
    if value >= 10_000:
        return f"rund {german(value / 1000, 0)} Kilometer"
    return f"{german(value, 2 if value < 10 else 0)} Meter"
