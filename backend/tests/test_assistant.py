"""Alltagsfunktionen (cat/assistant): Sätze rein, Antworten und Wirkung raus, ohne Modell."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from cat.agent.tools import ToolContext, ToolError
from cat.assistant import caldav, clock, quick, weather_talk
from cat.assistant import timeparse as tp
from cat.assistant.clock import Clock
from cat.assistant.news import News
from cat.assistant.radio import Radio
from cat.assistant.service import AssistantService
from cat.assistant.speakers import Speaker
from cat.assistant.store import JsonStore
from cat.assistant.time_talk import reminder_text
from cat.config import Settings
from cat.devices.models import DeviceSpec
from cat.devices.service import RawState
from cat.dialog import handle_user_text
from cat.esphome.entities import EntityError
from cat.stage.store import StageStore
from cat.state import AppState
from cat.ws.protocol import ChatMessage

ZONE = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 23, 14, 0, tzinfo=ZONE)  # Mittwoch


class Time:
    def __init__(self) -> None:
        self.now = NOW.timestamp()

    def __call__(self) -> float:
        return self.now


class FakeDevice:
    """Der Teil eines Echo Dot, den der Assistent benutzt."""

    def __init__(self, id: str, room: str) -> None:
        self.device = SimpleNamespace(id=id, name=id, room=room)
        self.connected = True
        self.volume: float | None = 0.5
        self.muted = False
        self.values: dict[str, Any] = {"bass": 0.0, "treble": 5.0}
        self.calls: list[tuple[Any, ...]] = []
        self.said: list[str] = []

    async def announce(self, text: str) -> bool:
        self.said.append(text)
        return True

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any) -> Any:
            if name == "setting":
                if args[0] not in self.values:
                    raise EntityError("Das kann dieses Gerät nicht.")
                return self.values[args[0]]
            if name == "limits":
                return -6.0, 6.0
            if name == "set_volume":
                self.volume = args[0]
            if name == "media" and args[0] in ("mute", "unmute"):
                self.muted = args[0] == "mute"
            if name == "choose":
                self.values[args[0]] = args[1]
            self.calls.append((name, *args))
            return True

        return call

    def did(self, name: str) -> list[tuple[Any, ...]]:
        return [c[1:] for c in self.calls if c[0] == name]


class House:
    def __init__(self, state: AppState, now: Time) -> None:
        self.state, self.time = state, now
        self.cat: AssistantService = state.assistant
        self.clock = state.assistant.clock

    def echo(self, room: str) -> FakeDevice:
        device = FakeDevice(f"echo-{len(self.links)}", room)
        self.links[device.device.id] = device
        return device

    @property
    def links(self) -> dict[str, Any]:
        if self.state.esphome is None:
            self.state.esphome = SimpleNamespace(links={})  # type: ignore[assignment]
        return self.state.esphome.links

    async def say(self, text: str, room: str | None = None) -> str | None:
        reply = await self.cat.intercept(text, room or "chat", room)
        await asyncio.gather(*self.state.tasks)
        return reply

    async def pass_time(self, seconds: float) -> None:
        self.time.now += seconds
        await self.clock.tick()
        await asyncio.sleep(0.01)

    def notes(self) -> list[str]:
        return [m.text for m in self.state.chat if m.role == "system"]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        password="test-passwort",  # type: ignore[arg-type]
        responder="echo",
        plugins="",
        data_dir=tmp_path,
    )


@pytest.fixture
async def house(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[House]:
    now = Time()
    monkeypatch.setattr(clock.time, "time", now)
    state = AppState(settings)
    yield House(state, now)
    await state.assistant.stop()


# --- Zeitangaben ---


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("10 minuten", 600),
        ("eine halbe stunde", 1800),
        ("anderthalb stunden", 5400),
        ("eine stunde und dreisig minuten", 5400),
        ("eine stunde dreisig", 5400),
        ("zweieinhalb minuten", 150),
        ("dreiviertelstunde", 2700),
        ("90 sekunden", 90),
    ],
)
def test_duration(text: str, seconds: float) -> None:
    found = tp.find_duration(text)
    assert found and found[0] == seconds


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("um 7", "2026-12-24 07:00"),
        ("morgen um halb acht", "2026-12-24 07:30"),
        ("viertel vor acht abends", "2026-12-23 19:45"),
        ("funf vor halb neun", "2026-12-24 08:25"),
        ("heute abend um 8", "2026-12-23 20:00"),
        ("am freitag um 15 uhr 30", "2026-12-25 15:30"),
        ("am 3. januar um 10 uhr", "2027-01-03 10:00"),
        ("ubermorgen fruh um sechs", "2026-12-25 06:00"),
        ("in zwei stunden", "2026-12-23 16:00"),
        ("jeden werktag um 6:30", "2026-12-24 06:30"),
        ("jeden montag um 19 uhr", "2026-12-28 19:00"),
        ("mitternacht", "2026-12-24 00:00"),
        ("mittwoch um 9", "2026-12-30 09:00"),
    ],
)
def test_moment(text: str, expected: str) -> None:
    found = tp.resolve(tp.parse_when(text, NOW), NOW)
    assert found and found.strftime("%Y-%m-%d %H:%M") == expected


def test_evening_is_guessed_only_for_reminders() -> None:
    when = tp.parse_when("um 5", NOW)
    assert tp.resolve(when, NOW, guess_evening=True).hour == 17  # type: ignore[union-attr]
    assert tp.resolve(when, NOW).day == 24  # type: ignore[union-attr]


def test_repeat_survives_summer_time() -> None:
    before = datetime(2027, 3, 27, 12, 0, tzinfo=ZONE)  # in der Nacht wird die Uhr vorgestellt
    after = tp.next_repeat(tuple(range(7)), 7, 0, before)
    assert (after.day, after.hour) == (28, 7)
    assert after.timestamp() - before.timestamp() == 18 * 3600


@pytest.mark.parametrize(
    ("rest", "label"),
    [
        ("daran, dass ich den Müll rausbringen muss", "Den Müll rausbringen"),
        ("daran, Mama anzurufen", "Mama anrufen"),
        ("dass ich Oma anrufe", "Oma anrufen"),
        ("an die Wäsche", "Wäsche"),
        ("Milch zu kaufen", "Milch kaufen"),
        ("daran, dass die Wäsche fertig ist", "Wäsche fertig ist"),
    ],
)
def test_reminder_text(rest: str, label: str) -> None:
    assert reminder_text(rest) == label


# --- Timer ---


async def test_timer_dialog(house: House) -> None:
    assert (
        await house.say("Hey Cat, stell einen Timer auf 10 Minuten") == "Timer läuft, 10 Minuten."
    )
    assert await house.say("Timer für Nudeln auf 8 Minuten") == "Nudeln-Timer läuft, 8 Minuten."
    house.time.now += 60
    assert await house.say("Wie lange läuft der Nudel-Timer noch?") == (
        "Nudeln-Timer, noch 7 Minuten."
    )
    assert await house.say("Verlängere den Nudel-Timer um 2 Minuten") == (
        "Okay, Nudeln-Timer, noch 9 Minuten."
    )
    assert await house.say("Lösch den Timer") == (
        "Welchen Timer meinst du: Nudeln-Timer oder 10-Minuten-Timer?"
    )
    assert await house.say("den für die Nudeln") == "Okay, Nudeln-Timer ist gelöscht."
    assert (
        await house.say("Pausiere den Timer") == "Okay, 10-Minuten-Timer, pausiert, noch 9 Minuten."
    )
    house.time.now += 3600
    assert await house.say("Setz den Timer fort") == "Okay, 10-Minuten-Timer, noch 9 Minuten."
    assert await house.say("Lösch alle Timer") == "Okay, 10-Minuten-Timer ist gelöscht."


async def test_timer_asks_for_the_length(house: House) -> None:
    assert await house.say("Starte einen Pizza-Timer") == "Wie lange soll der Timer laufen?"
    assert await house.say("zwölf") == "Pizza-Timer läuft, 12 Minuten."


async def test_question_expires_and_other_topics_pass(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    await house.say("Starte einen Timer")
    assert await house.say("Erzähl mir einen Witz") is None
    assert await house.say("fünf") is None  # die Rückfrage ist damit vorbei
    await house.say("Starte einen Timer")
    real = time.monotonic()
    monkeypatch.setattr("cat.assistant.service.time.monotonic", lambda: real + 61)
    assert await house.say("fünf") is None


@pytest.mark.parametrize(
    "text",
    [
        "Was ist ein Timer?",
        "Wie funktioniert ein Wecker?",
        "Mach das Licht im Büro an",
        "Mach die Rollos zu",
        "Guten Morgen",
        "Gute Nacht",
        "Was ist die Hauptstadt von Frankreich?",
        "Woran erinnerst du dich?",
        "Merk dir, dass ich Tee mag",
        "Mach den Alarm an",
        "Mach eine Liste der größten Städte",
        "Sag mir, wie du heißt",
        "Spiel ein Quiz mit mir",
        "Wie wird das Wetter in Hamburg?",
        "Mach den Fernseher lauter",
        "Schreib mir ein Gedicht über den Regen",
        "Ist die Markise offen?",
        "Welche Automationen gibt es?",
        "Danke",
    ],
)
async def test_everything_else_goes_to_the_model(house: House, text: str) -> None:
    house.echo("Wohnzimmer")
    assert await house.say(text) is None


async def test_timer_rings_on_the_echo_and_stops(house: House) -> None:
    echo, other = house.echo("Küche"), house.echo("Bad")
    await house.say("Stell einen Timer auf 5 Minuten", "Küche")
    assert echo.did("show_timer") and not other.calls
    await house.pass_time(299)
    assert not house.clock.stoppable
    await house.pass_time(2)
    assert len(echo.did("finish_timer")) == 1 and not other.did("finish_timer")
    assert house.notes() == ["Dein 5-Minuten-Timer ist abgelaufen."]
    assert await house.cat.hush("Mach das Licht an") is None
    assert await house.cat.hush("Stopp") == "Okay."
    assert echo.did("press") == [("alarm_stop",)]
    assert not house.clock.stoppable


async def test_stop_at_the_device_ends_it_everywhere(house: House) -> None:
    house.echo("Küche")
    await house.say("Stell einen Timer auf 5 Minuten", "Küche")
    await house.pass_time(301)
    assert house.clock.listing()["ringing"]
    await house.clock.device_quiet("echo-0")
    assert not house.clock.listing()["ringing"]
    assert await house.cat.hush("Stopp") == "Okay."  # kommt gleich nach dem Aktivierungswort


async def test_snooze(house: House) -> None:
    await house.say("Weck mich um 15 Uhr")
    await house.pass_time(3601)
    assert await house.cat.hush("Schlummern") == "Okay, bis 15:09 Uhr."
    assert [e.kind for e in house.clock.entries] == ["alarm"]


async def test_alarms(house: House) -> None:
    assert await house.say("Weck mich morgen um 7") == "Okay, ich wecke dich morgen um 7 Uhr."
    assert await house.say("Stell den Wecker auf 6:30 jeden Werktag") == (
        "Okay, ich wecke dich von Montag bis Freitag um 6:30 Uhr."
    )
    assert await house.say("Welche Wecker sind gestellt?") == (
        "Wecker von Montag bis Freitag um 6:30 Uhr. Wecker morgen um 7 Uhr."
    )
    assert await house.say("Verschieb den Wecker um 7 auf halb neun") == (
        "Okay, Wecker morgen um 8:30 Uhr."
    )
    assert await house.say("Lösch den Wecker um halb neun") == "Okay, Wecker ist gelöscht."
    await house.pass_time(17 * 3600)  # Donnerstag, 7 Uhr: verpasst, also nur gemeldet
    assert house.notes()[0].startswith("Verpasst, weil Cat aus war")
    assert house.clock.moment(house.clock.entries[0]).strftime("%d %H:%M") == "25 06:30"


async def test_alarm_without_time_asks(house: House) -> None:
    assert (
        await house.say("Stell einen Wecker für morgen") == "Um wie viel Uhr soll ich dich wecken?"
    )
    assert await house.say("um sieben") == "Okay, ich wecke dich morgen um 7 Uhr."


async def test_reminders(house: House) -> None:
    echo = house.echo("Flur")
    assert await house.say("Erinnere mich um 5 daran, dass ich den Müll rausbringen muss") == (
        "Okay, ich erinnere dich heute um 17 Uhr: Den Müll rausbringen."
    )
    assert await house.say("Erinnere mich an die Wäsche") == "Wann soll ich dich erinnern?"
    assert await house.say("in 20 Minuten") == "Okay, ich erinnere dich heute um 14:20 Uhr: Wäsche."
    assert await house.say("Welche Erinnerungen habe ich?") == (
        "Heute um 14:20 Uhr: Wäsche. Heute um 17 Uhr: Den Müll rausbringen."
    )
    await house.pass_time(1201)
    assert echo.said == ["Erinnerung: Wäsche."]
    assert await house.say("Lösch die Erinnerung an den Müll") == (
        "Okay, Erinnerung „Den Müll rausbringen“ ist gelöscht."
    )


async def test_entries_survive_a_restart(house: House, settings: Settings) -> None:
    await house.say("Weck mich jeden Samstag um 9")
    await house.say("Setz Milch auf die Einkaufsliste")
    again = AssistantService(AppState(settings))
    assert [e.repeat for e in again.clock.entries] == [(5,)]
    assert again.lists.listing() == [{"name": "Einkaufsliste", "items": ["Milch"]}]
    await again.stop()


async def test_renamed_room_takes_its_entries_along(house: House) -> None:
    await house.say("Weck mich um 7", "Küche")
    await house.say("Nicht stören", "Küche")
    await house.cat.rename_room("küche", "Kochen")
    assert house.clock.entries[0].room == "Kochen" and house.cat.house.is_quiet("Kochen")


def test_broken_file_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "clock.json"
    path.write_text("{kaputt", encoding="utf-8")
    assert JsonStore(path).load() == {}
    assert (tmp_path / "clock.json.kaputt").read_text(encoding="utf-8") == "{kaputt"


async def test_scheduler_fires_on_its_own(tmp_path: Path) -> None:
    async def nothing(*_: Any) -> None: ...

    fired: list[str] = []

    async def note(text: str) -> None:
        fired.append(text)

    speakers = SimpleNamespace(in_room=lambda _: [], all=lambda: [], note=note)
    timer = Clock(JsonStore(tmp_path / "c.json"), speakers, "Europe/Berlin", *[nothing] * 3)  # type: ignore[arg-type]
    timer.start()
    await timer.add("timer", "", None, time.time() + 0.1, total=1)
    await asyncio.sleep(0.3)
    await timer.stop()
    assert fired == ["Dein 1-Sekunden-Timer ist abgelaufen."]


# --- Listen ---


async def test_lists(house: House) -> None:
    assert await house.say("Setz Milch und Brot auf die Einkaufsliste") == (
        "Okay, Milch und Brot stehen auf der Einkaufsliste."
    )
    assert await house.say("2 Liter Saft auf die Einkaufsliste") == (
        "Okay, 2 Liter Saft steht auf der Einkaufsliste."
    )
    assert await house.say("Streich Brot von der Einkaufsliste") == "Okay, Brot ist gestrichen."
    assert await house.say("Was steht auf der Einkaufsliste?") == (
        "Auf der Einkaufsliste stehen: Milch und 2 Liter Saft."
    )
    assert await house.say("Leere die Einkaufsliste") == (
        "Soll ich wirklich alle 2 Einträge von der Einkaufsliste löschen?"
    )
    assert await house.say("nein") == "Okay, es bleibt alles stehen."
    await house.say("Leere die Einkaufsliste")
    assert await house.say("ja") == "Okay, die Einkaufsliste ist leer."
    assert "neu angelegt" in str(await house.say("Schreib Zelt auf die Urlaubsliste"))


# --- Durchsagen und Lautsprecher ---


async def test_announce(house: House) -> None:
    kitchen, bath = house.echo("Küche"), house.echo("Bad")
    assert await house.say("Sag in der Küche, dass das Essen fertig ist") == (
        "Okay, ich sage es durch: Küche."
    )
    assert kitchen.said == ["Ich soll sagen, dass das Essen fertig ist."] and not bath.said
    assert await house.say("Durchsage: Wir fahren los", "Bad") == "Okay, ich sage es durch: Küche."
    assert kitchen.said[-1] == "Wir fahren los." and not bath.said
    assert "keinen Lautsprecher" in str(await house.say("Sag im Keller, dass Licht an ist"))
    assert await house.say("Mach eine Durchsage") == "Was soll ich durchsagen?"
    await house.say("Der Kuchen ist fertig")
    assert bath.said == ["Der Kuchen ist fertig."]


async def test_do_not_disturb(house: House) -> None:
    kitchen, bath = house.echo("Küche"), house.echo("Bad")
    assert "bis heute um 16 Uhr" in str(await house.say("Nicht stören bis 16 Uhr", "Bad"))
    await house.state.announce("Hallo")
    await asyncio.gather(*house.state.tasks)
    assert kitchen.said == ["Hallo"] and not bath.said
    house.time.now += 3 * 3600
    await house.state.announce("Hallo", "Bad")
    await asyncio.gather(*house.state.tasks)
    assert bath.said == ["Hallo"]
    await house.say("Nicht stören")
    assert not (await house.say("Durchsage: Test") or "").startswith("Okay")
    assert await house.say("Nicht stören aus") == "Okay, „Nicht stören“ ist aus."
    assert not house.cat.house.quiet


async def test_announce_never_waits_for_the_conversation(house: House) -> None:
    """Die Sprachausgabe ist während eines Gesprächs belegt: Warten hieße Stillstand."""
    echo = house.echo("Küche")
    busy = asyncio.Event()

    async def blocked(text: str) -> bool:
        return await busy.wait()

    echo.announce = blocked  # type: ignore[method-assign]
    reply = await asyncio.wait_for(house.cat.intercept("Durchsage: Hallo", "chat", None), 1)
    assert reply
    busy.set()


async def test_volume(house: House) -> None:
    assert "verbundenen Echo" in str(await house.say("Lauter"))
    echo = house.echo("Küche")
    assert await house.say("Mach mal lauter") == "Okay, Lautstärke 6."
    assert await house.say("leiser", "Küche") == "Okay, Lautstärke 5."
    assert await house.say("Stell die Lautstärke auf 30 Prozent") == "Okay, Lautstärke 3."
    assert await house.say("Lautstärke 7") == "Okay, Lautstärke 7."
    assert echo.volume == 0.7
    await house.say("Stumm")
    await house.say("Ton an")
    assert echo.did("media") == [("mute",), ("unmute",)]


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("Alexa, leiser!", 0.4),
        ("Mach die Musik ein bisschen leiser bitte", 0.4),
        ("Viel lauter", 0.8),
        ("Zwei Stufen lauter", 0.7),
        ("Um 20 Prozent leiser", 0.3),
        ("Das ist zu laut", 0.4),
        ("Nicht so laut", 0.4),
        ("Ich höre dich kaum", 0.6),
        ("Sprich lauter", 0.6),
        ("Leise", 0.4),
        ("Volle Lautstärke", 1.0),
        ("Stell die Lautstärke auf Maximum", 1.0),
        ("Ganz leise", 0.1),
        ("Halb so laut", 0.25),
        ("Mach in der Küche leiser", 0.4),
        ("Überall leiser", 0.4),
        ("Erhöhe die Lautstärke", 0.6),
    ],
)
async def test_volume_in_everyday_words(house: House, text: str, level: float) -> None:
    echo = house.echo("Küche")
    assert await house.cat.volume(text, "küche", "Küche") == (
        f"Okay, Lautstärke {str(round(level * 10, 1)).replace('.', ',').removesuffix(',0')}."
    )
    assert echo.volume == pytest.approx(level)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Stopp.", ("media", "stop")),
        ("Aus", ("media", "stop")),
        ("Sei still", ("media", "stop")),
        ("Pause", ("media", "pause")),
        ("Nächstes Lied", ("press", "next_track")),
        ("Das Lied überspringen", ("press", "next_track")),
        ("Voriges Lied", ("press", "previous_track")),
        ("Mehr Bass", ("choose", "bass", 2.0)),
        ("Stell den Bass auf minus 3", ("choose", "bass", -3.0)),
        ("Mehr Höhen", ("choose", "treble", 6.0)),
        ("Sprich deutlicher", ("choose", "clearer_speech", True)),
        ("Mikrofon aus", ("choose", "mic_mute", True)),
        ("Schalte dich stumm", ("media", "mute")),
    ],
)
async def test_echo_commands_go_straight_to_the_echo(
    house: House, text: str, expected: tuple[Any, ...]
) -> None:
    echo = house.echo("Wohnzimmer")
    other = house.echo("Küche")
    assert (await house.say(text, "Wohnzimmer") or "").startswith("Okay")
    assert expected in echo.calls and not other.calls


async def test_echo_leaves_other_sentences_alone(house: House) -> None:
    echo = house.echo("Küche")
    for text in (
        "Mach das aus", "Alles aus", "Brich das ab", "Revidiere das", "Weiter", "Doch nicht",
        "Mach den Fernseher lauter", "Mach das Licht aus", "Warum ist es so laut?", "Vergiss es",
        "Mach eine Pause vom Lernen", "Stell das Licht auf 5",
    ):  # fmt: skip
        assert await house.say(text, "Küche") is None, text
    assert not echo.calls
    await house.say("Pause", "Küche")
    assert await house.say("Weiter", "Küche") == "Okay."
    assert echo.did("media") == [("pause",), ("play",)]


async def test_louder_ends_mute(house: House) -> None:
    echo = house.echo("Küche")
    await house.say("Stumm")
    await house.say("Lauter")
    assert not echo.muted and echo.volume == 0.6


async def test_volume_does_not_answer_an_open_question(house: House) -> None:
    house.echo("Küche")
    await house.say("Starte einen Timer")
    assert await house.cat.volume("Leiser", "chat", None) == "Okay, Lautstärke 4."
    assert "12 Minuten" in str(await house.say("zwölf"))


async def test_stop_means_the_shutter_that_just_started(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    echo = house.echo("Küche")
    spec = DeviceSpec(
        id="rollo", backend="openhab", item="R", name="Rollo Küche", room="Küche", type="shutter"
    )
    sent: list[tuple[str, str]] = []

    async def command(ref: str, raw: str, source: str = "agent") -> str:
        sent.append((ref, raw))
        return ""

    devices = house.state.devices
    monkeypatch.setattr(devices, "command", command)
    monkeypatch.setattr(devices, "last_group", lambda _=None: [(spec, "down")])
    assert await house.say("Stopp", "Küche") == "Okay, Rollo Küche hält an."
    assert sent == [("rollo", "stop")] and not echo.calls
    monkeypatch.setattr(devices, "last_group", lambda _=None: [(spec, "stop")])
    assert await house.say("Stopp", "Küche") == "Okay."
    assert echo.did("media") == [("stop",)] and len(sent) == 1


async def test_model_steers_the_echo(house: House) -> None:
    echo = house.echo("Küche")
    tool = house.cat.echo_tool()
    ctx = ToolContext(emit=house.state.emit, stage=StageStore())
    house.cat._current = ("küche", "Küche")
    assert await tool.handler({"command": "leiser"}, ctx) == "Okay, Lautstärke 4."
    assert await tool.handler({"command": "weiter"}, ctx) == "Okay."
    assert ctx.final_replies == ["Okay, Lautstärke 4.", "Okay."]
    with pytest.raises(ToolError, match="Möglich sind"):
        await tool.handler({"command": "tanze"}, ctx)
    echo.connected = False
    with pytest.raises(ToolError, match="verbundenen Echo"):
        await tool.handler({"command": "lauter"}, ctx)


async def test_repeat(house: House) -> None:
    house.state.chat.append(ChatMessage(id="1", role="assistant", text="42 Grad.", ts=0))
    assert await house.say("Was hast du gesagt?") == "42 Grad."


async def test_radio_and_sleep_timer(house: House, tmp_path: Path) -> None:
    echo = house.echo("Küche")
    assert "CAT_RADIO=true" in str(await house.say("Spiel Radio Bremen"))
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["name"])
        return httpx.Response(
            200,
            json=[
                {"name": "Best of 80s", "url_resolved": "https://x/80"},
                {"name": "NDR 2", "url_resolved": "https://x/ndr2.mp3"},
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        house.cat.house.radio = Radio(tmp_path / "radio.yaml", "https://suche", client)
        assert await house.say("Spiel NDR zwei") == "Okay, NDR 2."
        assert asked == ["ndr 2"] and echo.did("play_url") == [("https://x/ndr2.mp3",)]
        assert await house.say("Spiel ein Quiz") is None
        assert asked == ["ndr 2"]  # Beliebiges geht nicht an die Sendersuche
        assert await house.say("Mach das Radio in 30 Minuten aus") == (
            "Okay, in 30 Minuten ist es still."
        )
        await house.pass_time(1801)
        assert echo.did("media")[-1] == ("stop",)
        assert await house.say("Radio an") == "Okay, NDR 2."
        assert await house.say("Stopp") == "Okay."
        (tmp_path / "radio.yaml").write_text(
            "Omas Sender: https://oma/live.mp3\n", encoding="utf-8"
        )
        assert await house.say("Spiel Omas Sender") == "Okay, Omas Sender."


async def test_noise(house: House) -> None:
    echo = house.echo("Schlafzimmer")
    assert await house.say("Spiel Regengeräusche") == "Okay."
    assert echo.did("choose") == [("noise_layer_1", "Rain")]
    await house.say("Mach die Geräusche aus")
    assert echo.did("choose")[-1] == ("noise_layer_1", "None")


async def test_devices_with_the_same_name_come_first(house: House) -> None:
    house.echo("Küche")
    specs = [
        DeviceSpec(id=n, backend="openhab", item=n, name=name, room="Garten", type="switch")
        for n, name in (("a", "Bewässerung Timer"), ("b", "Radio Küche"))
    ]
    house.state.devices.set_discovered(specs)
    assert await house.say("Schalte den Bewässerung-Timer aus") is None
    assert await house.say("Mach das Radio an") is None
    assert await house.say("Stell einen Timer auf 5 Minuten") == "Timer läuft, 5 Minuten."


async def test_device_error_becomes_an_answer(house: House) -> None:
    echo = house.echo("Küche")

    def fail(*_: Any) -> None:
        raise EntityError("Das kann dieses Gerät nicht.")

    echo.choose = fail  # type: ignore[method-assign]
    assert await house.say("Spiel Meeresrauschen") == "Das kann dieses Gerät nicht."


# --- Geräte später schalten ---


class Items:
    """Nachgestelltes openHAB."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def read(self, spec: DeviceSpec) -> RawState:
        return RawState("OFF")

    async def send(self, spec: DeviceSpec, command: str) -> None:
        self.sent.append((spec.id, command))


