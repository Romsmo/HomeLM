"""Aufseher-Modus über die echten WebSockets: Weboberfläche (/ws) und Sprache (/ws/voice).

`test_supervisor.py` prüft den Router direkt mit einer einzelnen Nachricht. Hier läuft der ganze
Weg mit echtem Verlauf (samt Fußzeile), Kurzbefehlen, Begriffen und Bestätigungsdialog. openHAB,
lokales Modell und Claude sind Attrappen, es wird nichts Echtes geschaltet.
"""

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from cat.agent.responder import build_responder
from cat.claude.bridge import ClaudeBridge, ClaudeResult
from cat.claude.budget import ClaudeBudget
from cat.claude.supervisor import instruction_conflict, may_switch
from cat.config import Settings
from cat.devices.commands import DeviceError
from cat.devices.models import DeviceSpec
from cat.devices.service import RawState
from cat.llm.base import TextDelta, ToolCall
from cat.main import create_app
from cat.memory.knowledge import cacheable
from tests.conftest import PASSWORD
from tests.fakes import FakeProvider
from tests.helpers import drain_replay
from tests.test_router import FakeClaude, fail, ok
from tests.test_supervisor import msgs, plan
from tests.test_voice import FakeStt, FakeVad, make_engine, stream


class House:
    """Simuliertes openHAB: merkt sich Befehle, die Gartenlampe ist kaputt."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def read(self, spec: DeviceSpec) -> RawState:
        return RawState("0" if spec.type == "shutter" else "OFF")

    async def send(self, spec: DeviceSpec, command: str) -> None:
        if spec.id == "gartenlampe":
            raise DeviceError("openHAB hat den Befehl abgelehnt (Fehler 500).")
        self.sent.append((spec.id, command))


class RepeatVad(FakeVad):
    """Erkennt nach jedem Zurücksetzen wieder Sprache (mehrere Äußerungen in einer Sitzung)."""

    def reset(self) -> None:
        super().reset()
        self.i = 0


DEVICES = [
    ("markise_nord", "Markise Nord", "shutter"),
    ("markise_ost", "Markise Ost", "shutter"),
    ("lichterkette", "Lichterkette", "light"),
    ("gartenlampe", "Gartenlampe", "light"),
    ("haustuer", "Haustür", "lock"),
]


class Cat:
    def __init__(self, app: Any, client: TestClient, house: House, stack: ExitStack[Any]) -> None:
        self.state = app.state.cat
        self.client, self.house = client, house
        self.stt: FakeStt = self.state.voice.stt
        self.ws = stack.enter_context(client.websocket_connect("/ws"))
        drain_replay(self.ws)
        self.voice = stack.enter_context(client.websocket_connect("/ws/voice"))
        assert json.loads(self.voice.receive_text())["type"] == "voice.ready"
        self.events: list[dict[str, Any]] = []

    def chat(self, text: str, approve: bool | None = None) -> str:
        """Nachricht in der Weboberfläche, Rückgabe: Text der Antwort. `approve`: Türdialog."""
        self.events = []
        self.ws.send_text(json.dumps({"type": "chat.message", "text": text}))
        while not self.events or self.events[-1] != {"type": "voice.state", "state": "idle"}:
            event = json.loads(self.ws.receive_text())
            self.events.append(event)
            if event["type"] == "confirm.request":
                answer = {"type": "confirm.response", "id": event["id"], "approved": approve}
                self.ws.send_text(json.dumps(answer))
        return "".join(
            e.get("delta", "") or (e["text"] if e.get("role") == "assistant" else "")
            for e in self.events
            if e["type"] in ("chat.delta", "chat.message")
        )

    def speak(self, text: str) -> str:
        """Gesprochene Äußerung über das Browser-Mikrofon, Rückgabe: vorgelesener Text."""
        self.stt.text = text
        self.voice.send_bytes(stream(40))
        reply = ""
        while True:
            message = self.voice.receive()
            if message.get("bytes") is not None:
                continue
            event = json.loads(message["text"])
            if event["type"] == "voice.reply":
                reply = event["text"]
            if event == {"type": "voice.state", "state": "idle"}:
                return reply


Make = Callable[..., Cat]


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Make]:
    with ExitStack() as stack:

        def factory(*steps: Any, claude: Any) -> Cat:
            settings = Settings(
                _env_file=None,  # type: ignore[call-arg]
                password=PASSWORD,  # type: ignore[arg-type]
                session_secret="x" * 32,  # type: ignore[arg-type]
                static_dir=None,
                data_dir=tmp_path,
                local_model="qwen-test",
                plugins="",
                sandbox=False,
                filler=False,
                reflect=False,
                summarize_sessions=False,
                device_control="full",
                responder="echo",
            )
            app = create_app(settings)
            state, house = app.state.cat, House()
            state.devices.settle_delay = 0
            state.devices.register_backend("openhab", house)
            state.devices.set_discovered(
                [
                    DeviceSpec(id=i, backend="openhab", item=i, name=n, room="Terrasse", type=t)  # type: ignore[arg-type]
                    for i, n, t in DEVICES
                ]
            )
            budget = ClaudeBudget(tmp_path / "usage.json", 10)
            state.responder = build_responder(state, FakeProvider(*steps), claude=(claude, budget))
            state.voice = make_engine()
            state.voice._vad_factory = lambda: RepeatVad([1.0] * 12)
            client = stack.enter_context(TestClient(app))
            assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
            return Cat(app, client, house, stack)

        yield factory


def local(line: str) -> list[TextDelta]:
    return [TextDelta(line)]


def switch(device: str, command: str) -> dict[str, Any]:
    return {"tool": "set_state", "args": {"device": device, "command": command}}


ASK = [ToolCall("c1", "ask_claude", {"question": "x"})]


# --- Fall 1: Übersteuern ---


def test_override_in_chat_shows_claude_in_the_header_and_footer(make: Make) -> None:
    claude = FakeClaude(plan(actions=[switch("Markise Ost", "down")]))
    cat = make(local("S|Sonnensegel Osten|down"), claude=claude)
    text = cat.chat("Mach das Sonnensegel Osten zu")
    assert cat.house.sent == [("markise_ost", "down")]
    assert text == "Okay, Markise Ost fährt runter.\n\n*Claude hat dabei geholfen*"
    names = [e["name"] for e in cat.events if e["type"] == "provider.state"]
    assert names == ["claude/sonnet", "qwen-test"]


def test_override_by_voice_speaks_no_footer(make: Make) -> None:
    claude = FakeClaude(plan(actions=[switch("Markise Ost", "down")]))
    cat = make(local("S|Sonnensegel Osten|down"), claude=claude)
    assert cat.speak("Hey Cat, mach das Sonnensegel Osten zu") == "Okay, Markise Ost fährt runter."
    assert cat.house.sent == [("markise_ost", "down")]


@pytest.mark.parametrize("approve", [True, False])
def test_claude_cannot_open_a_door_without_the_dialog(make: Make, approve: bool) -> None:
    claude = FakeClaude(plan(actions=[switch("Haustür", "unlock")]), ok("Nicht bestätigt."))
    cat = make(local("S|Eingangspforte|unlock"), claude=claude)
    cat.chat("Schließ bitte die Eingangspforte auf", approve=approve)
    assert any(e["type"] == "confirm.request" for e in cat.events)
    assert cat.house.sent == ([("haustuer", "unlock")] if approve else [])


def test_failed_action_is_not_reported_as_success(make: Make) -> None:
    claude = FakeClaude(
        plan(actions=[switch("Gartenlampe", "on")], say="Okay, die Partylampe ist an."),
        ok("Die Gartenlampe reagiert nicht."),
    )
    cat = make(local("S|Partylampe|on"), claude=claude)
    text = cat.chat("Mach die Partylampe an")
    assert cat.house.sent == []
    assert text.startswith("Die Gartenlampe reagiert nicht.")
    assert "abgelehnt (Fehler 500)" in claude.prompts[1]


def test_failed_action_in_the_last_round_is_reported_honestly(make: Make) -> None:
    step = plan(actions=[switch("Gartenlampe", "on")], say="Okay, die Partylampe ist an.")
    cat = make(local("S|Partylampe|on"), claude=FakeClaude(step, step, step, step))
    text = cat.chat("Mach die Partylampe an")
    assert text.startswith("Das hat leider nicht geklappt: openHAB hat den Befehl abgelehnt")


def test_ask_local_may_not_do_the_opposite(make: Make) -> None:
    claude = FakeClaude(plan(ask_local="Schalte die Lichterkette an"), ok("Das war falsch."))
    cat = make(local("S|Partylicht|off"), local("S|Lichterkette|on"), claude=claude)
    cat.chat("Mach das Partylicht aus")
    assert ("lichterkette", "on") not in cat.house.sent


@pytest.mark.parametrize(
    ("said", "told", "conflict"),
    [
        ("Mach das Partylicht aus", "Schalte die Lichterkette an", True),
        ("Mach das Partylicht aus", "Schalte die Lichterkette aus", False),
        ("Mach das Sonnensegel zu", "Fahre die Markise Ost hoch", True),
        ("Mach Schatten auf der Terrasse", "Fahre die Markise Ost runter", False),
        ("Mach es draußen gemütlich", "Schalte die Lichterkette an", False),
    ],
)
def test_instruction_conflict(said: str, told: str, conflict: bool) -> None:
    assert bool(instruction_conflict(said, told)) is conflict


# --- Fall 2: "Gemerkt" ---


def test_taught_term_is_announced_and_works_locally_afterwards(make: Make) -> None:
    claude = FakeClaude(
        plan(
            actions=[switch("Lichterkette", "on")],
            teach=[{"phrase": "Festbeleuchtung", "devices": ["Lichterkette"]}],
        )
    )
    cat = make(local("S|Festbeleuchtung|on"), local("S|Festbeleuchtung|off"), claude=claude)
    assert "Gemerkt: „Festbeleuchtung“ = Lichterkette." in cat.chat("Mach die Festbeleuchtung an")
    assert cat.chat("Mach die Festbeleuchtung aus") == "Okay, Lichterkette ist aus."
    assert cat.house.sent == [("lichterkette", "on"), ("lichterkette", "off")]
    assert len(claude.prompts) == 1  # beim zweiten Mal ohne Claude


# --- Fall 3: Rückfrage mit "ja" ---


def test_yes_by_voice_reaches_claude_and_switches(make: Make) -> None:
    claude = FakeClaude(
        ok("Meinst du die Markise Ost?"), plan(actions=[switch("Markise Ost", "down")])
    )
    cat = make(local("S|Sonnensegel|down"), ASK, claude=claude)
    assert cat.speak("Hey Cat, mach das Sonnensegel zu") == "Meinst du die Markise Ost?"
    cat.speak("Ja.")  # Gesprächsfenster: ohne Aktivierungsphrase
    assert cat.house.sent == [("markise_ost", "down")]


def test_yes_in_chat_reaches_claude_and_switches(make: Make) -> None:
    claude = FakeClaude(
        ok("Meinst du die Markise Ost?"),
        plan(actions=[switch("Markise Ost", "down")]),
        ok("Das durfte ich nicht."),
    )
    cat = make(local("S|Sonnensegel|down"), ASK, claude=claude)
    cat.chat("Mach das Sonnensegel zu")
    cat.chat("ja")
    assert cat.house.sent == [("markise_ost", "down")]


def test_yes_works_when_the_local_model_tries_itself(make: Make) -> None:
    claude = FakeClaude(
        ok("Meinst du die Markise Ost?"), plan(actions=[switch("Markise Ost", "down")])
    )
    retry = local("S|Markise Ost|down")
    cat = make(local("S|Sonnensegel|down"), retry, retry, claude=claude)
    cat.speak("Hey Cat, mach das Sonnensegel zu")
    cat.speak("Ja.")
    assert cat.house.sent == [("markise_ost", "down")]


def test_yes_answers_claudes_question_not_an_older_suggestion(make: Make) -> None:
    claude = FakeClaude(ok("Meinst du die Lichterkette?"), ok("Okay."))
    cat = make(local("S|Markise Nordost|down"), ASK, claude=claude)
    cat.chat("Mach die Markise Nordost zu")
    cat.chat("ja")
    assert cat.house.sent == []  # die Markisen hat Claude gar nicht angeboten
    assert cat.state.lexicon.listing() == []


def test_no_is_not_a_permission_to_switch() -> None:
    asked = [("user", "Es ist heiß"), ("assistant", "Soll ich die Markise runterfahren?")]
    assert not may_switch(msgs(*asked, ("user", "nein")))
    assert not may_switch(msgs(*asked, ("user", "bitte nicht")))
    assert may_switch(msgs(*asked, ("user", "ja bitte")))


# --- Fall 4: Claude nicht erreichbar ---


def unreachable() -> ClaudeBridge:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    return ClaudeBridge("http://bridge", transport=httpx.MockTransport(refuse))


@pytest.mark.parametrize("spoken", [False, True])
def test_unreachable_claude_keeps_the_question_and_yes_works(make: Make, spoken: bool) -> None:
    cat = make(local("S|Markise Nordost|down"), ASK, claude=unreachable())
    ask = cat.speak if spoken else cat.chat
    text = ask("Hey Cat, mach die Markise Nordost zu" if spoken else "Mach die Markise Nordost zu")
    assert "kenne ich nicht" in text and cat.house.sent == []
    ask("ja")
    assert cat.house.sent == [("markise_nord", "down"), ("markise_ost", "down")]
    assert "Claude-Brücke läuft nicht" in ask("Erkläre mir Quantenphysik")


def test_failure_after_work_names_the_reason_and_does_not_contradict(make: Make) -> None:
    look = {"tool": "list_devices", "args": {"query": "Markise"}}
    claude = FakeClaude(
        plan(actions=[switch("Markise Ost", "down"), look]), fail("limit", "Abo-Limit erreicht")
    )
    cat = make(local("S|Sonnensegel|down"), claude=claude)
    text = cat.chat("Mach das Sonnensegel zu")
    assert cat.house.sent == [("markise_ost", "down")] and "Markise Ost" in text
    assert "nichts gemacht" not in text and "Abo-Limit" in text


# --- Nebenbefunde ---


def test_device_states_are_never_answered_from_the_cache(make: Make) -> None:
    claude = FakeClaude(ok("Beide Markisen sind offen."), ok("Beide Markisen sind jetzt zu."))
    cat = make(ASK, ASK, claude=claude)
    question = "Welche Markisen gibt es und wie stehen sie?"
    cat.chat(question)
    assert "jetzt zu" in cat.chat(question)


def test_a_question_from_claude_is_not_knowledge() -> None:
    assert not cacheable("Wer hat das Lied geschrieben?", "Welches Lied meinst du denn genau?")


def test_reload_during_an_answer_still_shows_it(make: Make) -> None:
    class SlowClaude(FakeClaude):
        async def ask(self, prompt: str, system: str) -> ClaudeResult:
            while not cat.state.live_joined:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
            return await super().ask(prompt, system)

    cat = make(ASK, claude=SlowClaude(ok("Das ist die Antwort.")))
    cat.ws.send_text(json.dumps({"type": "chat.message", "text": "Erkläre mir Quantenphysik"}))
    while json.loads(cat.ws.receive_text())["type"] != "chat.delta":
        if cat.state.live is not None and not cat.state.live_joined:
            with cat.client.websocket_connect("/ws") as fresh:  # Seite neu geladen
                bubble = [e for e in drain_replay(fresh) if e["type"] == "chat.message"][-1]
                assert bubble["role"] == "assistant" and bubble["text"] == ""
                final: dict[str, Any] = {}
                while (event := json.loads(fresh.receive_text()))["type"] != "chat.done":
                    final = event if event["type"] == "chat.message" else final
                assert final["id"] == bubble["id"] == event["id"]
                assert final["text"].startswith("Das ist die Antwort.")
