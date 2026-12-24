"""Skills: mündlich beschreiben, bauen (lokal, sonst Claude), vorlesen, speichern, ausführen."""

import asyncio
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from cat.agent.responder import build_responder
from cat.claude.budget import ClaudeBudget
from cat.config import Settings
from cat.devices.models import DeviceSpec
from cat.devices.service import RawState
from cat.dialog import handle_user_text
from cat.llm.base import LLMError, TextDelta
from cat.sandbox.client import SandboxError, SandboxResult
from cat.skills import service as service_module
from cat.skills.check import SkillError, compile_plan, phrase_problem
from cat.skills.model import Plan, Skill
from cat.skills.runner import MAX_ACTIONS
from cat.skills.speech import match_start, named, parse_answer, parse_command, parse_creation
from cat.skills.store import SkillStore
from cat.skills.values import compare, fill
from cat.state import AppState
from cat.ws.protocol import WidgetUpdate
from tests.fakes import FakeProvider
from tests.test_router import FakeClaude, fail, ok


class House:
    def __init__(self) -> None:
        self.states: dict[str, str] = {"Temp": "17.5", "Tuer": "CLOSED"}
        self.sent: list[tuple[str, str]] = []

    async def read(self, spec: DeviceSpec) -> RawState:
        return RawState(self.states.get(spec.item))

    async def send(self, spec: DeviceSpec, command: str) -> None:
        self.sent.append((spec.item, command))
        self.states[spec.item] = command.upper()


class LocalSandbox:
    """Führt den Code im Test direkt aus (im Betrieb: Container ohne Netzwerk)."""

    async def run(self, code: str, limit_s: int = 10) -> SandboxResult:
        done = await asyncio.to_thread(
            subprocess.run, [sys.executable, "-I", "-c", code], capture_output=True, text=True
        )
        return SandboxResult(done.returncode == 0, done.stdout, done.stderr, done.returncode)


def spec(id: str, name: str, kind: str, room: str = "Wohnzimmer") -> DeviceSpec:
    item = {"temp": "Temp", "tuer": "Tuer"}.get(id, id)
    return DeviceSpec(id=id, backend="openhab", item=item, name=name, room=room, type=kind)  # type: ignore[arg-type]


class Env:
    def __init__(self, path: Path, steps: list[Any], claude: FakeClaude | None, limit: int) -> None:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            data_dir=path,
            local_model="qwen-test",
            plugins="",
            filler=False,
        )
        self.state = AppState(settings)
        self.house = House()
        devices = self.state.devices
        devices.settle_delay = 0
        devices._control = "full"  # type: ignore[attr-defined]
        devices.register_backend("openhab", self.house)
        devices.set_discovered(
            [
                spec("flur", "Flurlicht", "light", "Flur"),
                spec("steh", "Stehlampe", "dimmer"),
                spec("rollo", "Rollo Wohnzimmer", "shutter"),
                spec("temp", "Außentemperatur", "sensor", "Garten"),
                spec("tuer", "Haustür", "door", "Flur"),
            ]
        )
        self.budget = ClaudeBudget(path / "usage.json", limit)
        self.claude = claude
        self.provider = FakeProvider(*steps)
        self.state.responder = build_responder(
            self.state,
            provider=self.provider,
            claude=(claude, self.budget) if claude else None,  # type: ignore[arg-type]
        )
        self.skills = self.state.skills
        self.skills._runner.sandbox = LocalSandbox()  # type: ignore[assignment]

    async def say(self, text: str, **kwargs: Any) -> str:
        return (await handle_user_text(self.state, text, **kwargs)).text

    def only(self) -> Skill:
        (skill,) = self.skills.store.all()
        return skill

    def save(self, plan: dict[str, Any], **update: Any) -> Skill:
        skill = compile_plan(Plan.model_validate(plan), self.state.devices)
        skill = skill.model_copy(update=update)
        self.skills.store.put(skill)
        return skill


