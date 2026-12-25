"""Kurz- und Langzeitgedächtnis im Gespräch (docs/memory.md), mit den echten Sätzen vom 24.12."""

import asyncio
import math
import random
import time
from dataclasses import replace
from pathlib import Path

import pytest

from cat.agent.context import current_conversation, recent_exchanges, refers_back
from cat.agent.tools import ToolContext
from cat.config import Settings
from cat.devices.service import RawState
from cat.devices.tools import build_device_tools
from cat.dialog import handle_user_text
from cat.intents.claims import claims_action
from cat.intents.revise import is_undo
from cat.intents.smalltalk import Acknowledger, answer, is_cancelled, self_repair
from cat.intents.text import is_abort
from cat.memory.service import MemoryService
from cat.memory.strength import FADED, Strength
from cat.people.echo import QuestionFilter
from cat.people.service import PeopleService
from cat.people.store import PeopleStore
from cat.state import AppState
from cat.ws.protocol import ChatMessage

YAML = """
devices:
  - {id: treppe, backend: openhab, item: T, name: Treppenrollo, room: Treppenhaus, type: shutter}
  - {id: kueche, backend: openhab, item: K, name: Küchenrollo, room: Küche, type: shutter}
  - {id: terrasse, backend: openhab, item: TL, name: Terrassenlicht, room: Terrasse, type: light}
  - {id: player, backend: openhab, item: P, name: Yamaha Player, room: Wohnzimmer, type: switch}
  - {id: tuer, backend: openhab, item: D, name: Haustür, room: Flur, type: lock, risk: high}
"""


class Backend:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.states = {"treppe": "0", "kueche": "30", "terrasse": "OFF", "player": "ON"}

    async def read(self, spec):  # type: ignore[no-untyped-def]
        return RawState(self.states.get(spec.id, "0"))

    async def send(self, spec, command: str) -> None:  # type: ignore[no-untyped-def]
        self.sent.append((spec.id, command))
        shown = {"up": "0", "down": "100", "on": "ON", "off": "OFF"}.get(command, command)
        if command != "stop":
            self.states[spec.id] = shown


async def home(tmp_path: Path) -> tuple[AppState, Backend]:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "devices.yaml").write_text(YAML, encoding="utf-8")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, data_dir=tmp_path, plugins="", reflect=False, device_control="full"
    )
    state = AppState(settings)
    backend = Backend()
    service = state.devices
    service.settle_delay = 0
    service.register_backend("openhab", backend)
    for spec in list(service._all):
        await service.refresh_one(spec)
    return state, backend


async def say(state: AppState, text: str) -> str:
    return (await handle_user_text(state, text)).text


async def switch(state: AppState, device: str, command: str) -> None:
    """Wie eine Schaltung in einer eigenen Runde (sonst über das Modell)."""
    state.devices.turn += 1
    await state.devices.command_detailed(device, command)


def later(state: AppState, seconds: float) -> None:
    """Lässt die Zeit im Kurzzeitgedächtnis vergehen."""
    rows = [r._replace(at=r.at - seconds) for r in state.devices.history]
    state.devices.history.clear()
    state.devices.history.extend(rows)
    state.devices.recent = [r._replace(at=r.at - seconds) for r in state.devices.recent]


# --- Zurücknehmen und abbrechen ---


async def test_revidiere_das_really_undoes_the_shutter(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "treppe", "down")
    reply = await say(state, "Revidiere das nochmal.")
    assert backend.sent == [("treppe", "down"), ("treppe", "0")]
    assert "Treppenrollo" in reply and "Roman" not in reply


async def test_brich_das_ab_stops_a_moving_shutter_then_undo_drives_it_back(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "treppe", "down")
    await say(state, "Brich das ab")
    assert backend.sent[-1] == ("treppe", "stop")
    await say(state, "Mach das rückgängig")
    assert backend.sent[-1] == ("treppe", "0")


async def test_a_light_is_undone_and_only_the_last_turn_counts(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "kueche", "down")
    await switch(state, "terrasse", "on")
    await say(state, "Ach nein, doch nicht")
    assert backend.sent[-1] == ("terrasse", "off") and len(backend.sent) == 3
    await say(state, "Revidiere das Rollo in der Küche")
    assert backend.sent[-1] == ("kueche", "30")