@pytest.fixture
def items(house: House) -> Items:
    devices, found = house.state.devices, Items()
    devices.settle_delay = 0
    devices._control = "full"  # type: ignore[attr-defined]
    devices.register_backend("openhab", found)
    rows = [
        ("flur", "Flurlicht", "light"),
        ("rollo", "Rollo Büro", "shutter"),
        ("tuer", "Haustür", "door"),
    ]
    devices.set_discovered(
        [
            DeviceSpec(id=i, backend="openhab", item=i, name=n, room="Flur", type=t)  # type: ignore[arg-type]
            for i, n, t in rows
        ]
    )
    return found


async def test_switch_later(house: House, items: Items) -> None:
    assert await house.say("Mach das Flurlicht in 10 Minuten aus") == (
        "Okay, heute um 14:10 Uhr: Flurlicht ausschalten."
    )
    assert await house.say("Fahr das Rollo Büro um 20 Uhr runter") == (
        "Okay, heute um 20 Uhr: Rollo Büro herunterfahren."
    )
    assert not items.sent  # nichts sofort
    assert "Flurlicht" in str(await house.say("Was ist geplant?"))
    await house.pass_time(601)
    assert items.sent == [("flur", "off")]
    assert house.notes() == ["Wie geplant: Okay, Flurlicht ist aus."]
    assert "gelöscht" in str(await house.say("Lösch die geplanten Schaltungen"))
    assert not house.clock.entries


