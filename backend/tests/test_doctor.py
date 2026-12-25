"""Fehlerhilfe: Claude sieht nach, schlägt vor, und erst der Nutzer übernimmt (docs/doctor.md)."""

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from cat.claude.budget import ClaudeBudget
from cat.doctor import logfile
from cat.doctor.prompts import DOCTOR_SYSTEM
from cat.doctor.service import SEEN_CHARS, Doctor, DoctorError
from cat.ws.protocol import ChatMessage
from tests.conftest import PASSWORD
from tests.test_admin import make
from tests.test_router import FakeClaude, fail, ok

SECRET = "openhab-geheim-123"


def said(**data: Any) -> Any:
    return ok(json.dumps(data, ensure_ascii=False))


class Env:
    def __init__(self, path: Path, *answers: Any, **settings: Any) -> None:
        self.client = make(path, openhab_token=SECRET, **settings)
        self.state = self.client.app.state.cat  # type: ignore[attr-defined]
        self.claude = FakeClaude(*answers)
        self.budget = ClaudeBudget(path / "usage.json", 10)
        self.doctor: Doctor = self.state.doctor
        self.doctor.claude = (self.claude, self.budget)  # type: ignore[assignment]

    async def ask(self, text: str = "Etwas geht nicht") -> Any:
        self.doctor.send(text)
        assert self.doctor._task is not None
        await self.doctor._task
        return self.doctor.messages[-1]


async def test_looks_then_answers_and_counts_once(tmp_path: Path) -> None:
    env = Env(
        tmp_path,
        said(ansehen=[{"was": "log", "suche": "rollo"}, {"was": "geraete", "suche": "Rollo"}]),
        said(ansehen=[{"was": "unsinn"}, {"was": "code", "datei": "../../../etc/passwd"}]),
        said(antwort="Das Rollo ist nicht erreichbar.", bericht="Token: abc123geheim"),
    )
    env.state.settings.log_file.write_text(
        "2026-12-24 10:00:00 INFO cat: alles gut\n"
        f"2026-12-24 10:00:01 ERROR cat.devices: Rollo weg, {SECRET}\n"
        "Traceback\n  Zeile\n",
        encoding="utf-8",
    )
    message = await env.ask("Das Rollo geht nicht")
    assert message.role == "claude" and message.proposal is None
    assert message.looked == [
        "Status",
        "Log: rollo",
        "Geräte: Rollo",
        "Programmcode: ../../../etc/passwd",
    ]
    assert "abc123geheim" not in message.report
    prompt = env.claude.prompts[1]
    assert "Rollo weg, ***\nTraceback\n  Zeile" in prompt and "alles gut" not in prompt
    assert '"item": "R1"' in prompt
    last = env.claude.prompts[2]
    assert "Gibt es nicht." in last and "root:" not in last
    assert not any(SECRET in p for p in env.claude.prompts)
    assert env.budget.used_today == 1


async def test_nothing_changes_before_the_user_accepts(tmp_path: Path) -> None:
    fixes = [
        {"tun": "einstellung", "name": "filler_delay_s", "wert": 2.5},
        {"tun": "geraet", "geraet": "Stehlampe", "weitere_namen": ["Leselampe"]},
    ]
    env = Env(tmp_path, said(antwort="Cat kennt die Leselampe nicht.", loesung=fixes))
    message = await env.ask()
    store = env.state.settings_store
    assert store.desired("filler_delay_s") == 1.0
    assert message.proposal.does == [
        "Einstellung „Füllsatz nach“ von „1.0“ auf „2.5“ ändern",
        "Gerät „Stehlampe“ (Küche): weitere Namen: Leselampe",
    ]
    await env.doctor.accept(message.id)
    assert [done for done, _ in message.proposal.results] == [True, True]
    assert env.state.settings.filler_delay_s == 2.5
    assert env.state.devices.resolve("Leselampe").id == "lampe"
    assert env.client.sent == []  # type: ignore[attr-defined]
    with pytest.raises(DoctorError):
        await env.doctor.accept(message.id)
    audit = env.state.settings.audit_file.read_text(encoding="utf-8")
    assert audit.count("doctor_fix") == 2


