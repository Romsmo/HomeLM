"""Chat vom 11.12.2026: Szenarien, "alle Rollos", Gruppen aus openHAB, "get_weather" als Antwort,
"Mit X meine ich ..., merke das" und "ja, das meine ich". Die Items stammen aus dem echten openHAB.
"""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from cat.agent.loop import _typed_calls
from cat.agent.tools import Tool, ToolContext, ToolRegistry
from cat.audit import AuditLog
from cat.devices.allowlist import parse_allowlist
from cat.devices.confirm import ConfirmManager
from cat.devices.discovery import DiscoverConfig, discover_groups, discover_openhab
from cat.devices.models import DeviceSpec
from cat.devices.scenes import discover_scenes, match_scenes
from cat.devices.service import DeviceService, RawState, Suggestion
from cat.devices.tools import build_device_tools
from cat.intents.fillers import FillerBank
from cat.intents.lexicon import Lexicon
from cat.intents.scenes import SceneService
from cat.intents.teach import TeachService
from cat.memory.service import MemoryService
from cat.people.service import PeopleService
from cat.people.store import PeopleStore
from cat.stage.store import StageStore


def item(name: str, type_: str, label: str | None = None, groups: list[str] | None = None,
         tags: list[str] | None = None, state: str | None = "NULL") -> dict[str, Any]:  # fmt: skip
    return {
        "name": name,
        "type": type_,
        "label": label if label is not None else name,
        "groupNames": groups or [],
        "tags": tags or [],
        "state": state,
    }


def house_items() -> list[dict[str, Any]]:
    items = [
        item("outside", "Group", "Aussenbereich", [], ["Location"]),
        item("groupChristmasLights", "Group", "Weihnachtsbeleuchtung", ["outside"], ["Location"]),
        item("Lichterketten", "Group", "Lichterketten", ["groupChristmasLights"], ["Equipment"]),
        item("Lichterketten_Betrieb", "Switch", "Betrieb", ["Lichterketten"], ["Power"], "ON"),
        item("Smart_Plug_Eckdose", "Group", "Smart Plug Eckdose", ["groupChristmasLights"]),
        item("Smart_Plug_Eckdose_Betrieb", "Switch", "Betrieb", ["Smart_Plug_Eckdose"], [], "OFF"),
        item(
            "switch_ChristmasLightsTimer",
            "Switch",
            "Zeitschaltung Weichnachtsbeleuchtung",
            ["groupChristmasLights"],
            [],
            "ON",
        ),
        item("room_child1", "Group", "Romans Zimmer", [], ["Location"]),
        item("Rollo_Roman", "Group", "Rollo Roman", ["room_child1"], ["Equipment"]),
        item(
            "Rollo_Roman_Control",
            "Rollershutter",
            "Rollo_Roman_Control",
            ["Rollo_Roman"],
            [],
            "100",
        ),
        item(
            "Rollo_Roman_Romans_Zimmer__Control",
            "Rollershutter",
            "Romans Rollo",
            ["room_child1"],
            ["Blinds"],
        ),
        item("room_child2", "Group", "Marius Zimmer", [], ["Location"]),
        item("Rollo_Marius", "Group", "Rollo Marius", ["room_child2"], ["Equipment"]),
        item(
            "Rollo_Marius_Control",
            "Rollershutter",
            "Rollo_Marius_Control",
            ["Rollo_Marius"],
            [],
            "100",
        ),
        item(
            "Rollo_Marius_Marius_Zimmer__Control",
            "Rollershutter",
            "Marius Rollo",
            ["room_child2"],
            ["Blinds"],
        ),
        item("stairs", "Group", "Treppenhaus", [], ["Location"]),
        item("Rollo_Treppenhaus", "Group", "Rollo Treppenhaus", ["stairs"], ["Equipment"]),
        item(
            "Rollo_Treppenhaus_Control",
            "Rollershutter",
            "Rollo_Treppenhaus_ Control",
            ["Rollo_Treppenhaus"],
            [],
            "100",
        ),
        item(
            "Rollo_Treppenhaus_Treppenhaus__Control",
            "Rollershutter",
            "Treppenrollo",
            ["stairs"],
            ["Equipment"],
        ),
        item("hueterracelamps", "Group", "Terrassenlicht", ["outside"], ["Terrace"]),
        item(
            "Aussenbeleuchtung_Schalter",
            "Switch",
            "Terrassenlicht Schalter",
            ["hueterracelamps"],
            ["Light", "Control"],
            "ON",
        ),
        item("terrace_color_scenario", "Group", "Gruppe Farbszenarios Terassenlicht", ["outside"]),
    ]
    names = ["Gemalter Himmel", "Inselwärme", "Bernsteinblüte", "Standard"]
    for n, name in enumerate(names, start=1):
        items.append(
            item(
                f"TL_Scenario_Name{n}",
                "String",
                f"Terrassenlicht Szenario {n} Name ",
                ["terrace_color_scenario"],
                ["Point"],
                name,
            )
        )
        items.append(
            item(
                f"Trig_TL_Scenario{n}",
                "Switch",
                f"Trigger Terrassenlicht Szenario {n} speichern ",
                [],
                [],
                "NULL",
            )
        )
        prefix = (
            "Tri_Recall_TL_Scenario1" if n == 1 else f"Trig_Recall_TL_Scenario{n}"
        )  # Tippfehler im Haus
        items.append(
            item(prefix, "Switch", f"Trigger Wiederherstellen Szenario {n}", [], [], "OFF")
        )
    return items