@pytest.fixture
def make(tmp_path: Path):  # type: ignore[no-untyped-def]
    def factory(*steps: Any, claude: FakeClaude | None = None, limit: int = 10) -> Env:
        return Env(tmp_path, list(steps), claude, limit)

    return factory


def plan(*steps: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {"name": "Filmabend", "phrases": ["Filmabend"], "steps": list(steps), **fields}


def local(data: dict[str, Any]) -> list[Any]:
    return [TextDelta(json.dumps(data))]


OFF = {"do": "set", "device": "Flurlicht", "command": "off"}
DIM = {"do": "set", "device": "Stehlampe", "command": 20}
WISH = "Wenn ich Filmabend sage, mach das Flurlicht aus und die Stehlampe auf 20 Prozent"

# --- verstehen ---


@pytest.mark.parametrize(
    "text",
    [
        "Erstelle einen Skill, der das Flurlicht ausmacht",
        "Kannst du mir einen Skill bauen, der mir einen Witz erzählt?",
        "Schreib mir ein Skript, das alle Lichter ausmacht",
        "Ich möchte eine neue Routine für den Morgen mit Licht",
        "Cat, neuer Skill: würfle für mich zwei Würfel",
        "Bring dir bei, abends die Rollos zu schließen",
        WISH,
    ],
)
def test_wishes_are_recognised(text: str) -> None:
    creation = parse_creation(text)
    assert creation is not None and not creation.empty


@pytest.mark.parametrize(
    "text",
    [
        "Mach das Licht an",
        "Schreib mir ein Python-Skript, das Primzahlen ausgibt",
        "Wie erstelle ich einen Skill für Alexa?",
        "Wenn ich Kinderrollos sage, meine ich Rollo Roman",
        "Ich möchte eine Routine löschen",
        "Ich will keinen neuen Skill",
        "Mach den Skill Filmabend an",
        "Wenn ich nach Hause komme, ist es dunkel",
    ],
)
def test_other_sentences_are_not_wishes(text: str) -> None:
    assert parse_creation(text) is None


def test_phrase_and_name_are_taken_from_the_wish() -> None:
    assert parse_creation(WISH).phrase == "Filmabend"  # type: ignore[union-attr]
    creation = parse_creation("Bau einen Skill namens Feierabend, der das Flurlicht einschaltet")
    assert creation is not None and creation.name == "Feierabend"
    assert parse_creation("Erstelle bitte einen neuen Skill").empty  # type: ignore[union-attr]


def test_answers() -> None:
    for text in ("Ja", "ja bitte", "Genau so", "Speicher ihn", "ja, speichern"):
        assert parse_answer(text) == "yes", text
    for text in ("Nein", "nein danke", "Abbrechen"):
        assert parse_answer(text) == "no", text
    for text in (
        "Nein, das Licht auf 30 Prozent",
        "ja aber ohne die Lampe",
        "Die Stehlampe lieber aus",
    ):
        assert parse_answer(text) == "change", text
    for text in ("Wie wird das Wetter?", "Mach das Flurlicht an", "Ja, ist die Tür zu?"):
        assert parse_answer(text) is None, text


def test_start_sentences_match_as_a_whole() -> None:
    movie = Skill(name="Filmabend", phrases=["Filmabend"])
    tip = Skill(name="Trinkgeld", phrases=["Trinkgeld für {zahl} Euro"])
    echo = Skill(name="Papagei", phrases=["Sprich mir nach {text}"])
    skills = [movie, tip, echo]
    for text in ("Filmabend", "Cat, Filmabend bitte!", "Starte Filmabend", "Führe Filmabend aus"):
        assert match_start(text, skills) == (movie, {}), text
    for text in ("Kein Filmabend", "Wann ist Filmabend", "Filmabend aus", "Filmabend morgen"):
        assert match_start(text, skills) is None, text
    assert match_start("Trinkgeld für 45,50 Euro", skills) == (tip, {"zahl": "45.5"})
    assert match_start("trinkgeld für zwanzig euro bitte", skills) == (tip, {"zahl": "20"})
    assert match_start("Trinkgeld für alle Euro", skills) is None
    assert match_start("Sprich mir nach Schöne Grüße.", skills) == (echo, {"text": "Schöne Grüße"})


def test_commands_find_the_skill_despite_mishearing() -> None:
    skills = [Skill(name="Filmabend"), Skill(name="Gute Nacht")]
    assert [s.name for s in named("Starte den Skill Filmabent", skills)] == ["Filmabend"]
    assert named("Starte den Skill Waschmaschine", skills) == []
    assert parse_command("Lösche den Skill Filmabend") == "delete"
    assert parse_command("Stopp den Skill Filmabend") == "stop"
    assert parse_command("Was macht der Skill Filmabend?") == "explain"
    assert parse_command("Lösche den Skill nicht") is None
    assert parse_command("Lösche die Notiz") is None


def test_values() -> None:
    assert compare("17.5", "<", "18") and compare("07:30", ">", "7:05")
    assert compare("OPEN", "==", "offen") and compare("ON", "==", "an")
    assert compare("0", "==", "offen") and compare("100", "==", "zu") and compare("40", "==", "an")
    assert not compare("", "!=", "zu") and not compare("NULL", "<", "5")
    assert fill("{t} Grad", {"t": "17.5"}, spoken=True) == "17,5 Grad"


# --- prüfen ---


def test_plan_is_checked_against_the_real_house(make) -> None:  # type: ignore[no-untyped-def]
    devices = make().state.devices

    def check(*steps: dict[str, Any], **fields: Any) -> str:
        with pytest.raises(SkillError) as error:
            compile_plan(Plan.model_validate(plan(*steps, **fields)), devices)
        return str(error.value)

    assert "Kellerlampe" in check({"do": "set", "device": "Kellerlampe", "command": "on"})
    assert "passt nicht" in check({"do": "set", "device": "Flurlicht", "command": "50"})
    assert "nur lesen" in check({"do": "set", "device": "Außentemperatur", "command": "on"})
    assert "{x}" in check({"do": "say", "text": "Es sind {x} Grad"})
    assert "fehlerhaft" in check({"do": "python", "code": "print(", "into": "x"})
    assert "Zu viele" in check(*[OFF] * 31)
    morning = [{"kind": "time", "at": "07:00"}]
    door = {"do": "set", "device": "Haustür", "command": "open"}
    assert "nicht von selbst" in check(door, triggers=morning)
    compile_plan(Plan.model_validate(plan(door)), devices)  # auf Zuruf erlaubt, mit Bestätigung


def test_a_value_from_only_one_branch_is_not_known_afterwards(make) -> None:  # type: ignore[no-untyped-def]
    branch = {
        "do": "if",
        "left": "{stunde}",
        "op": "<",
        "right": "12",
        "then": [{"do": "get", "device": "Außentemperatur", "into": "t"}],
    }
    with pytest.raises(SkillError):
        compile_plan(
            Plan.model_validate(plan(branch, {"do": "say", "text": "{t}"})), make().state.devices
        )


def test_start_sentence_must_not_hide_normal_commands(make) -> None:  # type: ignore[no-untyped-def]
    devices = make().state.devices
    for bad in ("ja", "Flurlicht", "Flurlicht an", "mach das", "Licht {farbe}"):
        assert phrase_problem(bad, devices), bad
    assert phrase_problem("Filmabend", devices) is None


# --- aufnehmen, vorlesen, speichern, starten ---


async def test_simple_wish_is_built_locally_and_runs_only_after_yes(make) -> None:  # type: ignore[no-untyped-def]
    env = make(local(plan(OFF, DIM)), claude=FakeClaude())
    answer = await env.say(WISH)
    assert "Flurlicht ausschalten" in answer and "Stehlampe auf 20 % stellen" in answer
    assert answer.endswith("Soll ich das so speichern?")
    assert env.skills.store.all() == [] and env.house.sent == []
    assert env.claude.prompts == [] and env.budget.used_today == 0
    assert "gespeichert" in await env.say("Ja")
    assert env.house.sent == []
    assert await env.say("Filmabend") == "Okay, „Filmabend“ ist erledigt."
    assert env.house.sent == [("flur", "off"), ("steh", "20")]
    assert env.only().runs == 1 and env.only().origin == "local"
    assert SkillStore(env.state.settings.skills_file).all()[0].name == "Filmabend"


async def test_no_discards_and_other_requests_leave_the_question_open(make) -> None:  # type: ignore[no-untyped-def]
    env = make(local(plan(OFF, DIM)))
    await env.say(WISH)
    assert "Noch keine" in await env.say("Welche Skills hast du?")
    assert "verwerfe" in await env.say("Nein")
    assert env.skills.store.all() == []
    assert await env.skills.intercept("Ja") is None  # die Frage ist beantwortet


async def test_yes_from_another_room_does_not_save(make) -> None:  # type: ignore[no-untyped-def]
    env = make(local(plan(OFF, DIM)))
    await env.say(WISH, channel="voice:a")
    assert await env.skills.intercept("Ja", "voice:b") is None
    assert env.skills.store.all() == []


async def test_correction_builds_again_with_the_change(make) -> None:  # type: ignore[no-untyped-def]
    env = make(local(plan(OFF, DIM)), local(plan(OFF, {**DIM, "command": 30})))
    await env.say(WISH)
    answer = await env.say("Nein, die Stehlampe auf 30 Prozent")
    assert "30 %" in answer
    prompt = env.provider.calls[-1]["messages"][-1]["content"]
    assert "Bisheriger Skill" in prompt and '"Stehlampe"' in prompt
    await env.say("Ja")
    await env.say("Filmabend")
    assert env.house.sent[-1] == ("steh", "30")


async def test_incomplete_local_plan_goes_to_claude(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(ok(json.dumps(plan(OFF, DIM))))
    env = make(local(plan(OFF)), claude=claude)  # die 20 Prozent fehlen
    assert "20 %" in await env.say(WISH)
    assert len(claude.prompts) == 1 and env.budget.used_today == 1


async def test_complex_wish_skips_the_local_model_and_claude_repairs_its_plan(make) -> None:  # type: ignore[no-untyped-def]
    code = "print(round(float(daten['zahl']) * 0.1, 2))"
    fields = {"name": "Trinkgeld", "phrases": ["Trinkgeld für {zahl} Euro"]}
    say = {"do": "say", "text": "{x} Euro."}
    bad = plan({"do": "python", "code": "print(1/0)", "into": "x"}, say, **fields)
    good = plan({"do": "python", "code": code, "into": "x", "note": "10 Prozent"}, say, **fields)
    claude = FakeClaude(ok(json.dumps(bad)), ok(json.dumps(good)))
    env = make(claude=claude)
    answer = await env.say("Bau mir einen Skill, der Trinkgeld berechnet")
    assert "Im Probelauf sage ich: „1 Euro.“" in answer.replace("1,0", "1")
    assert "ZeroDivisionError" in claude.prompts[1]
    assert env.budget.used_today == 1  # mehrere Runden, eine Frage
    await env.say("Ja")
    assert await env.say("Trinkgeld für 45 Euro") == "4,5 Euro."


async def test_unknown_assistant_command_is_repaired_before_saving(make) -> None:  # type: ignore[no-untyped-def]
    bad = plan({"do": "assistant", "command": "Starte einen Timer"})
    good = plan({"do": "assistant", "command": "Stell einen Timer auf 4 Minuten"})
    claude = FakeClaude(ok(json.dumps(bad)), ok(json.dumps(good)))
    env = make(claude=claude)
    answer = await env.say("Bau einen Skill, der den Tee überwacht, falls es spät ist")
    assert "Stell einen Timer auf 4 Minuten" in answer
    assert "kein vollständiger Befehl" in claude.prompts[1]
    assert not env.state.assistant.clock.entries


async def test_claude_may_ask_back(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(ok('{"frage": "Welche Lampe meinst du"}'), ok(json.dumps(plan(OFF))))
    env = make(claude=claude)
    wish = "Bau einen Skill, der die Lampe ausmacht, falls es spät ist"
    assert await env.say(wish) == "Welche Lampe meinst du?"
    assert "Flurlicht ausschalten" in await env.say("Das Flurlicht")
    assert "Das Flurlicht" in claude.prompts[1]


async def test_impossible_wishes_are_refused(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(ok('{"unmoeglich": "Ich komme nicht ins Internet."}'))
    env = make(claude=claude)
    answer = await env.say("Bau einen Skill, der den Börsenkurs berechnet")
    assert "Ich komme nicht ins Internet." in answer and env.skills.store.all() == []


async def test_wish_is_kept_when_no_model_is_available(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(fail("limit"), ok(json.dumps(plan(OFF, DIM))))
    env = make(LLMError("aus"), local(plan(OFF, DIM)), claude=claude)
    assert "gemerkt" in await env.say(WISH)
    assert env.only().status == "wish" and env.budget.blocked()
    assert await env.skills.intercept("Filmabend") is None  # läuft noch nicht
    assert "Soll ich das so speichern?" in await env.say("Bau den Skill Filmabend fertig")
    await env.say("Ja")
    assert env.only().status == "active"


async def test_bare_request_asks_for_the_description(make) -> None:  # type: ignore[no-untyped-def]
    env = make(local(plan(OFF, phrases=["ja"])))
    assert "Was soll der Skill tun" in await env.say("Erstelle einen neuen Skill")
    # Der Startsatz "ja" taugt nicht: Cat fragt nach einem anderen.
    assert "Mit welchem Satz" in await env.say("Er soll das Flurlicht ausmachen")
    assert "klingt wie ein Gerätebefehl" in await env.say("Flurlicht aus")
    assert "„Feierabend“" in await env.say("Feierabend")
    await env.say("Ja")
    assert env.only().phrases == ["Feierabend"]


async def test_delete_change_pause_and_explain_by_voice(make) -> None:  # type: ignore[no-untyped-def]
    env = make(local(plan(OFF, DIM)))
    env.save(plan(OFF))
    assert "Flurlicht ausschalten" in await env.say("Was macht der Skill Filmabend?")
    await env.say("Pausiere den Skill Filmabend")
    assert await env.skills.intercept("Filmabend") is None
    await env.say("Aktiviere den Skill Filmabend")
    answer = await env.say("Ändere den Skill Filmabend, die Stehlampe auch auf 20 Prozent")
    assert "20 %" in answer and len(env.only().steps) == 1  # erst nach dem Ja
    await env.say("Ja")
    assert len(env.only().steps) == 2
    assert "wirklich löschen" in await env.say("Lösche den Skill Filmabend")
    assert "behalte" in await env.say("Nein")
    await env.say("Lösche den Skill Filmabend")
    await env.say("Ja")
    assert env.skills.store.all() == []


# --- ausführen ---


async def test_conditions_weather_and_readings(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.state.widgets["weather"] = WidgetUpdate(
        id="weather", kind="weather", title="Wetter", status="ok", data={"label": "Regen"}
    )
    cold = {"do": "if", "left": "{t}", "op": "<", "right": "18", "then": [OFF], "else": [DIM]}
    env.save(
        plan(
            {"do": "get", "device": "Außentemperatur", "into": "t"},
            {"do": "weather"},
            cold,
            {"do": "say", "text": "{t} Grad, {wetter_lage}."},
        )
    )
    assert await env.say("Filmabend") == "17,5 Grad, Regen."
    assert env.house.sent == [("flur", "off")]


async def test_assistant_step_sets_timers_and_lists(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(
        plan(
            {"do": "assistant", "command": "Stell einen Tee-Timer auf 4 Minuten"},
            {"do": "assistant", "command": "Setz Tee auf die Einkaufsliste"},
        ),
        room="Küche",
    )
    reply = await env.say("Filmabend")
    assert "Tee-Timer läuft, 4 Minuten." in reply and "Einkaufsliste" in reply
    assert [(e.label, e.room) for e in env.state.assistant.clock.entries] == [("Tee", "Küche")]


async def test_assistant_step_reports_what_it_does_not_understand(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan({"do": "assistant", "command": "Starte einen Timer"}))  # die Dauer fehlt
    assert "nicht verstanden" in await env.say("Filmabend")
    assert not env.state.assistant.clock.entries


async def test_doors_still_need_a_confirmation_and_stop_the_skill(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan({"do": "set", "device": "Haustür", "command": "open"}, OFF))
    assert "Bestätigung" in await env.say("Filmabend")  # keine Oberfläche verbunden: abgelehnt
    assert env.house.sent == []


async def test_readonly_mode_blocks_skills_too(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan(OFF))
    env.state.devices._control = "readonly"
    assert "Steuern ist ausgeschaltet" in await env.say("Filmabend")
    assert env.house.sent == [] and env.only().last_error


async def test_long_waits_continue_in_the_background(make, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan({"do": "wait", "seconds": 0.05}, OFF, {"do": "say", "text": "Fertig."}))
    monkeypatch.setattr(service_module, "DETACH_AFTER_S", 0.01)
    spoken: list[tuple[str, str | None]] = []

    async def speak(text: str, room: str | None) -> None:
        spoken.append((text, room))

    env.skills.speak = speak
    assert "läuft im Hintergrund weiter" in await env.say("Filmabend", room="Küche")
    assert "läuft schon" in await env.say("Filmabend") and env.house.sent == []
    await asyncio.sleep(0.15)
    assert env.house.sent == [("flur", "off")] and spoken == [("Fertig.", "Küche")]
    assert env.state.chat[-1].text == "Fertig." and not env.only().waiting


async def test_stop_cancels_a_running_skill(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan({"do": "wait", "seconds": 60}, OFF))
    await env.say("Filmabend")
    assert "gestoppt" in await env.say("Stopp den Skill")
    assert not env.skills.is_running(env.only().id) and env.house.sent == []


async def test_restart_reports_interrupted_skills(make, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan({"do": "wait", "seconds": 60}, OFF))
    await env.say("Filmabend")
    await env.skills.stop()
    again = Env(tmp_path, [], None, 10)
    await again.skills.start()
    await again.skills.stop()
    assert "durch einen Neustart unterbrochen" in again.state.chat[-1].text
    assert again.house.sent == [] and not again.only().waiting


async def test_endless_work_is_cut_off(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    inner = {"do": "repeat", "times": 20, "steps": [OFF]}
    env.save(plan({"do": "repeat", "times": 20, "steps": [inner]}))
    assert "zu viele Schritte" in await env.say("Filmabend")
    assert len(env.house.sent) < MAX_ACTIONS


async def test_sandbox_down_is_reported(make) -> None:  # type: ignore[no-untyped-def]
    class Down:
        async def run(self, code: str, limit_s: int = 10) -> SandboxResult:
            raise SandboxError("Die Code-Sandbox läuft nicht.")

    env = make()
    env.save(plan({"do": "python", "code": "print(1)", "into": "x"}))
    env.skills._runner.sandbox = Down()
    assert "Sandbox läuft nicht" in await env.say("Filmabend")


# --- Auslöser ---


async def test_time_trigger_fires_once_on_the_right_day(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan(OFF, triggers=[{"kind": "time", "at": "07:00", "days": ["mi"]}]))
    wednesday = datetime(2026, 12, 23, 7, 0, 3).astimezone()
    before = wednesday - timedelta(seconds=10)
    env.skills.tick(before - timedelta(days=1), wednesday - timedelta(days=1))
    env.skills.tick(wednesday, wednesday + timedelta(seconds=10))
    await asyncio.sleep(0.05)
    assert env.house.sent == []
    env.skills.tick(before, wednesday)
    await asyncio.sleep(0.05)
    assert env.house.sent == [("flur", "off")]


async def test_device_trigger_fires_only_on_the_change(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    trigger = {"kind": "device", "device": "Haustür", "op": "==", "value": "offen"}
    env.save(plan(OFF, triggers=[trigger]))
    devices = env.state.devices
    for value in ("OPEN", "OPEN"):  # beim ersten Mal ist der Ausgangszustand unbekannt
        await devices.on_state_change("openhab", "Tuer", RawState(value))
    await asyncio.sleep(0.02)
    assert env.house.sent == []
    for value in ("CLOSED", "OPEN", "OPEN"):
        await devices.on_state_change("openhab", "Tuer", RawState(value))
    await asyncio.sleep(0.02)
    assert env.house.sent == [("flur", "off")]


async def test_runaway_trigger_is_paused(make, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    env = make()
    skill = env.save(plan({"do": "say", "text": "Hallo"}))
    monkeypatch.setattr(service_module, "AUTO_GAP_S", 0.0)
    for _ in range(service_module.AUTO_PER_HOUR + 1):
        env.skills._auto_start(skill)
        await asyncio.sleep(0.01)
    assert skill.status == "paused" and "pausiert" in env.state.chat[-1].text


async def test_background_speech_reaches_only_the_room(make) -> None:  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    from cat.main import _room_speaker

    heard: list[str] = []

    def announce(name: str) -> Any:
        async def play(text: str) -> bool:
            heard.append(f"{name}: {text}")
            return True

        return play

    state = make().state
    for satellite_id, room in (("a", "Küche"), ("b", "Bad")):
        state.satellites.links[satellite_id] = SimpleNamespace(announce=announce(room))
        satellite = SimpleNamespace(id=satellite_id, name="", room=room)
        state.satellites.satellites[satellite_id] = (satellite, "")
    device = SimpleNamespace(id="dot", name="Dot", room="Küche")
    dot = SimpleNamespace(device=device, connected=True, announce=announce("Echo"))
    state.esphome = SimpleNamespace(links={"dot": dot})
    speak = _room_speaker(state)
    await speak("Fertig", "küche")
    await speak("Fertig", None)
    assert sorted(heard) == ["Echo: Fertig", "Küche: Fertig"]
    state.assistant.house.quiet["Küche"] = None
    await speak("Leise", "Küche")
    assert "Leise" not in str(heard)


# --- Speicher und Schnittstelle ---


async def test_renamed_room_moves_with_the_skill(make) -> None:  # type: ignore[no-untyped-def]
    env = make()
    env.save(plan(OFF), room="Küche")
    env.skills.rename_room("küche", "Kochen")
    assert env.only().room == "Kochen"


def test_broken_file_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "skills.json"
    path.write_text("{kaputt", encoding="utf-8")
    store = SkillStore(path)
    store.put(Skill(name="Neu"))
    assert (tmp_path / "skills.json.kaputt").read_text(encoding="utf-8") == "{kaputt"


def test_api(settings, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient

    from cat.main import create_app
    from tests.conftest import PASSWORD

    settings = settings.model_copy(update={"data_dir": tmp_path})
    say = {"do": "say", "text": "Hallo"}
    skill = Skill.model_validate({"name": "Gruß", "phrases": ["Begrüßung"], "steps": [say]})
    SkillStore(settings.skills_file).put(skill)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/skills").status_code == 401
        client.post("/api/login", json={"password": PASSWORD})
        (row,) = client.get("/api/skills").json()
        assert row["steps"] == ["„Hallo“ sagen"] and row["status"] == "active"
        url = f"/api/skills/{skill.id}"
        assert client.post(f"{url}/run").json() == {"message": "Hallo"}
        assert client.patch(url, json={"enabled": False}).json()["status"] == "paused"
        assert "nicht aktiv" in client.post(f"{url}/run").json()["message"]
        assert client.delete(url, headers={"origin": "http://fremd"}).status_code == 403
        assert client.delete(url).json() == {"ok": True}
        assert client.get("/api/skills").json() == []
