"""Kalender über openHAB: Sätze rein, Anfragen an das nachgestellte openHAB und Nextcloud raus."""

import base64
import gzip
import re
from collections.abc import AsyncIterator

import httpx
import pytest

from cat.assistant import caldav, calendar_edit, calendar_openhab
from cat.assistant.calendar_openhab import ASK, REPLY, URL, OpenHabTransport
from cat.devices.discovery import DiscoverConfig, discover_openhab
from tests.test_assistant import NOW, ZONE, House, house, settings  # noqa: F401

HOME = "/remote.php/dav/calendars/roman/familie/"
WRAP = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n{}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"


def ics(title: str, start: str, end: str, *more: str) -> str:
    return WRAP.format("\r\n".join([f"DTSTART{start}", f"DTEND{end}", f"SUMMARY:{title}", *more]))


class OpenHab:
    """Items und Regel aus openhab/, dahinter ein Kalender mit ETags."""

    def __init__(self) -> None:
        self.files = {
            "zahn.ics": ics(
                "Zahnarzt",
                ";TZID=Europe/Berlin:20261224T100000",
                ";TZID=Europe/Berlin:20261224T110000",
                "LOCATION:Praxis",
                "SEQUENCE:3",
                "BEGIN:VALARM",
                "TRIGGER:-PT15M",
                "END:VALARM",
            ),
            "sport.ics": ics(
                "Sport", ":20261228T170000Z", ":20261228T180000Z", "RRULE:FREQ=WEEKLY"
            ),
            "oma.ics": ics("Oma", ";VALUE=DATE:20261230", ";VALUE=DATE:20261231"),
        }
        self.reply = ""
        self.asked: list[tuple[str, ...]] = []
        self.problem: int | None = None
        self.missing = False
        self.etag = '"1"'

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.missing:
            return httpx.Response(404)
        if request.method == "GET":
            assert request.url.path == f"/rest/items/{REPLY}/state"
            return httpx.Response(200, text=self.reply)
        assert request.url.path == f"/rest/items/{ASK}"
        parts = request.content.decode().split("|")
        if parts[1] == "ENDE":
            self.reply = ""
            return httpx.Response(200)
        key, method, name, etag, body = parts
        text = base64.b64decode(body).decode()
        self.asked.append((method, name, etag, text))
        status, content = self.dav(method, name, etag, text)
        packed = base64.b64encode(gzip.compress(content.encode())).decode()
        self.reply = f"{key}|{status}|{self.etag}|{packed}"
        return httpx.Response(200)

    def dav(self, method: str, name: str, etag: str, text: str) -> tuple[int, str]:
        if self.problem is not None:
            return self.problem, ""
        if method == "REPORT":
            rows = "".join(
                f"<d:response><d:href>{HOME}{n}</d:href><d:propstat><d:prop><c:calendar-data>"
                f"{data}</c:calendar-data></d:prop></d:propstat></d:response>"
                for n, data in self.files.items()
            )
            space = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
            return 207, f"<d:multistatus {space}>{rows}</d:multistatus>"
        if method == "GET":
            return 200, self.files[name]
        if etag not in ("*", self.etag):
            return 412, ""
        if method == "PUT":
            self.files[name] = text
            return 201, ""
        del self.files[name]
        return 204, ""


@pytest.fixture
async def oh(house: House) -> AsyncIterator[OpenHab]:  # noqa: F811
    fake = OpenHab()

    async def no_wait(_: float) -> None: ...

    async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as items:
        transport = OpenHabTransport(items, "http://oh:8080", sleep=no_wait)
        async with httpx.AsyncClient(transport=transport) as client:
            house.cat.calendar = caldav.Calendar(URL, "", "", ZONE, client, write=True, found=[URL])
            yield fake


async def test_read_and_add(house: House, oh: OpenHab) -> None:  # noqa: F811
    assert await house.say("Welche Termine habe ich morgen?") == (
        "Morgen steht an: um 10 Uhr Zahnarzt."
    )
    assert oh.reply == ""  # nichts bleibt in openHAB stehen
    long = "Elternabend in der Grundschule mit anschließender Besprechung über die Klassenfahrt"
    assert f"{long} am Montag um 19 Uhr" in str(
        await house.say(f"Trag am Montag um 19 Uhr {long} in den Kalender ein")
    )
    method, name, etag, text = oh.asked[-1]
    assert (method, etag) == ("PUT", "*") and name.endswith(".ics")
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    assert caldav.parse_events(text, ZONE)[0].title == long


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("Wann ist der Zahnarzt?", "Zahnarzt morgen um 10 Uhr."),
        ("Wann haben wir Sport?", "Sport am Montag um 18 Uhr."),
        ("Wann ist der nächste Vollmond?", None),
        ("Verschieb das Sofa auf morgen", None),
        ("Verschieb den Termin Quatsch auf morgen", "So einen Termin finde ich nicht im Kalender."),
        (
            "Lösch den Termin Sport",
            "Sport wiederholt sich. Serien änderst du bitte auf der Kalenderseite.",
        ),
        (
            "Verschieb den Termin Zahnarzt auf heute um 8 Uhr morgens",
            "Diese Zeit ist schon vorbei.",
        ),
    ],
)
async def test_nothing_changes(
    house: House,  # noqa: F811
    oh: OpenHab,
    text: str,
    answer: str | None,
) -> None:
    before = dict(oh.files)
    assert await house.say(text) == answer
    assert oh.files == before