@pytest.mark.parametrize(
    "text",
    [
        "Mach das Flurlicht aus",
        "Stell das Rollo Büro auf 20",
        "Stell das Rollo Büro auf 20 Prozent",
        "War das Flurlicht um 20 Uhr an?",
        "Das Flurlicht ging um 20 Uhr aus",
        "Mach jeden Tag um 20 Uhr das Flurlicht an",
    ],
)
async def test_only_a_clear_time_delays_a_command(house: House, items: Items, text: str) -> None:
    assert await house.say(text) is None and not items.sent


async def test_switch_later_is_careful(house: House, items: Items) -> None:
    assert "Türen" in str(await house.say("Mach die Haustür in 10 Minuten auf"))
    assert "Welches Gerät" in str(await house.say("Mach die Büro Lampe in 10 Minuten an"))
    assert "Flurlicht einschalten" in str(await house.say("Flurlicht"))
    house.state.devices._control = "readonly"  # type: ignore[attr-defined]
    assert "ausgeschaltet" in str(await house.say("Mach das Flurlicht in 5 Minuten aus"))
    await house.pass_time(601)  # Die Sperre gilt auch für schon Geplantes
    assert not items.sent and "Steuern ist ausgeschaltet" in house.notes()[0]


async def test_missed_switching_is_not_caught_up(house: House, items: Items) -> None:
    await house.say("Mach das Flurlicht in 10 Minuten an")
    await house.pass_time(3 * 3600)  # Cat war aus
    assert not items.sent and house.notes()[0].startswith("Verpasst")


