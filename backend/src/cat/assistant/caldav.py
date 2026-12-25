"""Termine aus einem CalDAV-Kalender (z. B. Nextcloud) lesen und auf Wunsch eintragen.

Ab Werk aus: Ohne `CAT_CALDAV_URL`, Benutzer und App-Passwort passiert nichts. Wiederholungen löst
der Server auf (`expand`, RFC 4791 Abschnitt 9.6.5), Cat rechnet sie nicht selbst aus.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from urllib.parse import urljoin
from xml.etree import ElementTree
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from cat.assistant import timeparse as tp
from cat.assistant.words import flat, tidy

_DAV = "{DAV:}"
_CAL = "{urn:ietf:params:xml:ns:caldav}"
STAMP = "%Y%m%dT%H%M%SZ"

_FIND = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><d:resourcetype/><c:supported-calendar-component-set/></d:prop></d:propfind>"""
_QUERY = """<?xml version="1.0"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:prop><c:calendar-data><c:expand start="{a}" end="{b}"/></c:calendar-data></d:prop>
<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
<c:time-range start="{a}" end="{b}"/></c:comp-filter></c:comp-filter></c:filter>
</c:calendar-query>"""


class CalendarError(RuntimeError):
    """Text ist für den Nutzer gedacht."""


@dataclass(frozen=True)
class Event:
    start: datetime
    title: str
    all_day: bool
    end: datetime | None = None
    url: str = field(default="", compare=False)  # derselbe Termin in zwei Kalendern zählt einmal


def unfold(raw: str) -> list[str]:
    return re.sub(r"\r?\n[ \t]", "", raw).splitlines()


def fold(lines: list[str]) -> str:
    """Zeilen für den Server: höchstens 75 Byte, Fortsetzung mit Leerzeichen (RFC 5545, 3.1)."""
    out: list[str] = []
    for line in lines:
        row = ""
        for char in line:
            if len((row + char).encode()) > 75:
                out.append(row)
                row = " "
            row += char
        out.append(row)
    return "\r\n".join([*out, ""])


def _text(value: str) -> str:
    return re.sub(r"\\([\\;,nN])", lambda m: " " if m[1] in "nN" else m[1], value).strip()


def _moment(params: str, value: str, zone: tzinfo) -> tuple[datetime, bool]:
    if "VALUE=DATE" in params.upper() and "DATE-TIME" not in params.upper() or len(value) == 8:
        day = datetime.strptime(value[:8], "%Y%m%d")
        return day.replace(tzinfo=zone), True
    if value.endswith("Z"):
        return datetime.strptime(value, STAMP).replace(tzinfo=UTC).astimezone(zone), False
    own = zone
    if found := re.search(r'TZID="?([^";:]+)', params):
        try:
            own = ZoneInfo(found[1])
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=own).astimezone(zone), False


def parse_events(raw: str, zone: tzinfo, url: str = "") -> list[Event]:
    events: list[Event] = []
    fields: dict[str, tuple[str, str]] | None = None
    depth = 0  # VALARM in einem Termin hat eigene Felder
    for line in unfold(raw):
        head, _, value = line.partition(":")
        name, _, params = head.partition(";")
        name = name.upper()
        if name == "BEGIN" and value.upper() == "VEVENT":
            fields, depth = {}, 0
        elif fields is None:
            continue
        elif name == "BEGIN":
            depth += 1
        elif name == "END" and value.upper() != "VEVENT":
            depth -= 1
        elif name == "END":
            if "DTSTART" in fields and fields.get("STATUS", ("", ""))[1].upper() != "CANCELLED":
                try:
                    start, all_day = _moment(*fields["DTSTART"], zone)
                    end = _moment(*fields["DTEND"], zone)[0] if "DTEND" in fields else None
                except ValueError:
                    fields = None
                    continue
                title = _text(fields.get("SUMMARY", ("", ""))[1]) or "Termin ohne Titel"
                events.append(Event(start, title, all_day, end, url))
            fields = None
        elif depth == 0:
            fields.setdefault(name, (params, value))
    return events


