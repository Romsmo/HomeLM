"""Claude als Aufseher: Plan-Protokoll, Sicherungen und Ablauf mit mehreren Runden."""

import json
from pathlib import Path
from typing import Any

import pytest

from cat.claude.plan import MAX_ACTIONS, parse_step
from cat.claude.supervisor import may_switch
from cat.claude.text import FOOTER_ASSIST, FOOTER_PREFIX
from cat.devices.models import DeviceSpec
from cat.devices.service import RawState
from cat.llm.base import TextDelta, ToolCall
from cat.ws.protocol import ChatMessage
from tests.fakes import FakeProvider
from tests.test_router import Env, FakeClaude, fail, ok

# --- Plan lesen ---


def test_plain_text_is_an_answer_not_a_plan() -> None:
    assert parse_step("Die Hauptstadt von Australien ist Canberra.") is None
    assert parse_step("Setze {x} ein, dann klappt es.") is None
    assert parse_step('{"unbekannt": 1}') is None  # JSON ohne eines der bekannten Felder
    assert parse_step('{"actions": [') is None  # unvollständig


def test_json_plan_with_all_fields() -> None:
    text = json.dumps(
        {
            "actions": [
                {"tool": "set_state", "args": {"device": "Markise Nord", "command": "down"}}
            ],
            "ask_local": "Schalte das Licht an",
            "teach": [{"phrase": "Sonnenschutz", "devices": ["Markise Nord", "Markise Ost"]}],
            "say": "Erledigt.",
        }
    )
    step = parse_step(text)
    assert step is not None and step.acts
    assert step.actions[0].tool == "set_state" and step.actions[0].args["command"] == "down"
    assert step.ask_local == "Schalte das Licht an"
    assert step.teach[0].phrase == "Sonnenschutz" and len(step.teach[0].devices) == 2
    assert step.say == "Erledigt."


def test_plan_in_code_fence_and_with_junk_after_it() -> None:
    fenced = '```json\n{"say": "Hallo"}\n```'
    assert parse_step(fenced) is not None and parse_step(fenced).say == "Hallo"  # type: ignore[union-attr]
    trailing = parse_step('{"say": "Hallo {Welt}"} und noch etwas')
    assert trailing is not None and trailing.say == "Hallo {Welt}"


def test_plan_is_limited_and_malformed_parts_are_dropped() -> None:
    many = {"actions": [{"tool": "get_state", "args": {"device": f"d{i}"}} for i in range(20)]}
    assert len((parse_step(json.dumps(many)) or parse_step("{}")).actions) == MAX_ACTIONS  # type: ignore[union-attr]
    odd = {
        "actions": [{"tool": 5}, "x", {"tool": "get_state", "args": 3}],
        "teach": [{"phrase": 1}],
    }
    step = parse_step(json.dumps(odd))
    assert step is not None and step.actions == [] and step.teach == []


# --- Wann darf geschaltet werden ---


def msgs(*pairs: tuple[str, str]) -> list[ChatMessage]:
    return [ChatMessage(id=str(i), role=r, text=t, ts=0.0) for i, (r, t) in enumerate(pairs)]  # type: ignore[arg-type]


def test_may_switch_only_when_the_user_asked_for_it() -> None:
    assert may_switch(msgs(("user", "Schließe die Markise")))
    assert not may_switch(msgs(("user", "Ist die Markise offen?")))
    assert not may_switch(msgs(("user", "Die Markise ist offen")))
    yes = msgs(("user", "Es ist heiß"), ("assistant", "Soll ich die Markise runterfahren?"))
    assert not may_switch(yes)  # ohne Antwort des Nutzers nie
    assert may_switch([*yes, ChatMessage(id="9", role="user", text="ja", ts=0.0)])
    long = [
        *yes,
        ChatMessage(
            id="9", role="user", text="ja aber nur wenn es wirklich sehr heiß wird", ts=0.0
        ),
    ]
    assert not may_switch(long)


# --- Ablauf mit Claude ---


class Sent:
    def __init__(self) -> None:
        self.commands: list[tuple[str, str]] = []

    async def read(self, spec: DeviceSpec) -> RawState:
        return RawState("0")

    async def send(self, spec: DeviceSpec, command: str) -> None:
        self.commands.append((spec.item, command))