class FakeBackend:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def read(self, spec: DeviceSpec) -> RawState:
        return RawState("100")

    async def send(self, spec: DeviceSpec, command: str) -> None:
        self.sent.append((spec.item, command))


class House:
    def __init__(self, tmp_path: Path, control: str = "full") -> None:
        async def emit(_: object) -> None: ...

        self.items = house_items()
        self.backend = FakeBackend()
        self.service = DeviceService(
            parse_allowlist("devices: []\n"),
            control,  # type: ignore[arg-type]
            emit,
            AuditLog(tmp_path / "a.jsonl"),
            ConfirmManager(emit, lambda: True, timeout_s=0.2),
        )
        self.service.settle_delay = 0
        self.service.register_backend("openhab", self.backend)
        found = discover_openhab(self.items, DiscoverConfig(enabled=True))
        self.service.set_discovered([d.spec for d in found])
        self.service.seed_states(
            "openhab",
            {str(i["name"]): RawState(None if i["state"] == "NULL" else str(i["state"]))
             for i in self.items},
        )  # fmt: skip
        self.service.set_groups(discover_groups(self.items, found))
        self.service.scenes.set(discover_scenes(self.items))
        self.started: list[str] = []

        async def trigger(scene: Any) -> None:
            self.started.append(scene.trigger)

        self.service.trigger_scene = trigger
        self.lexicon = Lexicon(tmp_path / "lexicon.json")
        self.service.lexicon = self.lexicon
        self.teach = TeachService(
            self.service,
            self.lexicon,
            FillerBank(tmp_path / "fillers.json"),
            MemoryService(tmp_path / "memory", tmp_path / "sessions"),
            AuditLog(tmp_path / "teach.jsonl"),
        )
        self.scenes = SceneService(self.service, AuditLog(tmp_path / "scene.jsonl"))
        tools = {t.name: t for t in build_device_tools(self.service)}
        self.tools = tools

    def ctx(self, text: str) -> ToolContext:
        ctx = ToolContext(emit=lambda _: asyncio.sleep(0), stage=StageStore())  # type: ignore[arg-type]
        ctx.user_text = text
        return ctx


# --- Szenarien ---


def test_scenes_are_found_with_their_recall_switch() -> None:
    scenes = discover_scenes(house_items())
    assert [(s.number, s.name) for s in scenes] == [
        (1, "Gemalter Himmel"),
        (2, "Inselwärme"),
        (3, "Bernsteinblüte"),
        (4, "Standard"),
    ]
    assert scenes[0].trigger == "Tri_Recall_TL_Scenario1"  # trotz Tippfehler im Item-Namen
    assert scenes[1].trigger == "Trig_Recall_TL_Scenario2"
    assert all("speichern" not in s.trigger and "Trig_TL" not in s.trigger for s in scenes)
    assert scenes[0].area == "Terrassenlicht"


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("Schalte bitte bei der Terrasse das Szenario Gemahlte Himmel ein.", 1),
        ("mach auf der terrasse gemalter himmel an", 1),
        ("mach beim terrassenlicht „gemalten himmel“ an", 1),
        ("Mach auf der Terrasse Inselwärme an.", 2),
        ("Kannst du das Szenario Inselgärme finden?", 2),
        ("Szenario 3 an", 3),
    ],
)
def test_scene_names_match_despite_typos(text: str, number: int) -> None:
    found = match_scenes(discover_scenes(house_items()), text)
    assert [s.number for s in found] == [number]


def test_a_single_common_word_does_not_start_a_scene() -> None:
    scenes = discover_scenes(house_items())
    assert match_scenes(scenes, "Das ist heute ein Standard Tag") == []
    assert [s.number for s in match_scenes(scenes, "Mach Standard an auf der Terrasse")] == [4]