@pytest.mark.parametrize(
    "fix",
    [
        {"tun": "einstellung", "name": "device_control", "wert": "full"},
        {"tun": "einstellung", "name": "openhab_token", "wert": "x"},
        {"tun": "geraet", "geraet": "Haustür", "gesperrt": False},
        {"tun": "geraet", "geraet": "Haustür", "risk": "low"},
        {"tun": "schalten", "geraet": "Haustür", "befehl": "open"},
        {"tun": "geraet", "geraet": "Gibt es nicht", "name": "X"},
        {"tun": "neustart"},  # nicht im Container
    ],
)
async def test_the_backend_refuses_what_loosens_or_does_not_exist(
    tmp_path: Path, fix: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cat.doctor.fixes.restart_available", lambda: False)
    env = Env(
        tmp_path,
        said(antwort="So.", loesung=[fix]),
        said(antwort="Das geht hier nicht."),
        device_control="readonly",
    )
    message = await env.ask()
    assert message.text == "Das geht hier nicht." and message.proposal is None
    assert "abgewiesen" in env.claude.prompts[1]


async def test_restart_is_last_and_the_chat_survives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    restarts: list[bool] = []
    monkeypatch.setattr("cat.doctor.fixes.restart_available", lambda: True)
    monkeypatch.setattr("cat.doctor.fixes.restart_soon", lambda: restarts.append(True))
    setting = {"tun": "einstellung", "name": "vad_silence_s", "wert": 1.5}
    env = Env(
        tmp_path,
        said(antwort="Neu starten.", loesung=[{"tun": "neustart"}, setting]),
        said(antwort="Neu starten.", loesung=[setting, {"tun": "neustart"}]),
    )
    message = await env.ask()
    assert "letzte Schritt" in env.claude.prompts[1]
    await env.doctor.accept(message.id)
    assert restarts == [True]
    again = Env(tmp_path, said(antwort="Gut."))
    assert [m.text for m in again.doctor.messages] == ["Etwas geht nicht", "Neu starten."]
    await again.ask("Geht wieder")
    assert "erledigt: Cat neu starten" in again.claude.prompts[0]


async def test_a_failing_step_stops_and_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixes = [
        {"tun": "einstellung", "name": "filler", "wert": False},
        {"tun": "einstellung", "name": "learn", "wert": False},
    ]
    env = Env(tmp_path, said(antwort="So.", loesung=fixes))
    message = await env.ask()

    def broken(*_: Any) -> None:
        raise OSError("Platte voll")

    monkeypatch.setattr(env.state.settings_store, "save", broken)
    await env.doctor.accept(message.id)
    assert [done for done, _ in message.proposal.results] == [False]
    assert "Platte voll" in message.proposal.results[0][1]


async def test_written_tool_calls_are_not_an_answer(tmp_path: Path) -> None:
    junk = '<invoke name="x"></invoke>\n' * 6
    env = Env(tmp_path, ok(junk), said(antwort="Jetzt richtig."))
    assert (await env.ask()).text == "Jetzt richtig."
    assert "keine Werkzeuge" in env.claude.prompts[1] and "<invoke" not in env.claude.prompts[1]
    plain = Env(tmp_path / "b", ok("Welche Lampe meinst du?"))
    assert (await plain.ask()).text == "Welche Lampe meinst du?"


async def test_errors_and_limits_are_honest(tmp_path: Path) -> None:
    env = Env(tmp_path, fail("limit", "Das Abo-Limit ist erreicht."))
    message = await env.ask()
    assert message.role == "error" and "Abo-Limit" in message.text
    with pytest.raises(DoctorError, match="Abo-Limit"):
        env.doctor.send("Und jetzt?")


async def test_endless_looking_ends(tmp_path: Path) -> None:
    env = Env(tmp_path, *[said(ansehen=[{"was": "satelliten"}]) for _ in range(7)])
    message = await env.ask()
    assert message.role == "error" and len(env.claude.prompts) == 7
    assert "Antworte jetzt" in env.claude.prompts[-1]


async def test_every_look_works_and_the_prompt_fits_the_bridge(tmp_path: Path) -> None:
    looks: list[dict[str, Any]] = [
        {"was": name}
        for name in ("status", "log", "protokoll", "gespraech", "geraete", "einstellungen",
                     "satelliten", "gelerntes", "ablaeufe")
    ]  # fmt: skip
    looks += [
        {"was": "satz", "satz": "Licht an"},
        {"was": "code", "suche": "def resolve"},
        {"was": "code", "datei": "devices/service.py", "ab": 100},
    ]
    env = Env(
        tmp_path,
        *[said(ansehen=looks[i : i + 5]) for i in range(0, len(looks), 5)],
        said(antwort="Alles gut."),
    )
    env.state.settings.log_file.write_text(
        "".join(f"2026-12-24 10:00:00 ERROR cat: {'x' * 300}\n" for _ in range(500))
    )
    env.state.chat = [ChatMessage(id="1", role="user", text="y" * 5000, ts=0.0)] * 40
    env.doctor.messages = []
    for _ in range(11):
        env.doctor.send("z" * 4000)
        await env.doctor.stop()
    assert (await env.ask()).text == "Alles gut."
    assert not any("ließ sich nicht lesen" in p for p in env.claude.prompts)
    assert "101: " in env.claude.prompts[-1]
    assert max(map(len, env.claude.prompts)) < SEEN_CHARS + 20_000 < 60_000
    assert len(DOCTOR_SYSTEM) <= 8000


def test_log_file_keeps_errors_and_skips_noise(tmp_path: Path) -> None:
    path = tmp_path / "cat.log"
    detach = logfile.attach(path)
    logger = logging.getLogger("cat.test")
    try:
        try:
            raise ValueError("kaputt")
        except ValueError:
            logger.exception("Fehler beim Test")
        logging.getLogger("httpx").warning("laut")
        logging.getLogger("cat.audit").setLevel(logging.INFO)
        logging.getLogger("cat.audit").info("audit agent x")
    finally:
        detach()
    logger.error("danach")
    found = logfile.entries(path)
    assert [logfile.is_problem(e) for e in found] == [True, True]
    assert "ValueError: kaputt" in found[0]


def test_api(tmp_path: Path) -> None:
    env = Env(tmp_path)
    with env.client as client:
        assert client.get("/api/doctor").status_code == 401
        client.post("/api/login", json={"password": PASSWORD})
        chat = client.get("/api/doctor").json()
        assert chat["messages"] == [] and chat["limit"] == 10
        evil = {"origin": "http://boese.example"}
        assert client.post("/api/doctor", json={"text": "x"}, headers=evil).status_code == 403
        assert client.post("/api/doctor", json={"text": "  "}).status_code == 422
        assert client.post("/api/doctor/x/accept").status_code == 409
        assert client.delete("/api/doctor").json()["messages"] == []