# --- Auskünfte ---


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("Wie spät ist es", "14:00 Uhr"),
        ("Welcher Tag ist heute", "Mittwoch"),
        ("Wie viele Tage sind es bis Silvester", "8 Tage"),
        ("Wann ist Ostern", "28. März"),
        ("Was ist 12 mal 7", "84"),
        ("Was sind 20 Prozent von 80", "16"),
        ("Was sind 15 Prozent von 80 Euro", "12 Euro"),
        ("Wie viel sind 5 Meilen in Kilometern", "8,05"),
    ],
)
def test_quick(text: str, part: str) -> None:
    assert part in str(quick.answer(text, NOW))


def test_quick_does_not_compute_huge_powers() -> None:
    started = time.perf_counter()
    quick.answer("Was ist 9 hoch 9 hoch 9 hoch 9", NOW)
    quick.answer("Was ist 1 geteilt durch 0", NOW)
    assert time.perf_counter() - started < 0.5


WEATHER = {
    "temperature": 4.2,
    "label": "Bedeckt",
    "days": [
        {
            "date": f"2026-12-{23 + i}",
            "tmax": 6 + i,
            "tmin": 1,
            "code": 61 if i == 1 else 3,
            "rain": 80 if i == 1 else 5,
            "sunrise": f"2026-12-{23 + i}T08:20",
            "sunset": f"2026-12-{23 + i}T15:55",
        }
        for i in range(7)
    ],
}


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("Wie wird das Wetter morgen", "Morgen gibt es leichten Regen"),
        ("Regnet es morgen", "Morgen wahrscheinlich ja"),
        ("Brauche ich heute einen Schirm", "Nein, eher nicht"),
        ("Wann geht die Sonne unter", "15:55 Uhr"),
        ("Wie wird das Wetter am Wochenende", "Am Samstag"),
        ("Wie ist das Wetter", "Gerade sind es 4 Grad"),
        ("Wie wird das Wetter am 20. Januar", "nächsten 7 Tage"),
    ],
)
def test_weather(text: str, part: str) -> None:
    when = weather_talk.asks_weather(text, NOW)
    assert when is not None
    assert part in weather_talk.answer(text, when, WEATHER, NOW)


