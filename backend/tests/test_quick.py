"""Quick-Response: feste Sätze, Geräte ohne Modell, Python-Skripte und der Chat mit Claude."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cat.agent.responder import build_responder
from cat.claude.budget import ClaudeBudget
from cat.config import Settings
from cat.devices.models import DeviceSpec
from cat.dialog import handle_user_text
from cat.llm.base import TextDelta
from cat.main import create_app
from cat.quick.house import HouseParser
from cat.quick.model import Draft
from cat.quick.patterns import PatternError, Resolver, compile_pattern, match
from cat.quick.replies import Workshop, valid_variant
from cat.scripts.model import Script, ScriptError, params_of
from cat.skills.check import SkillError
from cat.skills.model import Plan
from cat.state import AppState
from tests.conftest import PASSWORD
from tests.fakes import FakeProvider
from tests.test_router import FakeClaude, ok
from tests.test_skills import House, LocalSandbox


def spec(id: str, name: str, kind: str, room: str) -> DeviceSpec:
    item = {"temp": "Temp", "tuer": "Tuer"}.get(id, id)
    return DeviceSpec(id=id, backend="openhab", item=item, name=name, room=room, type=kind)  # type: ignore[arg-type]


DEVICES = [
    spec("flur", "Flurlicht", "light", "Flur"),
    spec("kueche", "Deckenlampe Küche", "light", "Küche"),
    spec("steh", "Stehlampe", "dimmer", "Wohnzimmer"),
    spec("wz", "Wohnzimmer Licht", "light", "Wohnzimmer"),
    spec("rollo_wz", "Rollo Wohnzimmer", "shutter", "Wohnzimmer"),
    spec("rollo_roman", "Rollo Roman", "shutter", "Zimmer Roman"),
    spec("mark_n", "Markise Nord", "shutter", "Terrasse"),
    spec("mark_o", "Markise Ost", "shutter", "Terrasse"),
    spec("terrasse", "Terrassenlicht", "light", "Terrasse"),
    spec("heiz", "Heizung Bad", "thermostat", "Bad"),
    spec("tuer", "Haustür", "door", "Flur"),
    spec("temp", "Temperatur Bad", "sensor", "Bad"),
]


class Env:
    def __init__(self, path: Path, claude: FakeClaude | None = None, model: str = "MODELL") -> None:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            data_dir=path,
            local_model="qwen-test",
            plugins="",
            filler=False,
            quick=True,
        )
        self.state = AppState(settings)
        self.house = House()
        devices = self.state.devices
        devices.settle_delay = 0
        devices._control = "full"  # type: ignore[attr-defined]
        devices.register_backend("openhab", self.house)
        devices.set_discovered(list(DEVICES))
        self.budget = ClaudeBudget(path / "usage.json", 10)
        self.provider = FakeProvider(*[[TextDelta(model)] for _ in range(20)])
        self.state.responder = build_responder(
            self.state,
            provider=self.provider,
            claude=(claude, self.budget) if claude else None,  # type: ignore[arg-type]
        )
        self.state.scripts.sandbox = LocalSandbox()  # type: ignore[assignment]
        self.quick = self.state.quick

    async def say(self, text: str, **kwargs: Any) -> str:
        return (await handle_user_text(self.state, text, **kwargs)).text

    async def add(self, **fields: Any) -> Any:
        return await self.quick.save(Draft.model_validate(fields))

    @property
    def asked_model(self) -> bool:
        return bool(self.provider.calls)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


# --- Satzmuster ---


@pytest.mark.parametrize(
    ("pattern", "text", "values"),
    [
        ("Filmabend", "Filmabend!", {}),
        ("Filmabend", "Cat, bitte Filmabend", {}),
        ("wie (geht|gehts) [es] dir", "Wie gehts dir?", {}),
        ("Trinkgeld für {zahl} Euro", "Trinkgeld für zwanzig Euro", {"zahl": "20"}),
        (
            "wirf {zahl} würfel mit {zahl2} seiten",
            "Wirf 3 Würfel mit 8 Seiten",
            {"zahl": "3", "zahl2": "8"},
        ),
        (
            "sag {text} auf englisch",
            "Sag Guten Morgen, Oma auf Englisch",
            {"text": "Guten Morgen, Oma"},
        ),
        ("{zahl} % von {zahl2}", "10 Prozent von 50", {"zahl": "10", "zahl2": "50"}),
        ("(starte|spiel) [das] Küchenquiz", "Spiel Küchenquiz", {}),
    ],
)
def test_patterns_match(pattern: str, text: str, values: dict[str, str]) -> None:
    got = match(compile_pattern(pattern), text)
    assert got is not None and got.values == values


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        ("Filmabend", "Wann ist Filmabend"),
        ("Filmabend", "Nicht Filmabend"),
        ("Trinkgeld für {zahl} Euro", "Trinkgeld für alle Euro"),
        ("Party an", "Party aus"),
    ],
)
def test_patterns_need_the_whole_sentence(pattern: str, text: str) -> None:
    assert match(compile_pattern(pattern), text) is None
    assert match(compile_pattern(pattern), text, fuzzy=True) is None


def test_mishearing_is_tolerated_but_never_for_control_words() -> None:
    assert match(compile_pattern("Starte Weihnachtsmodus"), "Starte Weinachtsmodus") is None
    assert match(compile_pattern("Starte Weihnachtsmodus"), "Starte Weinachtsmodus", fuzzy=True)
    assert match(compile_pattern("alles einschalten"), "alles ausschalten", fuzzy=True) is None
    assert match(compile_pattern("Programm vierzehn"), "Programm vierzig", fuzzy=True) is None


@pytest.mark.parametrize("bad", ["sag {unsinn}", "(an|aus", "an]", "sag {text"])
def test_broken_patterns_explain_themselves(bad: str) -> None:
    with pytest.raises(PatternError):
        compile_pattern(bad)


def test_many_alternatives_do_not_hang() -> None:
    pattern = compile_pattern("[a|b] " * 40 + "{text} {text2} {text3} ende")
    assert match(pattern, "a " * 50, Resolver()) is None


# --- Geräte ohne Modell ---


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        ("Mach das Flurlicht an", [("flur", "on")]),
        ("Flurlicht aus", [("flur", "off")]),
        ("Flur Licht bitte ausschalten", [("flur", "off")]),
        ("Kannst du bitte das Licht im Flur anmachen?", [("flur", "on")]),
        ("Schalte das Licht in der Küche aus", [("kueche", "off")]),
        ("Mach auf der Terrasse das Licht an", [("terrasse", "on")]),
        ("Stehlampe auf 30 Prozent", [("steh", "30")]),
        ("Dimme die Stehlampe auf dreißig Prozent", [("steh", "30")]),
        ("Rollo Roman runter", [("rollo_roman", "down")]),
        ("Fahr das Rollo im Wohnzimmer auf 50 %", [("rollo_wz", "50")]),
        ("Öffne das Rollo Roman", [("rollo_roman", "up")]),
        ("Mach das Rollo Roman wieder zu", [("rollo_roman", "down")]),
        ("Schließe die Markisen", [("mark_n", "down"), ("mark_o", "down")]),
        ("Stell die Heizung im Bad auf 21 Grad", [("heiz", "21")]),
        ("Flurlicht und Stehlampe aus", [("flur", "off"), ("steh", "off")]),
        (
            "Alle Lichter aus",
            [
                ("flur", "off"),
                ("kueche", "off"),
                ("steh", "off"),
                ("terrasse", "off"),
                ("wz", "off"),
            ],
        ),
    ],
)
async def test_clear_commands_run_without_the_model(
    env: Env, text: str, sent: list[tuple[str, str]]
) -> None:
    reply = await env.say(text)
    assert sorted(env.house.sent) == sent, reply
    assert not env.asked_model


@pytest.mark.parametrize(
    "text",
    [
        "Mach das Licht an",  # welches?
        "Mach das Licht im Keller an",  # unbekannter Raum
        "Mach das Flurlicht grün an",
        "Flurlicht an, wenn es regnet",
        "Öffne die Haustür",  # hohes Risiko: nie über diesen Weg
        "Rollo Roman auf 21 Grad",
        "Öffne das Rollo Roman auf 30 Prozent",
        "Das Flurlicht ist an",
        "Ich hab nie gesagt, dass du das Flurlicht anmachen sollst",
        "Mach das Flurlicht an und die Musik aus",
        "Flurlicht hoch",
        "Schalte die Heizung Bad aus",
        "Mach das Rollo hoch",  # in welchem Raum?
        "Mach die Lampe von Oma an",
    ],
)
def test_unclear_commands_are_left_to_the_model(env: Env, text: str) -> None:
    assert HouseParser(env.state.devices).command(text, None) is None


async def test_room_of_the_satellite_counts(env: Env) -> None:
    await env.say("Mach das Licht an", room="Flur", channel="echo")
    assert env.house.sent == [("flur", "on")]


async def test_unclear_sentence_reaches_the_model(env: Env) -> None:
    assert await env.say("Warum ist der Himmel blau") == "MODELL"
    assert env.asked_model


async def test_states_are_answered_without_the_model(env: Env) -> None:
    env.house.states |= {"flur": "ON", "rollo_roman": "100", "mark_n": "0", "mark_o": "0"}
    assert await env.say("Ist das Flurlicht an?") == "Ja, Flurlicht ist an."
    assert await env.say("Ist das Licht im Flur aus?") == "Nein, Flurlicht ist an."
    assert await env.say("Ist das Rollo Roman offen?") == "Nein, Rollo Roman ist zu."
    assert await env.say("Sind die Markisen offen?") == "Ja, Markise Nord und Ost sind offen."
    assert not env.asked_model and not env.house.sent
    await env.state.devices.refresh_all()
    assert "Flurlicht ist an" in await env.say("Welche Lichter sind an?")


async def test_a_failed_command_is_not_reported_as_done(env: Env) -> None:
    env.state.devices._control = "readonly"  # type: ignore[attr-defined]
    reply = await env.say("Flurlicht an")
    assert "ausgeschaltet" in reply and "ist an" not in reply


async def test_undo_works_after_a_quick_command(env: Env) -> None:
    env.house.states["flur"] = "OFF"
    await env.state.devices.refresh_all()
    await env.say("Flurlicht an")
    await env.say("Mach das rückgängig")
    assert env.house.sent == [("flur", "on"), ("flur", "off")]


async def test_areas_can_be_switched_off(env: Env) -> None:
    await env.quick.save_builtin(["geraete", "auskunft"], True, {})
    assert await env.say("Flurlicht an") == "MODELL"
    assert await env.say("Wie spät ist es?") == "MODELL"
    with pytest.raises(SkillError):
        await env.quick.save_builtin(["zeit"], True, {})


# --- Eigene Einträge ---


async def test_own_entry_answers_and_acts(env: Env) -> None:
    await env.add(
        phrases=["Filmabend", "Zeit für einen Film"],
        replies=["Viel Spaß beim Film!"],
        steps=[{"do": "set", "device": "Flurlicht", "command": "off"}],
    )
    assert await env.say("Zeit für einen Film") == "Viel Spaß beim Film!"
    assert env.house.sent == [("flur", "off")]
    assert not env.asked_model
    assert env.quick.store.all()[0].uses == 1


async def test_reply_is_withheld_when_the_action_fails(env: Env) -> None:
    await env.add(
        phrases=["Filmabend"],
        replies=["Licht ist aus."],
        steps=[{"do": "set", "device": "Flurlicht", "command": "off"}],
    )
    env.state.devices._control = "readonly"  # type: ignore[attr-defined]
    reply = await env.say("Filmabend")
    assert "Licht ist aus" not in reply and "nicht geklappt" in reply


async def test_replies_alternate(env: Env) -> None:
    await env.add(
        phrases=["Erzähl was Nettes"], replies=["Du bist toll.", "Schön, dass du da bist."]
    )
    first, second = await env.say("Erzähl was Nettes"), await env.say("Erzähl was Nettes")
    assert first != second


async def test_device_placeholder(env: Env) -> None:
    await env.add(
        phrases=["Ruhezeit für {geraet}"],
        replies=["{geraet} schläft."],
        steps=[{"do": "set", "device": "{geraet}", "command": "off"}],
    )
    assert await env.say("Ruhezeit für das Flurlicht") == "Flurlicht schläft."
    assert env.house.sent == [("flur", "off")]


async def test_own_entry_goes_before_builtin_answers(env: Env) -> None:
    await env.add(phrases=["Wie spät ist es"], replies=["Zeit für Kaffee, {uhrzeit}."])
    assert (await env.say("Wie spät ist es?")).startswith("Zeit für Kaffee")


async def test_pending_question_goes_before_own_entries(env: Env) -> None:
    await env.add(phrases=["Zahnarzttermin"], replies=["Autsch."])
    asked = await env.say("Leere die Einkaufsliste")
    env.state.assistant.lists.lists["Einkaufsliste"] = ["Milch"]
    asked = await env.say("Leere die Einkaufsliste")
    assert asked.endswith("?") and env.state.assistant.asking("chat")
    await env.say("Ja")
    assert await env.say("Zahnarzttermin") == "Autsch."


@pytest.mark.parametrize(
    "fields",
    [
        {"phrases": ["ja"], "replies": ["x"]},
        {"phrases": ["{text}"], "replies": ["x"]},
        {"phrases": ["Filmabend"]},
        {"phrases": ["Filmabend"], "replies": ["{zahl} Uhr"]},
        {"phrases": ["Rate {zahl}", "Rate mal"], "replies": ["{zahl}"]},
        {"phrases": ["Filmabend"], "steps": [{"do": "set", "device": "Mond", "command": "on"}]},
        {"phrases": ["Filmabend"], "steps": [{"do": "script", "script": "Fehlt"}]},
    ],
)
async def test_bad_entries_are_refused(env: Env, fields: dict[str, Any]) -> None:
    with pytest.raises(SkillError):
        await env.add(**fields)


async def test_sentences_belong_to_one_entry_or_skill(env: Env) -> None:
    await env.add(phrases=["Filmabend"], replies=["Los."])
    with pytest.raises(SkillError, match="steht schon"):
        await env.add(phrases=["filmabend!"], replies=["Zwei."])
    plan = {"name": "Film", "phrases": ["Filmabend"], "steps": [{"do": "say", "text": "x"}]}
    with pytest.raises(SkillError, match="Quick-Response"):
        await env.state.skills.save_plan(Plan.model_validate(plan), None)


async def test_entries_survive_a_restart(env: Env, tmp_path: Path) -> None:
    await env.add(phrases=["Filmabend"], replies=["Los."])
    again = Env(tmp_path)
    assert await again.say("Filmabend") == "Los."


# --- Neue Formulierungen ---


def test_variants_must_keep_the_statement() -> None:
    sources = ["Okay, {geraet} ist aus."]
    assert valid_variant("- Alles klar, {geraet} ist jetzt aus.", sources)
    for bad in (
        "{geraet} ist an.",
        "Das Licht ist aus.",
        "{geraet} ist aus",
        "{geraet} ist nicht aus.",
        "{geraet} ist seit 5 Minuten aus.",
        "**{geraet}** ist aus.",
    ):
        assert valid_variant(bad, sources) is None, bad


async def test_workshop_writes_variants_only_when_idle(env: Env) -> None:
    entry = await env.add(phrases=["Filmabend"], replies=["Viel Spaß beim Film!"], creative=True)

    async def generate(prompt: str) -> str:
        if "Filmabend" in prompt or "filmabend" in prompt:
            return "Genieß den Film!\nDas Licht ist aus.\nGute Unterhaltung!"
        return ""

    busy = Workshop(env.quick.jobs, env.quick.store.save, generate, lambda: False)
    assert await busy.run_once() == []
    idle = Workshop(env.quick.jobs, env.quick.store.save, generate, lambda: True)
    for _ in range(2):
        await idle.run_once()
    stored = env.quick.store.get(entry.id)
    assert stored is not None and stored.variants == ["Genieß den Film!", "Gute Unterhaltung!"]
    assert env.quick.drop_variant(entry.id, "Gute Unterhaltung!")
    assert stored.banned == ["Gute Unterhaltung!"]


# --- Python-Skripte ---

DICE = """
def main(anzahl: int = 2, name: str = ""):
    augen = [3] * anzahl
    return {"text": f"{name} hat {sum(augen)}".strip(), "summe": sum(augen)}