async def test_called_family_calendar(house: House, oh: OpenHab) -> None:  # noqa: F811
    assert await house.say("Was steht morgen im Familienkalender?") == (
        "Morgen steht an: um 10 Uhr Zahnarzt."
    )
    assert await house.say("Was steht heute im Familienkalender?") == (
        "Heute steht nichts im Kalender."
    )
    assert await house.say("Trag morgen um 15 Uhr Friseur in den Familienkalender ein") == (
        "Okay, eingetragen: Friseur morgen um 15 Uhr."
    )
    assert await house.say("Lösch den Friseur aus dem Familienkalender") == (
        "Soll ich Friseur morgen um 15 Uhr löschen?"
    )


async def test_move_keeps_everything_else(house: House, oh: OpenHab) -> None:  # noqa: F811
    assert await house.say("Verschieb den Zahnarzttermin auf Dienstag") == (
        "Okay, verschoben: Zahnarzt am Dienstag um 10 Uhr."
    )
    text = oh.files["zahn.ics"]
    assert "DTSTART:20261229T090000Z" in text and "DTEND:20261229T100000Z" in text
    assert "SEQUENCE:4" in text and "LOCATION:Praxis" in text and "TRIGGER:-PT15M" in text
    assert text.count("DTSTART") == 1
    assert oh.asked[-1][2] == '"1"'  # nur, wenn ihn niemand inzwischen geändert hat
    assert await house.say("Verschieb Oma auf den 2. Januar") == (
        "Okay, verschoben: Oma am Samstag, dem 2. Januar."
    )
    assert "DTEND;VALUE=DATE:20270103" in oh.files["oma.ics"]
    assert await house.say("Verschieb den Termin Oma auf 16 Uhr") == (
        "Okay, verschoben: Oma am Samstag, dem 2. Januar um 16 Uhr."
    )
    assert "DTEND:20270102T160000Z" in oh.files["oma.ics"]


async def test_delete_only_after_yes(house: House, oh: OpenHab) -> None:  # noqa: F811
    question = "Soll ich Zahnarzt morgen um 10 Uhr löschen?"
    assert await house.say("Sag den Zahnarzttermin ab") == question
    assert await house.say("nein") == "Okay, der Termin bleibt."
    assert await house.say("Lösch den Termin") == "Welchen Termin meinst du?"
    assert await house.say("Zahnarzt") == question
    assert "zahn.ics" in oh.files
    assert await house.say("ja") == "Okay, Zahnarzt ist gelöscht."
    assert "zahn.ics" not in oh.files


async def test_several_matches(house: House, oh: OpenHab) -> None:  # noqa: F811
    oh.files["zahn2.ics"] = ics("Zahnarzt Mia", ":20261229T090000Z", ":20261229T100000Z")
    assert await house.say("Lösch den Termin Zahnarzt") == (
        "Welchen meinst du: Zahnarzt morgen um 10 Uhr oder Zahnarzt Mia am Dienstag um 10 Uhr?"
    )
    assert await house.say("Mia") == "Soll ich Zahnarzt Mia am Dienstag um 10 Uhr löschen?"


async def test_problems(house: House, oh: OpenHab) -> None:  # noqa: F811
    ask = "Welche Termine habe ich morgen?"
    await house.say("Lösch den Termin Zahnarzt")
    oh.etag = '"2"'
    assert "woanders geändert" in str(await house.say("ja"))
    for status, words in [(0, "erreicht"), (1, "Zugang"), (2, "findet"), (401, "Anmeldung")]:
        oh.problem = status
        assert words in str(await house.say(ask))
    oh.missing = True
    assert "noch nicht eingerichtet" in str(await house.say(ask))


async def test_silent_openhab(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calendar_openhab, "WAIT_S", 0.01)
    mock = httpx.MockTransport(lambda _: httpx.Response(200, text="fremd|207||"))
    async with httpx.AsyncClient(transport=mock) as items:
        async with httpx.AsyncClient(transport=OpenHabTransport(items, "http://oh")) as client:
            with pytest.raises(caldav.CalendarError, match="antwortet beim Kalender nicht"):
                await client.request("REPORT", URL)


@pytest.mark.parametrize(
    "text",
    ["Sag den Kindern dass der Termin ausfällt", "Lösch die Einkaufsliste", "Lösche den Timer"],
)
def test_not_a_deletion(text: str) -> None:
    assert calendar_edit.wants_drop(text, NOW) is None


def test_mailbox_items_are_no_devices() -> None:
    items = [
        {"name": name, "label": name, "type": "String"}
        for name in (ASK, REPLY, "Familienkalender_Heute")
    ]
    found = discover_openhab(items, DiscoverConfig(enabled=True))
    assert [d.spec.item for d in found] == ["Familienkalender_Heute"]


def test_fold_and_unfold() -> None:
    line = "SUMMARY:" + "ü" * 200
    text = caldav.fold([line, "END:VEVENT"])
    assert caldav.unfold(text) == [line, "END:VEVENT"]
    assert not re.search(r"[^\r]\n", text)