async def test_news(house: House) -> None:
    assert "CAT_NEWS=true" in str(await house.say("Was gibt es Neues?"))
    feed = "<rss><channel><title>x</title><item><title>Eins</title></item><item><title>Zwei?</title></item></channel></rss>"
    answers = iter([httpx.Response(200, text=feed), httpx.Response(500)])
    transport = httpx.MockTransport(lambda _: next(answers))
    async with httpx.AsyncClient(transport=transport) as client:
        house.cat.news = News("https://nachrichten", client)
        assert await house.say("Lies die Nachrichten vor") == "Die Schlagzeilen: Eins. Zwei?"
        assert await house.say("Nachrichten") == "Die Schlagzeilen: Eins. Zwei?"  # aus dem Cache
        house.cat.news = News("https://nachrichten", client)
        assert "nicht erreichbar" in str(await house.say("Nachrichten"))


# --- Kalender ---

ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261224T100000
DTEND;TZID=Europe/Berlin:20261224T110000
SUMMARY:Zahnarzt\\, Dr. M
 üller
BEGIN:VALARM
SUMMARY:nicht das
END:VALARM
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261225
SUMMARY:Heiligabend
END:VEVENT
END:VCALENDAR"""
COLLECTIONS = """<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:response><d:href>/dav/me/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>
<d:response><d:href>/dav/me/personal/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set></d:prop></d:propstat></d:response>
</d:multistatus>"""


async def test_calendar(house: House) -> None:
    assert "kein Kalender eingerichtet" in str(await house.say("Welche Termine habe ich morgen?"))
    sent: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.method == "PROPFIND":
            return httpx.Response(207, text=COLLECTIONS)
        if request.method == "REPORT":
            data = ICS.replace("&", "&amp;")
            return httpx.Response(
                207,
                text=f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:propstat><d:prop><c:calendar-data>{data}</c:calendar-data></d:prop></d:propstat></d:response></d:multistatus>',
            )
        return httpx.Response(201)

    async with httpx.AsyncClient(transport=httpx.MockTransport(server)) as client:
        calendar = caldav.Calendar("https://wolke/dav/me", "u", "p", ZONE, client)
        house.cat.calendar = calendar
        assert await house.say("Welche Termine habe ich morgen?") == (
            "Morgen steht an: ganztägig Heiligabend; um 10 Uhr Zahnarzt, Dr. Müller."
        )
        assert "nur lesen" in str(
            await house.say("Trag morgen um 15 Uhr Friseur in den Kalender ein")
        )
        assert not [r for r in sent if r.method == "PUT"]
        calendar.writable = True
        assert await house.say("Trag morgen um 15 Uhr Friseur in den Kalender ein") == (
            "Okay, Friseur steht morgen um 15 Uhr im Kalender."
        )
        put = sent[-1]
        assert (
            put.url.path.startswith("/dav/me/personal/")
            and b"DTSTART:20261224T140000Z" in put.content
        )


async def test_briefing(house: House) -> None:
    await house.say("Setz Fenster putzen auf die Aufgabenliste")
    await house.say("Erinnere mich um 18 Uhr an die Tonne")
    assert await house.say("Was steht heute an?") == (
        "Heute ist Mittwoch, der 23. Dezember. Heute um 18 Uhr: Tonne. "
        "Auf der Aufgabenliste steht eine Aufgabe: Fenster putzen."
    )


# --- Dialog, Werkzeug, Schnittstelle ---


async def test_dialog_answers_without_the_model(house: House) -> None:
    spoken: list[str] = []

    async def on_delta(text: str) -> None:
        spoken.append(text)

    reply = await handle_user_text(
        house.state, "Stell einen Timer auf 3 Minuten", on_delta=on_delta
    )
    assert reply.text == "Timer läuft, 3 Minuten." and spoken == [reply.text]
    assert reply.fastpath


async def test_failure_is_not_passed_to_the_model(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("kaputt")

    monkeypatch.setattr(house.clock, "add", broken)
    assert "nicht geklappt" in str(await house.say("Stell einen Timer auf 3 Minuten"))


@pytest.mark.parametrize(
    ("text", "fine"),
    [
        ("Stell einen Timer auf 10 Minuten", True),
        ("Lösch alle Timer", True),
        ("Setz Milch auf die Einkaufsliste", True),
        ("Sag in der Küche, dass das Essen fertig ist", True),
        ("Lautstärke 3", True),
        ("Radio an", True),
        ("Mach das Flurlicht in 10 Minuten aus", True),
        ("Trag morgen um 15 Uhr Friseur in den Kalender ein", True),
        ("Lies die Nachrichten vor", True),
        ("Tagesüberblick", True),
        ("Starte einen Timer", False),
        ("Leere die Einkaufsliste", False),
        ("Trag Friseur in den Kalender ein", False),
        ("Mach die Haustür in 10 Minuten auf", False),
        ("Bestell eine Pizza", False),
    ],
)
async def test_check_has_no_effect(house: House, items: Items, text: str, fine: bool) -> None:
    echo = house.echo("Küche")
    problem = await house.cat.check(text)
    await asyncio.gather(*house.state.tasks)
    assert (problem is None) == fine, problem
    assert not (house.clock.entries or house.cat.lists.lists or house.state.chat)
    assert not (echo.calls or echo.said or items.sent or house.state.widgets)


async def test_tool(house: House) -> None:
    async def emit(_: Any) -> None: ...

    ctx = ToolContext(emit=emit, stage=StageStore())
    tool = house.cat.tool()
    await house.cat.intercept("irgendwas", "kueche", "Küche")
    assert await tool.handler({"command": "Timer 5 Minuten"}, ctx) == "Timer läuft, 5 Minuten."
    assert ctx.final_replies and house.clock.entries[0].room == "Küche"
    with pytest.raises(ToolError):
        await tool.handler({"command": "Bau ein Haus"}, ctx)


def test_api(authed: Any) -> None:
    cat = authed.app.state.cat
    assert not cat.widgets  # leere Karten erscheinen nicht
    body = {"list": "Einkaufsliste", "item": "Milch"}
    assert authed.post("/api/assistant/lists/add", json=body).status_code == 200
    assert cat.widgets["lists"].data["lists"] == [{"name": "Einkaufsliste", "items": ["Milch"]}]
    assert authed.post("/api/assistant/lists/remove", json=body).status_code == 200
    assert authed.post("/api/assistant/lists/remove", json=body).status_code == 404
    assert authed.delete("/api/assistant/clock/nix").status_code == 404
    assert authed.post("/api/assistant/silence").json() == {"ok": True}
    foreign = {"Origin": "https://boese.example"}
    assert authed.post("/api/assistant/silence", headers=foreign).status_code == 403


def test_api_needs_login(client: Any) -> None:
    assert client.post("/api/assistant/silence").status_code == 401


def test_speaker_is_hashable() -> None:
    async def say(_: str) -> bool:
        return True

    assert len({Speaker("a", "a", "b", say)}) == 1


def test_when_it_rains_uses_the_hours() -> None:
    now = datetime(2026, 12, 23, 12, 20, tzinfo=ZoneInfo("Europe/Berlin"))
    hours = [(f"2026-12-23T{h:02d}:00", 70.0 if 15 <= h < 18 else 5.0) for h in range(24)]

    def ask(text: str, at: datetime) -> str:
        when = weather_talk.asks_weather(text, at)
        assert when is not None
        return weather_talk.answer(text, when, {**WEATHER, "hours": hours}, at)

    assert "heute um 15 Uhr" in ask("Wann regnet es", now)
    assert "kein Regen gemeldet" in ask("Wann hört es auf zu regnen", now)
    assert "heute um 18 Uhr" in ask("Wann hört es auf zu regnen", now.replace(hour=16))
    assert "Schon jetzt" in ask("Wann regnet es", now.replace(hour=16))