async def test_a_scene_command_starts_the_rule_trigger(tmp_path: Path) -> None:
    h = House(tmp_path)
    reply = await h.scenes.intercept("Mach auf der Terrasse Gemalter Himmel an")
    assert h.started == ["Tri_Recall_TL_Scenario1"]
    assert reply is not None and "Gemalter Himmel" in reply and "gestartet" in reply
    assert h.backend.sent == []  # kein einzelnes Licht wurde geschaltet


async def test_scene_questions_are_answered_and_start_nothing(tmp_path: Path) -> None:
    h = House(tmp_path)
    reply = await h.scenes.intercept("Welches Szenario ist gemalter Himmel?")
    assert reply is not None and "Szenario 1" in reply
    reply = await h.scenes.intercept("Kannst du das Szenario Inselgärme finden?")
    assert reply is not None and "Inselwärme" in reply
    listing = await h.scenes.intercept("Welche Szenarien gibt es?")
    assert listing is not None and "Bernsteinblüte" in listing and "Standard" in listing
    # Fragen nach einer Schaltung beantwortet das Modell mit Werkzeugen, nicht dieser Dienst.
    assert await h.scenes.intercept("hast du gemalter himmel angemacht?") is None
    assert h.started == []


async def test_scene_off_is_not_guessed(tmp_path: Path) -> None:
    h = House(tmp_path)
    reply = await h.scenes.intercept("Mach Gemalter Himmel aus")
    assert h.started == [] and reply is not None and "einschalten" in reply


async def test_scenes_need_full_control(tmp_path: Path) -> None:
    h = House(tmp_path, control="readonly")
    reply = await h.scenes.intercept("Mach auf der Terrasse Gemalter Himmel an")
    assert h.started == [] and reply is not None and "ausgeschaltet" in reply


async def test_no_scenes_no_interception(tmp_path: Path) -> None:
    h = House(tmp_path)
    h.service.scenes.set([])
    assert await h.scenes.intercept("Mach auf der Terrasse Gemalter Himmel an") is None


# --- Gruppen aus openHAB und "alle Rollos" ---


def test_an_openhab_group_is_a_name_for_its_controllable_items(tmp_path: Path) -> None:
    h = House(tmp_path)
    group = h.service.resolve_many("Weihnachtsbeleuchtung außen", control=True)
    assert {s.item for s in group} == {"Lichterketten_Betrieb", "Smart_Plug_Eckdose_Betrieb"}
    # Die Zeitschaltung gehört nicht dazu: "aus" soll Lichter ausschalten, nicht den Timer.


def test_big_groups_are_never_a_command_for_everything(tmp_path: Path) -> None:
    h = House(tmp_path)
    assert h.service.group_for("Aussenbereich") == []  # zu viele Items / kein Sammelwort


async def test_christmas_lights_off_in_one_command(tmp_path: Path) -> None:
    h = House(tmp_path)
    text = "schalte die weihnachtsbeleuchtung außen aus"
    await h.tools["set_state"].handler(
        {"device": "Weihnachtsbeleuchtung Außen", "command": "off"}, h.ctx(text)
    )
    assert {i for i, _ in h.backend.sent} == {"Lichterketten_Betrieb", "Smart_Plug_Eckdose_Betrieb"}
    assert all(c == "off" for _, c in h.backend.sent)


async def test_all_rollos_means_all_across_rooms(tmp_path: Path) -> None:
    h = House(tmp_path)
    group = h.service.resolve_many("alle Rollos", control=True)
    assert len(group) == 3
    out = await h.tools["get_state"].handler(
        {"device": "alle Rollos"}, h.ctx("sind alle rollos zu?")
    )
    assert "alle" in out and "zu" in out and "Treppenrollo" in out


async def test_list_by_state_still_tells_the_truth(tmp_path: Path) -> None:
    h = House(tmp_path)
    ctx = h.ctx("wie ist der status aller rollos")
    out = await h.tools["list_devices"].handler({"query": "alle rollos", "state": "offen"}, ctx)
    assert "alle zu" in out  # statt nur "Kein passendes Gerät ist offen."
    assert "Treppenrollo" in out


# --- Beibringen ---


@pytest.mark.parametrize(
    "text",
    [
        "merke dir: „weihnachtsbeleuchtung außen“ sind Lichterketten Betrieb und Smart Plug Eckdose Betrieb.",
        "Mit Weihnachtsbeleuchtung Außen meine ich Lichterketten Betrieb und Smart Plug Eckdose Betrieb, merke das.",
        "merke dir: Weihnachtsbeleuchtung außen ist das gleiche wie Lichterketten Betrieb und "
        "Smart Plug Eckdose Betrieb",
    ],
)
async def test_merke_dir_with_a_definition_teaches_the_term(tmp_path: Path, text: str) -> None:
    h = House(tmp_path)
    reply = await h.teach.intercept(text)
    assert reply is not None and "verstehe" in reply
    assert len(h.service.resolve_many("weihnachtsbeleuchtung aussen", control=True)) == 2