def _escape(text: str) -> str:
    return re.sub(r"([\\;,])", r"\\\1", " ".join(text.split()))


class Calendar:
    def __init__(
        self, url: str, user: str, password: str, zone: tzinfo, client: httpx.AsyncClient,
        write: bool = False, target: str = "", found: list[str] | None = None,
    ) -> None:  # fmt: skip
        self._url = url.rstrip("/") + "/"
        self._auth = httpx.BasicAuth(user, password)
        self._zone = zone
        self._client = client
        self.writable = write
        self._target = target
        self._found = list(found or [])  # sonst fragt Cat den Server nach den Kalendern

    async def _call(self, method: str, url: str, body: str, **headers: str) -> httpx.Response:
        kind = {"Content-Type": "application/xml; charset=utf-8"} | headers
        try:
            resp = await self._client.request(
                method, url, content=body.encode(), headers=kind, auth=self._auth
            )
        except httpx.HTTPError as exc:
            raise CalendarError("Der Kalender ist gerade nicht erreichbar.") from exc
        if resp.status_code in (401, 403):
            raise CalendarError(
                "In diesen Kalender darf ich nicht schreiben."
                if resp.status_code == 403 and method in ("PUT", "DELETE")
                else "Der Kalender hat meine Anmeldung abgelehnt."
            )
        if resp.status_code == 412:
            raise CalendarError("Der Termin wurde gerade woanders geändert. Frag mich noch mal.")
        if resp.status_code >= 400:
            raise CalendarError("Der Kalender hat die Anfrage abgelehnt.")
        return resp

    @staticmethod
    def _tree(resp: httpx.Response) -> ElementTree.Element:
        try:
            return ElementTree.fromstring(resp.content)
        except ElementTree.ParseError as exc:
            raise CalendarError("Der Kalender hat unverständlich geantwortet.") from exc

    async def _calendars(self) -> list[str]:
        if not self._found:
            tree = self._tree(await self._call("PROPFIND", self._url, _FIND, Depth="1"))
            for row in tree.iterfind(f"{_DAV}response"):
                href = row.findtext(f"{_DAV}href") or ""
                comps = [c.get("name") for c in row.iter(f"{_CAL}comp")]
                if row.find(f".//{_CAL}calendar") is not None and (not comps or "VEVENT" in comps):
                    self._found.append(urljoin(self._url, href))
        return self._found

    async def events(self, first: date, last: date) -> list[Event]:
        """Termine vom ersten bis einschließlich letzten Tag."""
        start = datetime(first.year, first.month, first.day, tzinfo=self._zone)
        after = last + timedelta(days=1)
        end = datetime(after.year, after.month, after.day, tzinfo=self._zone)
        span = {
            "a": start.astimezone(UTC).strftime(STAMP),
            "b": end.astimezone(UTC).strftime(STAMP),
        }
        found: set[Event] = set()
        for url in await self._calendars():
            tree = self._tree(await self._call("REPORT", url, _QUERY.format(**span), Depth="1"))
            for row in tree.iterfind(f"{_DAV}response"):
                where = urljoin(url, row.findtext(f"{_DAV}href") or "")
                for data in row.iter(f"{_CAL}calendar-data"):
                    found.update(parse_events(data.text or "", self._zone, where))
        kept = [e for e in found if e.start < end and (e.end or e.start) >= start]
        # Ganztägig endet am Tag danach um 0 Uhr: das zählt nicht mehr.
        kept = [e for e in kept if not (e.end and e.end <= start and e.start < start)]
        return sorted(kept, key=lambda e: (e.start, not e.all_day, e.title))

    async def add(self, title: str, start: datetime, all_day: bool) -> None:
        urls = await self._calendars()
        wanted = [u for u in urls if self._target and self._target in u]
        if not urls or (self._target and not wanted):
            raise CalendarError("Ich finde keinen Kalender, in den ich eintragen kann.")
        uid = str(uuid.uuid4())
        if all_day:
            days = (start.strftime("%Y%m%d"), (start + timedelta(days=1)).strftime("%Y%m%d"))
            times = [f"DTSTART;VALUE=DATE:{days[0]}", f"DTEND;VALUE=DATE:{days[1]}"]
        else:
            begin = start.astimezone(UTC)
            finish = begin + timedelta(hours=1)
            times = [f"DTSTART:{begin.strftime(STAMP)}", f"DTEND:{finish.strftime(STAMP)}"]
        lines = [
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//HomeLM//Cat//DE", "BEGIN:VEVENT",
            f"UID:{uid}", f"DTSTAMP:{datetime.now(UTC).strftime(STAMP)}", *times,
            f"SUMMARY:{_escape(title)}", "END:VEVENT", "END:VCALENDAR",
        ]  # fmt: skip
        url = f"{(wanted or urls)[0].rstrip('/')}/{uid}.ics"
        headers = {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"}
        await self._call("PUT", url, fold(lines), **headers)

    async def load(self, event: Event) -> tuple[str, str]:
        """(iCalendar-Text, ETag). Der ETag schützt davor, eine fremde Änderung zu überschreiben."""
        # Komprimiert hängt Apache "-gzip" an den ETag, der dann beim Schreiben nicht mehr passt.
        resp = await self._call("GET", event.url, "", **{"Accept-Encoding": "identity"})
        return resp.text, resp.headers.get("ETag", "")

    async def replace(self, event: Event, raw: str, etag: str) -> None:
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        await self._call("PUT", event.url, raw, **headers | ({"If-Match": etag} if etag else {}))

    async def delete(self, event: Event, etag: str) -> None:
        await self._call("DELETE", event.url, "", **({"If-Match": etag} if etag else {}))


# --- Fragen und Eintragen ---

_READ = re.compile(
    r"^(?:was (?:steht|habe ich|haben wir|liegt|ist)\b.*\b(?:an|vor|kalender|termine?|geplant|los)\b.*|"
    r"(?:welche|was fur) termine?\b.*|(?:habe ich|haben wir|gibt es)\b.*\btermine?\b.*|"
    r"(?:wann|was) ist (?:mein|unser) (?:nachster|nachstes) (?:termin|kalendereintrag)|"
    r"(?:mein|unser) nachster termin|(?:lies|zeig|sag|nenn)\b.*\b(?:termine?|kalender)\b.*|"
    r"(?:meine |unsere )?termine\b.*)$"
)
_READ_WORDS = frozenset(
    """was steht stehen habe ich haben wir liegt ist an vor im in meinem meinen unserem unseren dem
    kalender termin termine geplant los welche fur es gibt noch so alles denn wann mein meine unser
    unsere nachster nachstes nachsten nachste kalendereintrag lies zeig sag nenn mir uns die den
    einen heutigen diese woche wochenende auf der am und kommende kommenden tage tagen""".split()
)
# "Schau, was demnächst in meinem Kalender ansteht": die nächsten zwei Wochen
_SOON = re.compile(
    r"\b(?:demnachst|bald|in nachster zeit|die nachsten tage|in den nachsten tagen)\b"
)
_SOON_WORDS = frozenset("schau guck sieh mal bitte ansteht kommt sagst du kannst nach".split())
_ADD = re.compile(
    r"^(?:(?:trag|trage|schreib|schreibe|setz|setze|fug|fuge|nimm|mach|mache|erstelle?|leg|lege)\s+"
    r"(?:(?:mir|uns|bitte|mal|einen|den)\s+)*)(?P<rest>.*\b(?:kalender|termin)\b.*)$"
)
_ADD_NOISE = re.compile(
    r"\b(?:in (?:den|meinen|unseren) kalender|im kalender|(?:zum|zu meinem|zu unserem|meinem) kalender|"
    r"(?:einen |den |neuen )*termin(?: (?:fur|namens|mit dem (?:titel|namen)))?|"
    r"(?:ein|an|hinzu)$)"
)


def plain_calendar(text: str) -> str:
    """ "Familienkalender" heißt für die Satzmuster einfach "Kalender"."""
    return re.sub(r"(?i)\bfamilien-? ?kalender\b", "Kalender", text)


def asks_calendar(text: str, now: datetime) -> tuple[date, date, bool] | None:
    """(erster Tag, letzter Tag, nur der nächste Termin) oder None."""
    plain = " ".join(flat(plain_calendar(text)).replace(",", " ").split())
    if _SOON.search(plain) and re.search(
        r"\b(?:termine?|kalender|(?:steht|liegt) an|ansteht)\b", plain
    ):
        if set(re.findall(r"[a-z]+", _SOON.sub(" ", plain))) <= _READ_WORDS | _SOON_WORDS:
            return now.date(), now.date() + timedelta(days=14), False
    if not _READ.match(plain):
        return None
    when = tp.parse_when(plain, now)
    rest = set(re.findall(r"[a-z]+", tp.cut(plain, when.spans)))
    if not rest <= _READ_WORDS or when.repeat or when.hour is not None:
        return None
    today = now.date()
    if "nachst" in plain and "termin" in plain and "woche" not in plain and when.day is None:
        return today, today + timedelta(days=60), True
    if "wochenende" in plain:
        first = today + timedelta(days=max(0, 5 - today.weekday()))
        return first, first + timedelta(days=6 - first.weekday()), False
    if "woche" in plain:
        monday = today - timedelta(days=today.weekday())
        if "nachste" in plain or "kommende" in plain:
            monday += timedelta(days=7)
        return max(today, monday), monday + timedelta(days=6), False
    if when.day is None and not {"termin", "termine", "kalender"} & rest and not when.part:
        return None  # "Was steht an?" ohne Tag und Kalender: lieber das Modell
    day = when.day or today
    return day, day, False


def wants_event(text: str, now: datetime) -> tuple[str, tp.When] | None:
    """(Titel, Zeitangabe) für "Trag morgen um 15 Uhr Zahnarzt in den Kalender ein"."""
    text = plain_calendar(text)
    found = _ADD.match(flat(text))
    if not found:
        return None
    rest = text[found.start("rest") :]
    when = tp.parse_when(flat(rest), now)
    left = tp.cut(rest, when.spans)
    spans = [m.span() for m in _ADD_NOISE.finditer(flat(left))]
    return tidy(tp.cut(left, spans)), when


def say_event(event: Event, now: datetime) -> str:
    """ "Zahnarzt am Freitag um 10 Uhr" """
    day = event.start.date()
    when = tp.say_day(day, now.date()) if event.all_day else tp.say_moment(event.start, now)
    return f"{event.title} {when}"


def say_events(events: list[Event], first: date, last: date, only_next: bool, now: datetime) -> str:
    today = now.date()
    if only_next:
        coming = [e for e in events if e.start > now]
        if not coming:
            return "In den nächsten zwei Monaten steht nichts im Kalender."
        event = coming[0]
        when = tp.say_day(event.start.date(), today)
        clock = "" if event.all_day else f" um {tp.say_time(event.start)}"
        return f"Dein nächster Termin ist {when}{clock}: {event.title}."
    span = tp.say_day(first, today) if first == last else "in dieser Zeit"
    if not events:
        return f"{span[0].upper()}{span[1:]} steht nichts im Kalender."
    rows = []
    for event in events[:8]:
        clock = "ganztägig" if event.all_day else f"um {tp.say_time(event.start)}"
        day = "" if first == last else f"{tp.say_day(max(event.start.date(), first), today)} "
        rows.append(f"{day}{clock} {event.title}")
    more = f" und {len(events) - 8} weitere" if len(events) > 8 else ""
    return f"{span[0].upper()}{span[1:]} steht an: {'; '.join(rows)}{more}."
