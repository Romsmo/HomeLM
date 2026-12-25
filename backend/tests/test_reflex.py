"""Stufe 1 (docs/reflex.md): Der ganze Befehlskatalog, Rückfragen, mehrere Befehle, Verlauf."""

import asyncio
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from cat.agent.context import recent_exchanges
from cat.assistant import caldav, weather_talk
from cat.claude.bridge import ClaudeResult
from cat.claude.text import build_prompt, looks_like_refusal
from cat.devices.discovery import GroupTerm
from cat.intents.claims import claims_action
from cat.intents.text import awning_terms
from cat.quick.stage import who_answers
from cat.reflex import facts, help
from cat.reflex.help import catalogue
from cat.voice.vad import MAX_EARLY, Segmenter, VadConfig
from cat.ws.protocol import ChatMessage
from tests.fake_web import FakeWeb
from tests.test_assistant import WEATHER
from tests.test_quick import DEVICES, Env, spec
from tests.test_voice import Collector, FakeStt, FakeVad, make_engine, stream

EXTRA = [
    spec("kaffee", "Kaffeemaschine", "switch", "Küche"),
    spec("lese", "Leselampe", "dimmer", "Schlafzimmer").model_copy(update={"color": True}),
]
STATES = {
    "steh": "40", "lese": "60", "heiz": "20", "flur": "ON", "kueche": "OFF", "wz": "OFF",
    "terrasse": "OFF", "rollo_wz": "0", "rollo_roman": "100", "mark_n": "0", "mark_o": "0",
    "kaffee": "OFF", "temp": "21.5",
}  # fmt: skip
WORDS = {
    "lampe": "das Flurlicht", "dimmer": "die Stehlampe", "farblampe": "die Leselampe",
    "rollo": "das Rollo Roman", "heizung": "die Heizung im Bad", "tuer": "die Haustür",
    "schalter": "die Kaffeemaschine", "im_raum": "in der Küche", "im_heizraum": "im Bad",
}  # fmt: skip
# Braucht eine laufende Musikanlage oder eine gelernte Stimme: eigene Tests dort
ELSEWHERE = {
    "musik_spielen",
    "musik_steuern",
    "musik_fragen",
    "musik_leiser",
    "musik_reihenfolge",
    "stimmen",
}