async def test_alle_rollos_definition_is_learned_not_just_noted(tmp_path: Path) -> None:
    h = House(tmp_path)
    reply = await h.teach.intercept(
        "merke dir: Alle Rollos sind Rollo Roman, Rollo Marius und Rollo Treppenhaus."
    )
    assert reply is not None and "verstehe" in reply
    assert len(h.lexicon.lookup("alle rollos").ids) == 3  # type: ignore[union-attr]


async def test_kurzform_makes_an_alias(tmp_path: Path) -> None:
    h = House(tmp_path)
    reply = await h.teach.intercept("merke: Terrasse ist die Kurzform für Terrassenlicht")
    assert reply is not None and "verstehe" in reply
    assert [s.item for s in h.service.resolve_many("Terrasse", control=True)] == [
        "Aussenbeleuchtung_Schalter"
    ]


async def test_yes_after_a_suggestion_learns_and_runs_the_command(tmp_path: Path) -> None:
    h = House(tmp_path)
    import time

    h.service.suggestion = Suggestion(
        "Aussendeko",
        ["Lichterketten Betrieb", "Smart Plug Eckdose Betrieb"],
        "off",
        time.monotonic(),
    )
    reply = await h.teach.intercept("ja, das meine ich")
    assert reply is not None and "Aussendeko" in reply
    assert {i for i, _ in h.backend.sent} == {"Lichterketten_Betrieb", "Smart_Plug_Eckdose_Betrieb"}
    assert h.service.suggestion is None
    assert len(h.service.resolve_many("Aussendeko", control=True)) == 2


async def test_no_after_a_suggestion_changes_nothing(tmp_path: Path) -> None:
    h = House(tmp_path)
    import time

    h.service.suggestion = Suggestion(
        "Aussendeko", ["Lichterketten Betrieb"], "off", time.monotonic()
    )
    reply = await h.teach.intercept("nein")
    assert reply is not None and "erkläre" in reply
    assert h.backend.sent == [] and h.service.suggestion is None


async def test_an_old_suggestion_is_forgotten(tmp_path: Path) -> None:
    h = House(tmp_path)
    import time

    h.service.suggestion = Suggestion("Aussendeko", ["Lichterketten Betrieb"], "off",
                                      time.monotonic() - 1000)  # fmt: skip
    assert await h.teach.intercept("ja") is None
    assert h.backend.sent == []


# --- Antwort "get_weather" ---


def _registry() -> ToolRegistry:
    async def noop(args: dict[str, Any], ctx: ToolContext) -> str:
        return "ok"

    registry = ToolRegistry()
    for name in ("get_weather", "ask_claude"):
        registry.register(
            Tool(name=name, description="x", parameters={"type": "object"}, handler=noop)
        )
    return registry


def test_a_bare_tool_name_as_answer_is_executed_not_shown() -> None:
    calls = _typed_calls("get_weather", _registry())
    assert [(c.name, c.arguments) for c in calls] == [("get_weather", {})]
    assert [c.name for c in _typed_calls(" `get_weather` ", _registry())] == ["get_weather"]


def test_a_written_json_call_is_executed() -> None:
    calls = _typed_calls('ask_claude{"question": "Wie wird das Wetter?"}', _registry())
    assert [(c.name, c.arguments) for c in calls] == [
        ("ask_claude", {"question": "Wie wird das Wetter?"})
    ]


@pytest.mark.parametrize(
    "text",
    ["Wetter", "Das Wetter wird gut.", "get_weather bitte", "unknown_tool", "ask_claude{kaputt"],
)
def test_normal_text_is_never_taken_for_a_call(text: str) -> None:
    assert _typed_calls(text, _registry()) == []


# --- Name nur einmal fragen ---


async def test_the_name_is_not_asked_again_on_another_channel(tmp_path: Path) -> None:
    service = PeopleService(PeopleStore(tmp_path / "people.json"))
    await service.intercept("voice:phone", "Ich heiße Christian")  # per Sprache vorgestellt
    person = service.speaker_for("chat")  # derselbe Mensch tippt im Chat weiter
    assert person is not None and person.name == "Christian"
    assert service.follow_up("chat", service_identity_none()) is None


def service_identity_none() -> Any:
    from cat.people.service import NONE

    return NONE
