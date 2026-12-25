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
    place: str = field(default="", compare=False)  # Name des Orts, ohne die Anschrift dahinter
    note: str = field(default="", compare=False)  # nur zum Suchen, Cat liest sie nicht vor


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
                where = fields.get("LOCATION", ("", ""))[1]
                place = _text(re.split(r"\\[nN,]", where)[0])
                note = _text(f"{where} {fields.get('DESCRIPTION', ('', ''))[1]}")
                events.append(Event(start, title, all_day, end, url, place, note))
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

    async def add(
        self, title: str, start: datetime, all_day: bool, end: datetime | None = None
    ) -> None:
        """`end`: das Ende, bei ganztägigen Terminen der letzte Tag. Sonst eine Stunde, ein Tag."""
        urls = await self._calendars()
        wanted = [u for u in urls if self._target and self._target in u]
        if not urls or (self._target and not wanted):
            raise CalendarError("Ich finde keinen Kalender, in den ich eintragen kann.")
        uid = str(uuid.uuid4())
        if all_day:
            after = (end or start) + timedelta(days=1)
            times = [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{after:%Y%m%d}"]
        else:
            begin = start.astimezone(UTC)
            finish = end.astimezone(UTC) if end else begin + timedelta(hours=1)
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