"""


def test_script_parameters_come_from_the_signature() -> None:
    params = params_of("def main(ort: str, anzahl=3, laut: bool = True): pass")
    assert [(p.name, p.kind, p.required, p.default) for p in params] == [
        ("ort", "text", True, ""),
        ("anzahl", "zahl", False, "3"),
        ("laut", "janein", False, "ja"),
    ]
    for bad in (
        "def main(*a): pass",
        "def main(",
        "async def main(): pass",
        "def main(Größe): pass",
    ):
        with pytest.raises(ScriptError):
            params_of(bad)


async def test_script_gets_values_and_returns_them(env: Env) -> None:
    run = env.state.scripts.run
    got = await run(DICE, {"anzahl": "4", "name": "Roman"})
    assert got.text == "Roman hat 12" and got.fields["summe"] == "12"
    assert (await run("def main(a, b=1): return a / b", {"a": "5", "b": "2"})).text == "2.5"
    assert (await run("print('hallo', daten['x'])", {"x": "du"})).text == "hallo du"
    assert (await run("def main(t: str): return t", {"t": "'; import os #\"\\n"})).text
    with pytest.raises(ScriptError, match="braucht eine Zahl"):
        await run(DICE, {"anzahl": "viele"})
    with pytest.raises(ScriptError, match="fehlt"):
        await run("def main(a): return a", {})
    with pytest.raises(ScriptError, match=r"ZeroDivisionError.*Zeile 3"):
        await run("def main():\n    x = 0\n    return 1 / x", {})


async def test_script_in_quick_response_and_skill(env: Env) -> None:
    script = Script(name="Würfel", code=DICE)
    env.state.scripts.put(script)
    step = {"do": "script", "script": "Würfel", "args": {"anzahl": "{zahl}"}, "into": "wurf"}
    await env.add(
        phrases=["Wirf {zahl} Zauberwürfel"], replies=["Das macht {wurf_summe}."], steps=[step]
    )
    assert await env.say("Wirf fünf Zauberwürfel") == "Das macht 15."
    plan = {
        "name": "Glück",
        "phrases": ["Glücksspiel starten"],
        "steps": [{**step, "args": {"anzahl": 2}}, {"do": "say", "text": "Summe {wurf_summe}"}],
    }
    await env.state.skills.save_plan(Plan.model_validate(plan), None)
    assert await env.say("Glücksspiel starten") == "Summe 6"
    assert env.quick.users_of(script) == ["Wirf {zahl} zauberwuerfel", "Glück"]
    changed = script.model_copy(update={"code": "def main(seiten): return seiten"})
    assert env.quick.broken_by(changed) == ["Wirf {zahl} zauberwuerfel", "Glück"]


async def test_no_script_without_the_sandbox(env: Env) -> None:
    env.state.scripts.sandbox = None
    with pytest.raises(ScriptError, match="ausgeschaltet"):
        await env.state.scripts.run("print(1)", {})


# --- Chat mit Claude ---

PROPOSAL = {
    "antwort": "Bitte schön.",
    "skripte": [
        {"name": "Zufall", "code": "def main(n: int): return n * 2", "beispiel": {"n": "2"}}
    ],
    "eintraege": [
        {
            "name": "Doppelt",
            "phrases": ["Verdopple {zahl}"],
            "replies": ["Das sind {x}."],
            "steps": [{"do": "script", "script": "Zufall", "args": {"n": "{zahl}"}, "into": "x"}],
        }
    ],
}


async def chat(env: Env, text: str) -> None:
    env.state.coach.send(text)
    assert env.state.coach._task is not None
    await env.state.coach._task


async def test_claude_proposal_is_tried_and_waits_for_the_user(tmp_path: Path) -> None:
    broken = json.loads(json.dumps(PROPOSAL))
    broken["eintraege"][0]["steps"][0]["args"] = {"falsch": "1"}
    claude = FakeClaude(ok(json.dumps(broken)), ok(json.dumps(PROPOSAL)))
    env = Env(tmp_path, claude)
    await chat(env, "Bau mir einen Verdoppler")
    message = env.state.coach.messages[-1]
    assert message.proposal is not None and message.proposal.trials == {
        "Zufall": "4",
        "Doppelt": "Das sind 20.",
    }
    assert "falsch" in claude.prompts[1]  # der Fehler ging zurück
    assert env.budget.used_today == 1
    assert not env.quick.store.all() and not env.state.scripts.all()
    assert await env.state.coach.accept(message.id) == ["Zufall", "Doppelt"]
    assert await env.say("Verdopple 21") == "Das sind 42."
    with pytest.raises(SkillError):
        await env.state.coach.accept(message.id)


async def test_claude_changes_and_deletes_by_name(tmp_path: Path) -> None:
    answer = {
        "antwort": "Umgebaut.",
        "eintraege": [{"name": "Neu", "phrases": ["Filmabend"], "replies": ["B"]}],
        "loeschen": ["Alt"],
    }
    env = Env(tmp_path, FakeClaude(ok(json.dumps(answer))))
    await env.add(name="Alt", phrases=["Filmabend"], replies=["A"])
    await chat(env, "Mach es neu")
    await env.state.coach.accept(env.state.coach.messages[-1].id)
    assert [e.name for e in env.quick.store.all()] == ["Neu"]


async def test_chat_respects_the_daily_limit(tmp_path: Path) -> None:
    env = Env(tmp_path, FakeClaude())
    env.budget.limit = 0
    with pytest.raises(SkillError, match="abgeschaltet"):
        env.state.coach.send("Hallo")


async def test_prompt_fits_the_bridge(env: Env) -> None:
    from cat.quick.coach import Message
    from cat.quick.prompts import COACH_SYSTEM

    for i in range(60):
        await env.add(phrases=[f"Satz Nummer {i} Beispiel"], replies=["x" * 500])
        env.state.scripts.put(Script(name=f"S{i}", code="#" + "y" * 3000))
    env.state.coach.messages = [Message("user", "z" * 4000) for _ in range(12)]
    assert len(COACH_SYSTEM) <= 8000
    assert len(env.state.coach._prompt()) < 50_000


# --- Schnittstelle ---


@pytest.fixture
def web(settings: Settings, tmp_path: Path) -> Any:
    ready = settings.model_copy(update={"data_dir": tmp_path, "quick": True})
    app = create_app(ready)
    app.state.cat.scripts.sandbox = LocalSandbox()
    LocalSandbox.is_alive = lambda self: True  # type: ignore[attr-defined]
    with TestClient(app) as client:
        assert client.get("/api/quick").status_code == 401
        assert client.get("/api/scripts").status_code == 401
        assert client.get("/api/quick-chat").status_code == 401
        client.post("/api/login", json={"password": PASSWORD})
        yield client


def test_api_round_trip(web: TestClient) -> None:
    made = web.post("/api/scripts", json={"name": "Würfel", "code": DICE}).json()
    assert [p["name"] for p in made["params"]] == ["anzahl", "name"]
    entry = web.post(
        "/api/quick",
        json={
            "phrases": ["Glückswurf"],
            "replies": ["{ergebnis}"],
            "steps": [{"do": "script", "script": made["id"]}],
        },
    ).json()
    assert entry["does"] == ["das Skript Würfel ausführen"]
    assert web.post(f"/api/quick/{entry['id']}/run").json() == {"message": "hat 6"}
    assert web.post("/api/quick/test", json={"text": "Glückswurf"}).json()["stage"] == "quick"
    assert web.post("/api/quick/test", json={"text": "Wer war Goethe"}).json()["stage"] == "ki"
    assert web.delete(f"/api/scripts/{made['id']}").status_code == 409
    broken = web.put(
        f"/api/scripts/{made['id']}", json={"name": "Würfel", "code": "def main(pflicht): pass"}
    )
    assert broken.status_code == 409
    assert (
        web.patch(f"/api/quick/{entry['id']}", json={"enabled": False}).json()["enabled"] is False
    )
    assert web.delete(f"/api/quick/{entry['id']}").json() == {"ok": True}
    assert web.delete(f"/api/scripts/{made['id']}").json() == {"ok": True}
    trial = web.post("/api/scripts/run", json={"code": "def main(): return 1/0"}).json()
    assert trial["ok"] is False and "ZeroDivisionError" in trial["text"]
    assert web.post("/api/quick-chat", json={"text": "Hallo"}).status_code == 409
    fremd = web.post("/api/quick", json={}, headers={"origin": "https://boese.example"})
    assert fremd.status_code in (403, 422)


def test_api_edits_builtin_replies_and_skills(web: TestClient) -> None:
    body = {"off": ["wetter"], "creative": False, "replies": {"on": ["{geraet} leuchtet."]}}
    view = web.put("/api/quick/builtin", json=body).json()
    assert next(r for r in view["replies"] if r["kind"] == "on")["texts"] == ["{geraet} leuchtet."]
    bad = {**body, "replies": {"on": ["{zahl}"]}}
    assert web.put("/api/quick/builtin", json=bad).status_code == 409
    plan = {"name": "Gruß", "phrases": ["Grüß alle"], "steps": [{"do": "say", "text": "Hallo"}]}
    skill = web.post("/api/skills", json=plan).json()
    plan["steps"][0]["text"] = "Moin"
    assert web.put(f"/api/skills/{skill['id']}", json=plan).json()["steps"] == ["„Moin“ sagen"]
    assert web.post(f"/api/skills/{skill['id']}/run").json() == {"message": "Moin"}


async def test_long_running_entry_goes_to_the_background(env: Env) -> None:
    await env.add(
        phrases=["Warteprobe"], replies=["Fertig."], steps=[{"do": "wait", "seconds": 60}]
    )
    reply = await asyncio.wait_for(env.say("Warteprobe"), 5)
    assert "im Hintergrund" in reply
    await env.state.skills.stop()