@pytest.fixture
def make(tmp_path: Path):  # type: ignore[no-untyped-def]
    def factory(*steps: Any, claude: FakeClaude, limit: int = 10) -> tuple[Env, Sent]:
        env = Env(tmp_path, FakeProvider(*steps), claude, limit)
        sent = Sent()
        devices = env.state.devices
        devices._control = "full"  # type: ignore[attr-defined]
        devices.register_backend("openhab", sent)  # type: ignore[arg-type]
        devices.set_discovered(
            [
                DeviceSpec(
                    id=f"markise_{name.lower()}",
                    backend="openhab",
                    item=f"Markise_{name}",
                    name=f"Markise {name}",
                    room="Terrasse",
                    type="shutter",
                )
                for name in ("Nord", "Ost")
            ]
        )
        return env, sent

    return factory


def plan(**fields: Any) -> Any:
    return ok(json.dumps(fields))


ASK = [ToolCall("c1", "ask_claude", {"question": "Markise zu"})]


async def test_claude_executes_tools_and_overrides_the_local_model(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(actions=[{"tool": "set_state", "args": {"device": "Markise Nord", "command": "down"}}])
    )
    env, sent = make(ASK, claude=claude)
    text = await env.ask("Schließe bitte die Markise Nord")
    assert sent.commands == [("Markise_Nord", "down")]
    assert "Markise Nord" in text and text.endswith(FOOTER_ASSIST)
    assert len(claude.prompts) == 1  # reine Schaltung gelungen: keine zweite Runde nötig
    assert env.budget.used_today == 1
    assert "Gerätekatalog" in claude.prompts[0] and "Markise Ost" in claude.prompts[0]
    assert "set_state(" in claude.prompts[0]  # Claude kennt Cats Werkzeuge
    sources = {(e["tool"], e["source"]) for e in env.audit_lines()}
    assert ("set_state", "claude") in sources and ("claude_supervisor_round", "claude") in sources


async def test_claude_may_not_switch_when_the_user_only_asked_a_question(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(
            actions=[{"tool": "set_state", "args": {"device": "Markise Nord", "command": "down"}}]
        ),
        ok("Das weiß ich nicht, ich habe nichts geschaltet."),
    )
    env, sent = make(ASK, claude=claude)
    text = await env.ask("Ist die Markise Nord offen?")
    assert sent.commands == []  # das Backend erzwingt es, nicht der Prompt
    assert "Abgelehnt" in claude.prompts[1]
    assert text.startswith("Das weiß ich nicht")


async def test_claude_gets_results_back_and_continues(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(actions=[{"tool": "list_devices", "args": {"query": "Markise"}}]),
        plan(actions=[{"tool": "set_state", "args": {"device": "Markise Ost", "command": "down"}}]),
    )
    env, sent = make(ASK, claude=claude)
    text = await env.ask("Fahr die Markise Ost runter")
    assert sent.commands == [("Markise_Ost", "down")]
    assert "list_devices" in claude.prompts[1] and "Markise Ost" in claude.prompts[1]
    assert "Runde 1" in claude.prompts[1]
    assert len(claude.prompts) == 2 and env.budget.used_today == 1  # Runden zählen als eine Frage
    assert "Gerät" not in text.split("\n")[0] or "Markise" in text  # nur die letzte Runde antwortet