class FakeBridge:
    """Claude mit Websuche: merkt sich die Anfrage und fasst immer dasselbe zusammen."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.result = ClaudeResult(
            True, "**Es schneit** am Montag [1](https://x.de).\n\nQuelle: x.de", turns=2
        )

    async def ask(self, prompt: str, system: str, **options: Any) -> ClaudeResult:
        self.calls.append((prompt, options))
        return self.result


def open_web(env: Env) -> FakeWeb:
    """Schaltet die Auskünfte aus dem Internet ein, mit gestellten Diensten."""
    state, web = env.state, FakeWeb()
    state.web.enabled = True
    state.web.fetch._client = httpx.AsyncClient(transport=httpx.MockTransport(web))
    state.web.search.claude = (FakeBridge(), env.budget)  # type: ignore[assignment]
    state.settings.weather_lat, state.settings.weather_lon = 50.93, 6.95
    state.settings.weather_name = "Köln"
    return web


async def make(path: Path) -> Env:
    env = Env(path)
    env.web = open_web(env)  # type: ignore[attr-defined]
    env.state.people.enabled = False
    env.state.devices.set_discovered([*DEVICES, *EXTRA])
    env.house.states |= STATES
    await env.state.devices.refresh_all()

    async def weather() -> dict[str, Any]:
        days = [
            {**row, "date": (date.today() + timedelta(days=i)).isoformat()}
            for i, row in enumerate(WEATHER["days"])  # type: ignore[arg-type]
        ]
        return {**WEATHER, "days": days}

    env.state.assistant._weather = weather  # type: ignore[method-assign]
    return env


@pytest.fixture
async def env(tmp_path: Path) -> Env:
    return await make(tmp_path)


def fill(sentence: str) -> str:
    text = re.sub(r"\{(\w+)\}", lambda m: WORDS[m.group(1)], sentence)
    return text[:1].upper() + text[1:]


# --- Der Katalog ---

ROWS = [row for rows in catalogue().values() for row in rows if row["id"] not in ELSEWHERE]


class TwoEvents(caldav.Calendar):
    """Ein Kalender mit zwei Terminen, der alles annimmt."""

    def __init__(self, now: datetime) -> None:
        self.writable = True
        day = now + timedelta(days=9)
        self._events = [caldav.Event(day, t, False, url=t) for t in ("Zahnarzt", "Friseur")]

    async def events(self, first: date, last: date) -> list[caldav.Event]:
        return self._events

    async def add(self, *_: Any) -> None: ...

    async def replace(self, *_: Any) -> None: ...

    async def load(self, event: caldav.Event) -> tuple[str, str]:
        return f"BEGIN:VEVENT\r\nSUMMARY:{event.title}\r\nEND:VEVENT", ""


@pytest.mark.parametrize("row", ROWS, ids=lambda r: str(r["id"]))
async def test_catalogue_is_understood(row: dict[str, Any], tmp_path: Path) -> None:
    """Jeder Beispielsatz landet auf der Stufe, die docs/befehle.md verspricht."""
    for index, sentence in enumerate(row["say"]):
        env = await make(tmp_path / str(index))
        if before := row.get("davor"):
            await env.say(fill(before))
        if row.get("braucht") == "Kalender":
            assistant = env.state.assistant
            assistant.calendar = TwoEvents(assistant.clock.now())
        env.provider.calls.clear()
        answer = await env.say(fill(sentence))
        assert answer, sentence
        assert env.asked_model == (row.get("stufe", 1) == 2), f"{fill(sentence)} -> {answer}"


def test_catalogue_is_well_formed() -> None:
    ids = [r["id"] for rows in catalogue().values() for r in rows]
    assert len(ids) == len(set(ids)) >= 80
    assert sum(len(r["say"]) for rows in catalogue().values() for r in rows) >= 350


@pytest.mark.parametrize(
    "text",
    [
        "Mach das Licht nicht an",
        "Ich habe das Licht im Flur angemacht",
        "Öffne die Haustür",
        "Mach die Haustür auf und das Flurlicht an",
        "Wenn das Flurlicht an ist, mach die Stehlampe aus",
        "Warum ist das Flurlicht an",
        "Wie funktioniert ein Timer",
        "Ich möchte wissen was ein Timer ist",
        "Schreib ein Gedicht über das Flurlicht",
        "Meine Mutter hat das Licht ausgemacht",
        "Was würde passieren wenn ich das Licht im Flur ausmache",
        "Mach das Licht im Keller an",
        "Mach das Fenster auf",
        "Mach das Flurlicht an und erklär mir die Relativitätstheorie",
        "Stell die Waschmaschine auf 60 Grad",
        "Wir brauchen mehr Zeit",
        "Wie wird man Pilot",
        "Ich will nicht dass du das Licht ausmachst",
        "Mach das Flurlicht an wenn es dunkel wird",
        "Streich die Wand rot",
        "Übersetze Licht an ins Englische",
    ],
)
async def test_the_model_gets_what_is_not_clear(env: Env, text: str) -> None:
    await env.say(text)
    assert env.asked_model and not env.house.sent


# --- Geräte ---


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        ("Mach die Stehlampe heller", [("steh", "60")]),
        ("Dimme die Stehlampe um 10 Prozent runter", [("steh", "30")]),
        ("Die Heizung im Bad zwei Grad wärmer", [("heiz", "22")]),
        ("Dreh die Heizung im Bad etwas runter", [("heiz", "19.5")]),
        ("Das Rollo Roman ein Stück hoch", [("rollo_roman", "80")]),
        ("Mach die Leselampe rot", [("lese", "color:rot")]),
        ("Dreh das Licht in der Küche ab", [("kueche", "off")]),
        ("Mach das Licht an der Terrasse aus", [("terrasse", "off")]),
        ("Mach das Flurlicht und die Stehlampe aus", [("flur", "off"), ("steh", "off")]),
        ("Mach die Stehlampe an und die Leselampe aus", [("steh", "on"), ("lese", "off")]),
        ("Rollo Roman auf, Rollo Wohnzimmer zu", [("rollo_roman", "up"), ("rollo_wz", "down")]),
        ("Mach die Stehlampe rot", []),  # kann keine Farben, das sagt Cat
    ],
)
async def test_commands(env: Env, text: str, sent: list[tuple[str, str]]) -> None:
    await env.say(text)
    assert env.house.sent == sent and not env.asked_model


async def test_colours_reach_openhab_as_hsb() -> None:
    from cat.plugins.openhab import translate_command

    lamp = EXTRA[1]
    assert translate_command(lamp, "color:blau", "40") == "240,100,40"
    assert translate_command(lamp, "color:blau", None).startswith("240,100,")


async def test_steps_need_a_known_state(env: Env) -> None:
    env.house.states.pop("steh")
    env.state.devices.set_discovered([*DEVICES, *EXTRA])
    answer = await env.say("Mach die Stehlampe heller")
    assert not env.house.sent and "Stehlampe" in answer


async def test_satellite_room_counts(env: Env) -> None:
    await env.say("Mach das Licht aus", room="Küche")
    await env.say("Dimm das Licht auf 20 Prozent", room="Wohnzimmer")
    assert env.house.sent == [("kueche", "off"), ("steh", "20")]


async def test_follow_ups_use_the_last_device(env: Env) -> None:
    for text in ("Mach die Leselampe an", "Auf 40 Prozent", "Heller", "Blau"):
        await env.say(text)
    assert env.house.sent == [
        ("lese", "on"), ("lese", "40"), ("lese", "60"), ("lese", "color:blau"),
    ]  # fmt: skip
    assert not env.asked_model


@pytest.mark.parametrize(
    ("text", "way"),
    [
        ("Markisen schließen", "down"),
        ("Fahr die Markisen aus", "down"),
        ("Kannst du die Markisen bitte ausfahren?", "down"),
        ("Markisen raus", "down"),
        ("Markisen öffnen", "up"),
        ("Fahr die Markisen wieder ein", "up"),
        ("Markisen einfahren", "up"),
    ],
)
async def test_closing_an_awning_means_extending_it(env: Env, text: str, way: str) -> None:
    await env.say(text)
    assert env.house.sent == [("mark_n", way), ("mark_o", way)] and not env.asked_model


@pytest.mark.parametrize(
    "text",
    [
        "Soll man Markisen bei Regen einfahren?",
        "Markisen hoch und Licht aus",
        "Fahr das Auto aus der Garage",
        "Meine Markise hat einen Riss, was kostet es, sie reparieren zu lassen, ohne sie auszufahren?",
    ],
)
def test_other_sentences_keep_their_words(text: str) -> None:
    assert awning_terms(text) == text


# --- Rückfragen ---


async def test_cat_asks_which_light(env: Env) -> None:
    assert (await env.say("Mach das Licht an")).startswith("Welches Licht meinst du: ")
    assert not env.house.sent
    await env.say("Küche und Wohnzimmer")
    assert env.house.sent == [("kueche", "on"), ("wz", "on")]


CHRISTMAS = [
    spec("ketten", "Lichterketten Betrieb", "switch", "Terrasse"),
    spec("zeit", "Zeitschaltung Weihnachtsbeleuchtung", "switch", "Terrasse"),
]


@pytest.mark.parametrize("room", [None, "Bad"])
async def test_light_alone_is_not_the_fairy_lights(env: Env, room: str | None) -> None:
    env.state.devices.set_discovered([*DEVICES, *EXTRA, *CHRISTMAS])
    env.house.states |= {"ketten": "OFF", "zeit": "OFF"}
    await env.state.devices.refresh_all()
    answer = await env.say("Mach das Licht an", room=room)
    assert answer.startswith("Welches Licht meinst du") and not env.house.sent
    await env.say("Abbrechen")
    await env.say("Lichterketten an")
    assert env.house.sent == [("ketten", "on")]


async def test_all_lights_leave_the_timer_alone(env: Env) -> None:
    env.state.devices.set_discovered([*DEVICES, *EXTRA, *CHRISTMAS])
    env.house.states |= {"ketten": "ON", "zeit": "ON"}
    await env.state.devices.refresh_all()
    await env.say("Alle Lichter aus")
    items = [i for i, _ in env.house.sent]
    assert "ketten" in items and "zeit" not in items


async def test_another_command_drops_the_question(env: Env) -> None:
    await env.say("Mach das Licht an")
    assert "Uhr" in await env.say("Wie spät ist es?")
    await env.say("Küche")
    assert not env.house.sent


async def test_question_can_be_cancelled(env: Env) -> None:
    await env.say("Mach das Licht an")
    await env.say("Abbrechen")
    assert not env.house.sent and not env.asked_model


async def test_offers(env: Env) -> None:
    assert "Einkaufsliste setzen?" in await env.say("Wir brauchen noch Milch")
    assert "Milch" in await env.say("Ja, gerne")
    assert "Milch" in await env.say("Was steht auf der Einkaufsliste?")
    assert "wecken?" in await env.say("Ich muss morgen um 7 aufstehen")
    assert "wecke dich morgen um 7 Uhr" in await env.say("Ja")
    assert "Heizung" in await env.say("Es ist zu warm im Bad")
    assert await env.say("Nein") and not env.house.sent
    assert not env.asked_model


# --- Mehrere Befehle ---


async def test_several_commands_in_one_sentence(env: Env) -> None:
    answer = await env.say(
        "Mach das Flurlicht aus, stell einen Timer auf 5 Minuten und wie spät ist es"
    )
    assert env.house.sent == [("flur", "off")]
    assert "5 Minuten" in answer and "Es ist" in answer and not env.asked_model


async def test_lists_and_reminders_stay_whole(env: Env) -> None:
    await env.say("Setz Milch, Eier und Butter auf die Einkaufsliste")
    assert env.state.assistant.lists.lists["Einkaufsliste"] == ["Milch", "Eier", "Butter"]
    assert "Wäsche und Müll" in await env.say("Erinnere mich um 18 Uhr an Wäsche und Müll")


async def test_question_comes_last(env: Env) -> None:
    answer = await env.say("Mach das Licht aus und die Rollos runter")
    assert answer.endswith("?") and [c for _, c in env.house.sent] == ["down", "down"]
    await env.say("Flur")
    assert env.house.sent[-1] == ("flur", "off")


async def test_nothing_runs_when_a_part_is_unknown(env: Env) -> None:
    await env.say("Mach das Flurlicht aus und bestell mir den neuen Roman von Kehlmann in blau")
    assert env.asked_model and not env.house.sent


# --- Auskünfte und Hilfe ---

NOW = datetime(2026, 12, 24, 22, 0, tzinfo=ZoneInfo("Europe/Berlin"))


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("Welcher Tag war gestern", "Gestern war Mittwoch, der 23. Dezember 2026."),
        ("Ist 2028 ein Schaltjahr", "Ja, 2028 ist ein Schaltjahr."),
        ("Ist 91 eine Primzahl", "Nein, 91 ist durch 7 teilbar."),
        ("Was ist die Hälfte von 90", "Das ist 45."),
        ("Welche Mondphase haben wir", "Heute ist Vollmond."),  # 24.12.2026, 02:28 Uhr
        ("Wann ist Vollmond", "Vollmond ist heute."),
        ("Wann ist Neumond", "Neumond ist am Donnerstag, dem 7. Januar."),
        ("Buchstabiere Käse", "Käse: K, Ä, S, E."),
        ("Wie wird es heute", None),
    ],
)
def test_facts(text: str, answer: str | None) -> None:
    assert facts.answer(text, NOW) == answer


async def test_help_names_real_devices(env: Env) -> None:
    assert "Timer" in await env.say("Was kannst du?")
    assert "Flurlicht" in await env.say("Was kannst du mit Licht?")
    assert "{" not in help.as_markdown(env.state.devices)


async def test_who_answers_changes_nothing(env: Env) -> None:
    for text, by in (
        ("Mach das Licht an", "Geräte schalten"),
        ("Wirf eine Münze", "Eingebaute Alltagsfunktion"),
        ("Mach das Flurlicht aus und die Stehlampe an", "Mehrere Befehle nacheinander"),
        ("Gib mir ein Rätsel", "Spiele und Rätsel"),
        ("Wie wird man Pilot", "Die KI"),
    ):
        assert (await who_answers(env.state, text))["by"] == by, text
    assert not env.house.sent and not env.state.reflex.asking("chat")


async def test_first_stage_is_fast(env: Env) -> None:
    texts = [
        "Mach das Flurlicht aus",
        "Wie spät ist es",
        "Mach das Flurlicht an und die Stehlampe aus",
    ]
    started = time.perf_counter()
    for text in texts:
        await env.say(text)
    assert time.perf_counter() - started < 1.0


async def test_switched_off_areas_stay_quiet(env: Env) -> None:
    await env.quick.save_builtin(["unterhaltung", "hilfe"], True, {})
    await env.say("Gib mir ein Rätsel")
    assert env.asked_model


# --- Gemeinsamer Verlauf der Stufen ---


async def test_model_sees_what_the_first_stage_said(env: Env) -> None:
    joke = await env.say("Erzähl mir einen Witz")
    await env.say("Den Witz verstehe ich nicht, erklär ihn")
    sent = str(env.provider.calls[-1])
    assert joke[:60] in sent and "Eben im Gespräch" in sent


def _message(role: str, text: str, **more: Any) -> ChatMessage:
    return ChatMessage(id="x", role=role, text=text, ts=time.time(), **more)  # type: ignore[arg-type]


def test_short_answers_keep_their_question() -> None:
    rows = [
        _message("user", "Mach das Licht an", tooled=True),
        _message("assistant", "Welches Licht meinst du: Flur oder Küche?", tooled=True),
        _message("user", "Küche", tooled=True),
        _message("assistant", "Okay, Küchenlicht ist an.", tooled=True),
    ]
    assert "„Küche“ (auf „Welches Licht meinst du" in recent_exchanges(rows)


def test_claude_sees_who_answered() -> None:
    rows = [
        _message("user", "Mach das Flurlicht an", tooled=True),
        _message("assistant", "Okay, Flurlicht ist an.", tooled=True, stage="reflex"),
        _message("user", "Warum ist der Himmel blau?"),
        _message("assistant", "Wegen der Streuung.", stage="local"),
        _message("user", "Genauer bitte"),
    ]
    prompt = build_prompt(rows, "", "", False)
    assert "Cat (feste Antwort): Okay, Flurlicht ist an." in prompt
    assert "Cat (lokales Modell): Wegen der Streuung." in prompt


# --- Vorgezogene Spracherkennung ---


def test_segmenter_reports_a_short_pause() -> None:
    config = VadConfig(silence_s=1.0, early_s=0.45)
    seg = Segmenter(FakeVad([1.0] * 20), config)
    events = seg.feed(stream(80))
    assert [e.kind for e in events] == ["start", "pause", "end"]
    assert events[1].pcm == events[2].pcm


def test_segmenter_does_not_guess_forever() -> None:
    burst = [1.0] * 15 + [0.0] * 20
    seg = Segmenter(FakeVad(burst * 9), VadConfig(silence_s=1.0, early_s=0.45))
    kinds = [e.kind for e in seg.feed(stream(400))]
    assert kinds.count("pause") == MAX_EARLY and kinds[-1] == "end"


async def _speak(probs: list[float]) -> tuple[FakeStt, Collector]:
    from cat.voice.pipeline import Reply, VoiceSession

    stt = FakeStt()
    engine, out = make_engine(stt, probs), Collector()
    engine.vad_config = VadConfig(silence_s=1.0, early_s=0.45)

    async def handle(text: str, room: str | None, on_delta: Any) -> Reply:
        return Reply("Ok.", 0.0)

    session = VoiceSession(engine, handle, out.send_json, out.send_audio)
    for _ in range(100):  # Stück für Stück, damit die Erkennung in der Pause anläuft
        await session.feed(stream(1))
        await asyncio.sleep(0.002)
        if session.busy:
            break
    await session.wait()
    return stt, out


async def test_early_recognition_is_reused() -> None:
    stt, out = await _speak([1.0] * 20)
    assert len(stt.prompts) == 1
    assert out.types().count("voice.transcript") == 1


async def test_early_recognition_is_dropped_when_speech_goes_on() -> None:
    stt, out = await _speak([1.0] * 15 + [0.0] * 20 + [1.0] * 15)
    assert len(stt.prompts) == 2  # eine verworfen, die zweite gilt
    assert out.types().count("voice.transcript") == 1


def test_command_docs_are_current() -> None:
    import importlib.util

    root = Path(__file__).resolve().parents[2]
    found = importlib.util.spec_from_file_location("docs", root / "scripts" / "command_docs.py")
    assert found and found.loader
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    assert (root / "docs" / "befehle.md").read_text(encoding="utf-8") == module.render()


# --- Satzende bei vollständigen Befehlen ---


@pytest.mark.parametrize(
    ("text", "complete"),
    [
        ("Mach das Licht im Flur aus.", True),
        ("Flurlicht an", True),
        ("Rollo Roman auf 50 Prozent", True),
        ("Stopp.", True),
        ("Wie spät ist es?", True),
        ("Mach das Licht an", False),  # wo?
        ("Mach das Licht im Flur", False),
        ("Rollo Roman auf", False),  # 50 Prozent?
        ("Mach das Flurlicht an und", False),
        ("Stell einen Timer auf fünf Minuten", False),  # und dreißig Sekunden?
        ("Setz Milch auf die Einkaufsliste", False),
        ("Schließ die Haustür auf", False),
        ("Ja", False),  # ohne Frage
        ("Erzähl mir was über Katzen", False),
    ],
)
async def test_complete_sentences(env: Env, text: str, complete: bool) -> None:
    assert env.state.reflex.complete(text, "chat", None) is complete
    assert not env.house.sent


async def test_yes_is_complete_after_a_question(env: Env) -> None:
    await env.say("Wir brauchen Milch")
    assert env.state.reflex.complete("Ja, bitte.", "chat", None)


async def _early(probs: list[float], complete: bool) -> tuple[FakeStt, Collector]:
    """Ton kommt wie echt in kleinen Stücken an."""
    from cat.voice.pipeline import Reply, VoiceSession

    stt, out = FakeStt(), Collector()
    engine = make_engine(stt, probs)
    engine.vad_config = VadConfig(silence_s=1.0, early_s=0.35)

    async def handle(text: str, room: str | None, on_delta: Any) -> Reply:
        return Reply("Ok.", 0.0)

    session = VoiceSession(
        engine, handle, out.send_json, out.send_audio, complete=lambda _: complete
    )
    for _ in range(len(probs)):
        await session.feed(stream(1))
        await asyncio.sleep(0.005)
    await session.wait()
    return stt, out


async def test_a_complete_command_ends_without_the_full_pause() -> None:
    probs = [1.0] * 20 + [0.0] * 40
    waits = []
    for complete in (True, False):
        stt, out = await _early(probs, complete)
        assert len(stt.prompts) == 1
        waits.append(next(e["pause_ms"] for e in out.json if e["type"] == "voice.latency"))
    assert waits[0] < 700 and waits[1] >= 990


async def test_speaking_on_wins_over_the_early_end() -> None:
    stt, out = await _early([1.0] * 20 + [0.0] * 11 + [1.0] * 20 + [0.0] * 40, True)
    assert sum(e["type"] == "voice.transcript" for e in out.json) == 1


@pytest.mark.parametrize(
    ("text", "place", "day"),
    [
        ("Wie wird das Wetter im Volksgarten?", "Volksgarten", None),
        ("Regnet es in Hamburg am Freitag?", "Hamburg", "2026-12-25"),
        ("Wie wird das Wetter in Frankfurt am Main?", "Frankfurt am Main", None),
        ("Wie wird das Wetter im Januar?", None, None),
        ("Regnet es in Strömen?", None, None),
    ],
)
def test_weather_elsewhere_is_named(text: str, place: str | None, day: str | None) -> None:
    """Früher riet das lokale Modell eine Temperatur. Cat kennt nur das Wetter am Haus."""
    found = weather_talk.elsewhere(text, datetime(2026, 12, 24, 23, 0))
    assert (found[0] if found else None) == place
    if found and day:
        assert found[1].day is not None and found[1].day.isoformat() == day


@pytest.mark.parametrize(
    ("text", "understood", "pause"),
    [
        ("Setz Milch auf die Einkaufsliste.", True, 0.7),
        ("Was ist die Hauptstadt von Australien?", False, 0.8),
        ("Erinnere mich in 20 Minuten.", True, 1.1),  # woran?
        ("Erinnere mich in 20 Minuten an die Wäsche.", True, 0.7),
        ("Mach das Licht im Flur und", True, 1.1),
        ("Ich glaube ja, dass", False, 1.1),
        ("Lukas kommt heute vorbei.", False, 1.1),
    ],
)
def test_how_long_cat_waits_for_more(text: str, understood: bool, pause: float) -> None:
    from cat.voice.pipeline import VoiceSession

    engine, out = make_engine(FakeStt(), []), Collector()
    engine.vad_config = VadConfig(silence_s=1.1)
    session = VoiceSession(engine, None, out.send_json, out.send_audio)  # type: ignore[arg-type]
    session._understood = text if understood else None
    assert session._enough_pause(text) == pause


def test_the_first_clause_is_spoken_early() -> None:
    from cat.voice.sentences import SentenceChunker

    chunker = SentenceChunker()
    text = "Der Himmel ist tagsüber blau, weil die Luft das Licht streut, vor allem das blaue. Gut."
    pieces = [p for word in text.split(" ") for p in chunker.feed(word + " ")]
    assert pieces[0] == "Der Himmel ist tagsüber blau," and len(pieces) == 2
    fixed = SentenceChunker()  # eine fertige Antwort bleibt am Stück
    assert fixed.feed("Okay, Rollo Roman fährt jetzt runter, das dauert etwas.") == []


@pytest.mark.parametrize(
    ("said", "sent"),
    [
        ("Kannst du das Flurlicht ausmachen, das blendet total?", [("flur", "off")]),
        ("Mach doch endlich mal das Terrassenlicht an, man sieht ja nix", [("terrasse", "on")]),
        ("Es wäre super, wenn das Rollo Roman halb zu wäre", [("rollo_roman", "50")]),
        ("Fahr das Rollo Roman runter, die Sonne blendet", [("rollo_roman", "down")]),
        ("Ich möchte, dass das Rollo Roman runter geht", [("rollo_roman", "down")]),
        ("Das Flurlicht könnte mal jemand ausmachen", [("flur", "off")]),
        ("Hol die Markisen rein", [("mark_n", "up"), ("mark_o", "up")]),
        ("Es regnet, fahr die Markisen ein", [("mark_n", "up"), ("mark_o", "up")]),
        ("Fahr die Markise auf der Nordseite aus", [("mark_n", "down")]),
        ("Das Licht auf der Terrasse ist noch an, mach das aus", [("terrasse", "off")]),
        # Hier hängt noch etwas daran: nicht einfach schalten
        ("Mach das Flurlicht aus, aber nur kurz", None),
        ("Mach das Flurlicht aus, wenn ich gehe", None),
        ("Mach das Flurlicht an, ich komme um acht", None),
        ("Mach das Licht aus, das im Flur", None),
        ("Das Flurlicht ist kaputt, das nervt", None),
    ],
)
async def test_long_winded_wishes(env: Env, said: str, sent: list[tuple[str, str]] | None) -> None:
    await env.say(said)
    assert env.asked_model == (sent is None)
    assert env.house.sent == (sent or [])


@pytest.mark.parametrize(
    ("said", "reply"),
    [
        ("Merk dir bitte, dass Lena keine Nüsse verträgt.", "gemerkt: Lena keine Nüsse"),
        ("Kannst du mich in einer Viertelstunde an die Pizza erinnern?", ": Pizza."),
        ("Lohnt es sich morgen, die Wäsche rauszuhängen?", "Regen"),
        ("Hab ich in der Küche das Licht vergessen?", "Nein"),
        ("Haben wir noch Milch auf der Liste?", "Nein, Milch steht nicht drauf"),
        ("Wie geht's dir heute?", ""),
    ],
)
async def test_everyday_sentences_need_no_model(env: Env, said: str, reply: str) -> None:
    answer = await env.say(said)
    assert not env.asked_model
    assert reply in answer


@pytest.mark.parametrize(
    "said",
    [
        # Echte Sätze vom 24. und 25.12.2026, die unnötig beim Modell gelandet sind
        "Danke für deine Hilfe.",
        "Hey, ich hab ein Witz.",
        "Ich meine, wie wird das Wetter morgen?",
        "Wie spät ist das?",
        "Schau, was demnächst in meinem Kalender ansteht.",
        "Fahren das Dachrullo bei Roman runter.",
        # und ihre Verwandten
        "Ist noch was an?",
        "Mach es wärmer im Bad",
        "Ist es kalt draußen?",
        "Wir gehen jetzt",
        "Wie bitte?",
        "Das war gut",
        "Käse fehlt noch",
        "Wir haben keinen Käse mehr",
        "Alles klar",
        "Scheint morgen die Sonne?",
        "Woran sollst du mich erinnern?",
        "Erzähl mir etwas Lustiges",
    ],
)
async def test_real_sentences_stay_in_stage_one(env: Env, said: str) -> None:
    assert await env.say(said)
    assert not env.asked_model


def test_claims_without_a_verb_are_noticed() -> None:
    assert claims_action("Licht im Wohnzimmer an. Kaffee serviert.")
    assert not claims_action("Möchtest du das Licht dabei anmachen?")
    assert looks_like_refusal("führe A|Playlist|aktive aus")
    assert not looks_like_refusal("Das ist A oder B.")


async def test_yes_after_a_question_is_an_answer(env: Env) -> None:
    """Ohne Frage davor ist "Ja" nur ein Nicken, danach entscheidet das Modell."""
    await env.say("Ja")
    assert not env.asked_model
    env.state.chat.append(ChatMessage(id="q", role="assistant", text="Soll ich?", ts=time.time()))
    await env.say("Ja")
    assert env.asked_model


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("Mach mal einen Timer für zehn Minuten an", "Timer läuft, 10 Minuten."),
        ("Kannst du Milch auf die Liste setzen", "Okay, Milch steht auf der Einkaufsliste."),
        ("Tu mal Bananen auf die Einkaufsliste", "Okay, Bananen steht auf der Einkaufsliste."),
        ("Weck mich am Wochenende um neun", "jeden Samstag und Sonntag um 9 Uhr"),
        ("Stell den Wecker eine halbe Stunde früher", "Es ist kein Wecker gestellt."),
        ("Wie warm ist es im Badezimmer", "17,5"),
        ("Ist irgendwo ein Fenster offen", "Ich kenne keine Fenster"),
        ("Schneit es morgen", "Morgen ist kein Schnee angesagt"),
        ("Wie wird's morgen", "Morgen gibt es leichten Regen"),
        ("Wann beginnt der Sommer", "Der Sommer beginnt am"),
        ("Mir ist kalt", "In welchem Raum?"),
        ("Mach alles aus", "Soll ich alle Lichter ausschalten?"),
        ("Lass das Licht an", "Okay, ich lasse es so."),
        ("Mach das Licht im Bad an", "Im Raum Bad kenne ich kein Licht."),
        ("Mach um acht das Flurlicht an", "Flurlicht einschalten"),
        ("Mach die Rollos um 21 Uhr runter", "herunterfahren"),
        ("Kannst du mir die Uhrzeit sagen", "Es ist "),
    ],
)
async def test_free_wording_stays_in_stage_one(env: Env, text: str, answer: str) -> None:
    told = await env.say(text)
    assert not env.asked_model and answer in told
    assert not env.house.sent


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        ("Schalte in der Küche alles aus", [("kueche", "off")]),
        ("Mach das Licht aus im Flur", [("flur", "off")]),
        ("Öffne das Rollo Roman zur Hälfte", [("rollo_roman", "50")]),
        ("Die Markisen sollen rausfahren", [("mark_n", "down"), ("mark_o", "down")]),
        ("Mach die Stehlampe ein kleines bisschen heller", [("steh", "50")]),
        ("Mach mal bitte eben das Flurlicht aus", [("flur", "off")]),
    ],
)
async def test_free_wording_switches(env: Env, text: str, sent: list[tuple[str, str]]) -> None:
    await env.say(text)
    assert env.house.sent == sent


@pytest.mark.parametrize(
    "text",
    [
        "Kauf dir mal ein neues Gehirn",
        "Mein Wecker hat heute nicht geklingelt",
        "Ich habe ein Auto gekauft",
        "Können wir ein Spiel spielen",
        "Nimm den Kuchen raus",
        "Warum regnet es",
        "Ich will nicht um sieben geweckt werden",
        "Wann kommt Papa nach Hause",
    ],
)
async def test_free_talk_is_no_command(env: Env, text: str) -> None:
    await env.say(text)
    assert env.asked_model and not env.house.sent


async def test_shopping_done(env: Env) -> None:
    await env.say("Setz Milch und Butter auf die Einkaufsliste")
    assert await env.say("Milch habe ich gekauft") == "Okay, Milch ist gestrichen."
    assert await env.say("Streich die Butter") == "Okay, Butter ist gestrichen."


async def test_cold_without_a_room_asks_for_it(env: Env) -> None:
    await env.say("Mir ist kalt")
    assert "Heizung im Raum Bad" in await env.say("Im Bad")
    await env.say("Ja")
    assert env.house.sent == [("heiz", "21")]


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        ("Schaltet die Yamaha aus", [("amp", "off")]),
        ("Mach die Yamaha an", [("amp", "on")]),
        ("Mach die Yamaha lauter", [("amp_vol", "35")]),
        ("Mach die Yamaha viel leiser", [("amp_vol", "20")]),
        ("Stell die Yamaha auf 40 Prozent", [("amp_vol", "40")]),
        ("Stell die Yamaha auf 90 Prozent", []),
    ],
)
async def test_an_amplifier_is_one_thing(env: Env, text: str, sent: list[tuple[str, str]]) -> None:
    """Am 25.12. gefunden: "Yamaha aus" wollte auch Lautstärke und Stummschaltung ausschalten."""
    room = "Wohnzimmer"
    amp = [
        spec("amp", "Yamaha Betrieb", "switch", room),
        spec("amp_vol", "Yamaha Lautstärke", "dimmer", room),
        spec("amp_mute", "Yamaha Stumm schalten", "switch", room),
    ]
    env.state.devices.set_discovered([*DEVICES, *EXTRA, *amp])
    env.state.devices.set_groups([GroupTerm("Yamaha", [s.item for s in amp])])
    env.house.states |= {"amp": "ON", "amp_vol": "30", "amp_mute": "OFF"}
    await env.state.devices.refresh_all()
    told = await env.say(text)
    assert not env.asked_model, told
    assert env.house.sent == sent