async def test_older_actions_are_only_undone_after_asking(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "terrasse", "on")
    later(state, 30 * 60)
    question = await say(state, "Mach das rückgängig")
    assert "vor 30 Minuten" in question and "Terrassenlicht" in question
    assert len(backend.sent) == 1
    await say(state, "Ja")
    assert backend.sent[-1] == ("terrasse", "off")


async def test_after_two_hours_nothing_is_guessed(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "terrasse", "on")
    later(state, 3 * 3600)
    assert "weiß gerade nicht" in await say(state, "Revidiere das")
    assert len(backend.sent) == 1


async def test_undo_never_moves_a_lock(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    from cat.devices.service import Recent

    state.devices.history.append(Recent("tuer", "unlock", time.monotonic(), "LOCKED", 1))
    assert "vollständigen Befehl" in await say(state, "Mach das rückgängig")
    assert backend.sent == []


async def test_a_timer_and_a_list_entry_can_be_undone(tmp_path: Path) -> None:
    state, _ = await home(tmp_path)
    await say(state, "Setz Milch auf die Einkaufsliste")
    assert "Milch" in await say(state, "Was steht auf der Einkaufsliste?")
    assert "zurückgenommen" in await say(state, "Mach das rückgängig")
    assert "Milch" not in await say(state, "Was steht auf der Einkaufsliste?")


async def test_a_remembered_note_can_be_undone(tmp_path: Path) -> None:
    state, _ = await home(tmp_path)
    await say(state, "Merk dir, dass die Mülltonne am Dienstag rausmuss")
    assert len(state.memory.store.all()) == 1
    await say(state, "Doch nicht")
    assert state.memory.store.all() == []


async def test_what_did_you_do_answers_from_memory(tmp_path: Path) -> None:
    state, _ = await home(tmp_path)
    assert "nichts" in await say(state, "Was hast du gerade gemacht?")
    await switch(state, "treppe", "down")
    assert "Treppenrollo" in await say(state, "Was hast du gerade gemacht?")


@pytest.mark.parametrize("text", ["Revidiere das nochmal.", "Rividiere das", "doch nicht"])
def test_undo_sentences(text: str) -> None:
    assert is_undo(text)


@pytest.mark.parametrize(
    "text", ["Mach das Licht zurück an der Treppe", "Warum hast du das rückgängig gemacht?"]
)
def test_other_sentences_are_no_undo(text: str) -> None:
    assert not is_undo(text)


@pytest.mark.parametrize("text", ["Brich das ab", "Abbrechen", "Vergiss es", "Halt an"])
def test_abort_sentences(text: str) -> None:
    assert is_abort(text)


def test_mach_halt_is_no_abort_and_a_claim_is_caught() -> None:
    assert not is_abort("Mach halt das Licht an")
    assert claims_action("Revidiert.")


# --- Sprechen wie ein Mensch ---


@pytest.mark.parametrize(
    ("heard", "meant"),
    [
        ("Mach das Licht an, äh nein, aus", "Mach das Licht aus"),
        ("Fahr das Rollo auf 30, nein, 50 Prozent", "Fahr das Rollo auf 30, nein, 50 Prozent"),
        ("Ist das Licht an oder nein?", "Ist das Licht an oder nein?"),
        ("Mach das Licht an", "Mach das Licht an"),
    ],
)
def test_self_repair(heard: str, meant: str) -> None:
    assert self_repair(heard) == meant


def test_cancelled_commands_and_small_talk() -> None:
    assert is_cancelled("Mach das Licht an, ach, doch nicht")
    assert not is_cancelled("Mach das Licht an")
    assert answer("Danke dir") and answer("Wie spät ist es?") is None
    assert answer("Gute Nacht", "Roman") == "Gute Nacht, Roman, schlaf gut."


def test_acknowledgements_vary_but_keep_the_content() -> None:
    ack = Acknowledger(random.Random(1))
    lines = [ack.vary("Okay, das Licht ist an.") for _ in range(6)]
    assert all(a.split()[0] != b.split()[0] for a, b in zip(lines, lines[1:], strict=False))
    assert all("icht ist an." in line for line in lines)


@pytest.mark.parametrize("size", [1, 3, 100])
def test_the_model_cannot_ask_who_is_speaking(size: int) -> None:
    def run(text: str) -> str:
        f = QuestionFilter(["Roman", "Christian"])
        return "".join(f.feed(text[i : i + size]) for i in range(0, len(text), size)) + f.flush()

    assert run("Revidiert. Bist du Roman?") == "Revidiert."
    assert run("Bist du Roman oder Christian? Es ist 10 Uhr.").strip() == "Es ist 10 Uhr."
    assert run("Bist du sicher? Das sind 3.5 Grad.") == "Bist du sicher? Das sind 3.5 Grad."
    assert run("Bis morgen") == "Bis morgen"


# --- Was das Modell vom Gespräch sieht ---


def msg(role: str, text: str, ts: float, tooled: bool = False) -> ChatMessage:
    return ChatMessage(id=str(ts), role=role, text=text, ts=ts, tooled=tooled)  # type: ignore[arg-type]


def test_a_long_pause_starts_a_new_conversation() -> None:
    old = [msg("user", "Wer war Goethe?", 0), msg("assistant", "Ein Dichter.", 5)]
    new = [msg("user", "Wie alt wird ein Hund?", 2000)]
    assert current_conversation([*old, *new]) == new
    assert current_conversation(old) == old


def test_recent_tool_rounds_give_das_a_meaning() -> None:
    now = 1000.0
    rows = [
        msg("user", "Fahr das Treppenrollo runter", now - 20, True),
        msg("assistant", "Okay, Treppenrollo fährt runter.", now - 18, True),
    ]
    line = recent_exchanges(rows, now=now)
    assert "Treppenrollo runter" in line and "fährt" in line
    assert recent_exchanges(rows, now=now + 600) == ""


def test_only_explicit_back_references_reach_older_talks() -> None:
    assert refers_back("Was habe ich gestern über Lena gesagt?")
    assert refers_back("Worüber haben wir letztens gesprochen?")
    assert not refers_back("Wie war das Wetter gestern?")


def test_old_sessions_are_recalled(tmp_path: Path) -> None:
    memory = MemoryService(tmp_path / "m", tmp_path / "s")
    memory.sessions.append("user", "Lena kommt am Freitag zum Essen")
    memory.sessions.append("assistant", "Wie schön!")
    later_on = time.time() + 86400
    found = memory.sessions.recall("Was habe ich gestern über Lena gesagt?", now=later_on)
    assert "Freitag" in found
    assert "nichts" in memory.sessions.recall("Was habe ich gestern über Autos gesagt?")


# --- Geräte finden ---


async def test_type_word_and_room_find_the_shutter(tmp_path: Path) -> None:
    state, _ = await home(tmp_path)
    for ref in ("Rollladen Treppenhaus", "Rollo Treppenhaus"):
        assert [s.id for s in state.devices.resolve_many(ref, control=True)] == ["treppe"]


async def test_a_room_added_by_the_model_is_ignored(tmp_path: Path) -> None:
    state, _ = await home(tmp_path)
    ctx = ToolContext(emit=state.emit, stage=state.stage)
    ctx.user_text, ctx.room = "Wie ist das Terrassenlicht an?", "Wohnzimmer"
    tool = next(t for t in build_device_tools(state.devices) if t.name == "get_state")
    result = str(await tool.handler({"device": "Terrassenlicht Wohnzimmer"}, ctx))
    assert "Terrassenlicht" in result and "Yamaha" not in result


# --- Langzeitgedächtnis ---


def test_a_new_fact_replaces_the_old_one(tmp_path: Path) -> None:
    memory = MemoryService(tmp_path / "m", tmp_path / "s")
    tags = ["auto", "Roman"]
    assert memory.learn_fact("Getränk", "Roman trinkt Kaffee.", "vorlieben", tags)
    assert not memory.learn_fact("Getränk", "Roman trinkt Kaffee.", "vorlieben", tags)
    assert memory.learn_fact("Getränk", "Roman trinkt jetzt Tee.", "vorlieben", tags)
    (note,) = memory.store.all()
    assert note.body.startswith("Roman trinkt jetzt Tee.") and "Kaffee" in note.body
    context = memory.context_for("Welches Getränk trinke ich?", "Roman")
    assert "Tee" in context and "Kaffee" not in context
    # Andere Person, gleiche Sache: eigene Notiz.
    memory.learn_fact("Getränk", "Lena trinkt Wasser.", "vorlieben", ["auto", "Lena"])
    assert len(memory.store.all()) == 2


def test_unused_facts_fade_and_used_ones_stay(tmp_path: Path) -> None:
    memory = MemoryService(tmp_path / "m", tmp_path / "s")
    memory.learn_fact("Serie", "Roman schaut Dark.", "vorlieben", ["auto", "Roman"])
    memory.remember("Müll", "Müll ist dienstags.", "haushalt", [])
    auto = next(n for n in memory.store.all() if "auto" in n.tags)
    kept = next(n for n in memory.store.all() if "auto" not in n.tags)
    now = time.time()
    auto, kept = replace(auto, date="2020-01-01"), replace(kept, date="2020-01-01")
    strength = Strength(tmp_path / "usage.json")
    assert strength.of(auto, now) < FADED and strength.of(kept, now) == 1.0
    strength.used([auto], now)
    assert Strength(tmp_path / "usage.json").of(auto, now) == pytest.approx(1.0)


# --- "Bist du Roman?" ---


def tilt(cos: float) -> list[float]:
    """Einheitsvektor mit dieser Ähnlichkeit zu Roman (Achse 0), Christian liegt auf Achse 1."""
    return [cos, 0.19, math.sqrt(1 - cos * cos - 0.19 * 0.19)]


def people(tmp_path: Path, vector: list[float], wall: list[float]) -> PeopleService:
    class Encoder:
        def embed(self, pcm: bytes) -> list[float]:
            return vector

        async def encode(self, pcm: bytes) -> list[float]:
            return vector

    store = PeopleStore(tmp_path / "people.json")
    if not store.all():
        for name, axis in (("Roman", [1.0, 0, 0]), ("Christian", [0, 1.0, 0])):
            person = store.add(name)
            person.consent_voice = True
            store.add_embedding(person, axis)
    service = PeopleService(store, wall=lambda: wall[0])
    service.encoder = Encoder()  # type: ignore[assignment]
    return service


async def test_the_measured_echo_score_is_enough_without_asking(tmp_path: Path) -> None:
    service = people(tmp_path, tilt(0.52), [0.0])
    identity = await service.identify_voice("esphome:echo", b"\0" * 64000)
    assert identity.status == "known" and identity.person and identity.person.name == "Roman"
    assert service.follow_up("esphome:echo", identity) is None


async def test_the_question_comes_at_most_once_a_day_even_after_a_restart(tmp_path: Path) -> None:
    vector = [0.52, 0.40, math.sqrt(1 - 0.52**2 - 0.4**2)]  # knapp: wirklich unsicher
    wall = [1000.0]
    asked = 0
    for _ in range(8):  # jede Runde ein Neustart mit neuer Verbindung
        service = people(tmp_path, vector, wall)
        identity = await service.identify_voice("esphome:echo", b"\0" * 64000)
        assert identity.status == "uncertain"
        asked += service.follow_up("esphome:echo", identity) is not None
        wall[0] += 3600
    assert asked == 1
    await asyncio.sleep(0)


# --- Nachstellen und berichtigen ---


async def test_contradiction_and_nudges_apply_to_the_last_device(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "treppe", "down")
    await say(state, "Nein, hoch!")
    assert backend.sent[-1] == ("treppe", "up")
    await say(state, "Noch ein bisschen runter")
    assert backend.sent[-1] == ("treppe", "20")
    count = len(backend.sent)
    await say(state, "Runter mit den Preisen")  # kein Nachstellen
    assert len(backend.sent) == count


async def test_a_corrected_or_cancelled_sentence_never_switches_the_wrong_thing(
    tmp_path: Path,
) -> None:
    state, backend = await home(tmp_path)
    assert await say(state, "Mach das Terrassenlicht an, ach, doch nicht") == "Okay, dann nicht."
    assert backend.sent == []
    assert await say(state, "Danke") in ("Gern.", "Gerne.", "Kein Problem.", "Immer gern.")


async def test_late_abort_asks_and_no_keeps_everything(tmp_path: Path) -> None:
    state, backend = await home(tmp_path)
    await switch(state, "treppe", "down")
    later(state, 200)
    assert "Treppenrollo" in await say(state, "Brich das ab")
    assert "lasse es so" in await say(state, "Nein")
    assert len(backend.sent) == 1


async def test_undo_after_an_echo_command_does_not_move_the_shutter(tmp_path: Path) -> None:
    from cat.assistant.turn import Done

    state, backend = await home(tmp_path)
    await switch(state, "treppe", "down")
    state.assistant._remember_undo(
        Done("Okay, Lautstärke 4.", "volume"),
        state.assistant.clock.entries,
        state.assistant.lists.lists,
    )
    assert "Lautstärke 4" in await say(state, "Mach das rückgängig")
    assert len(backend.sent) == 1