async def test_claude_prompts_the_local_model_in_the_background(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(plan(ask_local="Fahr die Markise Nord runter."))
    env, sent = make(ASK, [TextDelta("S|Markise Nord|down")], claude=claude)
    text = await env.ask("Mach mal Schatten auf der Terrasse, Markise Nord runter")
    assert sent.commands == [("Markise_Nord", "down")]
    assert text.endswith(FOOTER_ASSIST)
    entries = [e for e in env.audit_lines() if e["tool"] == "claude_prompts_local"]
    assert entries and entries[0]["params"]["instruction"].startswith("Fahr die Markise")


async def test_claude_teaches_cat_a_term(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(
            teach=[{"phrase": "Sonnenschutz", "devices": ["Markise Nord", "Markise Ost"]}],
            actions=[{"tool": "set_state", "args": {"device": "Markise Nord", "command": "down"}}],
        )
    )
    env, sent = make(ASK, claude=claude)
    text = await env.ask("Mach den Sonnenschutz zu")
    term = env.state.lexicon.lookup("Sonnenschutz")
    assert term is not None and len(term.ids) == 2
    assert "Gemerkt" in text and "Sonnenschutz" in text
    assert sent.commands == [("Markise_Nord", "down")]


async def test_teach_with_unknown_device_is_refused_and_reported_back(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(teach=[{"phrase": "Zauberlicht", "devices": ["Gibt es nicht"]}]),
        ok("Das Gerät kenne ich nicht."),
    )
    env, _ = make(ASK, claude=claude)
    await env.ask("Mach das Zauberlicht an")
    assert env.state.lexicon.lookup("Zauberlicht") is None
    assert "teach:" in claude.prompts[1]


async def test_rounds_are_limited(make) -> None:  # type: ignore[no-untyped-def]
    step = plan(actions=[{"tool": "get_state", "args": {"device": "Markise Nord"}}])
    claude = FakeClaude(step, step, step, step, step)
    env, _ = make(ASK, claude=claude)
    await env.ask("Wie steht die Markise Nord?")
    assert len(claude.prompts) == env.state.settings.claude_max_rounds
    assert "letzte Runde" in claude.prompts[-1]


async def test_unknown_tool_is_refused(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(actions=[{"tool": "ask_claude", "args": {"question": "x"}}]), ok("Geht nicht.")
    )
    env, _ = make(ASK, claude=claude)
    await env.ask("Mach etwas Schwieriges")
    assert "nicht erlaubt" in claude.prompts[1]


async def test_local_model_stuck_on_unknown_device_goes_to_claude(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(actions=[{"tool": "set_state", "args": {"device": "Markise Ost", "command": "down"}}])
    )
    env, sent = make([TextDelta("S|Sonnensegel Osten|down")], claude=claude)
    text = await env.ask("Mach das Sonnensegel Osten zu")
    assert sent.commands == [("Markise_Ost", "down")]  # Claude hat es gelöst, ohne Rückfrage
    assert text.endswith(FOOTER_ASSIST)
    (entry,) = [e for e in env.audit_lines() if e["tool"] == "claude_escalation"]
    assert entry["params"]["reason"] == "stuck" and entry["params"]["supervised"] is True


async def test_stuck_without_claude_budget_keeps_the_original_question(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude()
    env, sent = make([TextDelta("S|Sonnensegel Osten|down")], claude=claude, limit=0)
    text = await env.ask("Mach das Sonnensegel Osten zu")
    assert sent.commands == [] and claude.prompts == []
    assert "kenne" in text.lower() or "Meinst du" in text  # die übliche Rückfrage von Cat


async def test_claude_failing_after_some_work_reports_both(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(
        plan(
            actions=[
                {"tool": "set_state", "args": {"device": "Markise Nord", "command": "down"}},
                {"tool": "list_devices", "args": {"query": "Markise"}},
            ]
        ),
        fail("limit", "Abo-Limit erreicht"),
    )
    env, sent = make(ASK, claude=claude)
    text = await env.ask("Fahr die Markise Nord runter und sag mir die anderen")
    assert sent.commands == [("Markise_Nord", "down")]
    assert "Markise Nord" in text and "Abo-Limit" in text
    assert env.budget.blocked() is not None  # Claude ruht jetzt


async def test_plain_claude_answer_still_works_and_is_cached(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(ok("Canberra."))
    env, _ = make([ToolCall("c1", "ask_claude", {"question": "Hauptstadt"})], claude=claude)
    text = await env.ask("Was ist die Hauptstadt von Australien?")
    assert text == "Canberra." + FOOTER_PREFIX


async def test_one_named_awning_is_not_the_whole_group(make) -> None:  # type: ignore[no-untyped-def]
    """Regression: "Markise Ost" wurde als "alle Markisen" gelesen, weil "Ost" zu kurz war."""
    env, _ = make(claude=FakeClaude())
    devices = env.state.devices
    assert [s.name for s in devices.resolve_many("Markise Ost", control=True)] == ["Markise Ost"]
    assert len(devices.resolve_many("die Markisen", control=True)) == 2
    assert len(devices.resolve_many("alle Markisen", control=True)) == 2


async def test_supervisor_prompt_replaces_the_old_cannot_control_rule(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(ok("Hallo."))
    env, _ = make(ASK, claude=claude)
    await env.ask("Hallo Cat, erkläre mir etwas Schwieriges")
    system = claude.systems[0]
    assert "nichts steuern" not in system and "Aufseher" in system
    assert "Rundenprotokoll" not in system  # nur, was wir wirklich schicken


async def test_catalog_shows_readable_shutter_states(make) -> None:  # type: ignore[no-untyped-def]
    claude = FakeClaude(ok("Hallo."))
    env, _ = make(ASK, claude=claude)
    env.state.devices.seed_states(
        "openhab", {"Markise_Nord": RawState("0"), "Markise_Ost": RawState("40")}
    )
    await env.ask("Hallo Cat, erkläre mir etwas Schwieriges")
    assert "Markise Nord | Terrasse | shutter | offen" in claude.prompts[0]
    assert "40 Prozent zu" in claude.prompts[0]
    assert "teach" in claude.systems[0]
