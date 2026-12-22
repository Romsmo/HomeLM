"""Verwaltung: Anpassungen, Räume, Satelliten, Einstellungen, Protokoll (docs/admin.md)."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from cat.config import Settings
from cat.devices.allowlist import parse_allowlist
from cat.devices.models import DeviceSpec
from cat.devices.overrides import DeviceOverride, DeviceOverrides
from cat.devices.scenes import Scene
from cat.devices.service import RawState
from cat.main import create_app
from cat.satellites import SatelliteRegistry
from tests.conftest import PASSWORD

DEVICES = """
devices:
  - {id: licht, backend: openhab, item: L1, name: Deckenlicht, room: Küche, type: light}
  - {id: lampe, backend: openhab, item: L2, name: Stehlampe, room: Küche, type: switch}
  - {id: rollo, backend: openhab, item: R1, name: Rollo, room: Bad, type: shutter}
  - {id: haustuer, backend: openhab, item: T1, name: Haustür, room: Flur, type: door, command_map: {open: "ON"}}
"""


class Backend:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def read(self, spec: DeviceSpec) -> RawState:
        return RawState("OFF")

    async def send(self, spec: DeviceSpec, command: str) -> None:
        self.sent.append((spec.id, command))


def make(tmp_path: Path, **kwargs: Any) -> TestClient:
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    (config / "devices.yaml").write_text(DEVICES, encoding="utf-8")
    values: dict[str, Any] = {"device_control": "full", **kwargs}
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        password=PASSWORD,  # type: ignore[arg-type]
        session_secret="x" * 32,  # type: ignore[arg-type]
        static_dir=None,
        responder="echo",
        plugins="",
        data_dir=tmp_path,
        **values,
    )
    client = TestClient(create_app(settings))
    backend = Backend()
    client.app.state.cat.devices.register_backend("openhab", backend)  # type: ignore[attr-defined]
    client.app.state.cat.devices.settle_delay = 0  # type: ignore[attr-defined]
    client.sent = backend.sent  # type: ignore[attr-defined]
    return client


@pytest.fixture
def admin(tmp_path: Path) -> Iterator[TestClient]:
    with make(tmp_path) as client:
        assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
        yield client


def cat(client: TestClient) -> Any:
    return client.app.state.cat  # type: ignore[attr-defined]


def device(client: TestClient, device_id: str) -> dict[str, Any]:
    return next(d for d in client.get("/api/admin/devices").json() if d["id"] == device_id)


# --- Zugriff ---


def test_every_admin_route_needs_a_login_and_the_own_origin(tmp_path: Path) -> None:
    with make(tmp_path) as client:
        paths = client.app.openapi()["paths"]  # type: ignore[attr-defined]
        checked = 0
        for path, methods in paths.items():
            if not path.startswith(("/api/admin", "/api/satellites")):
                continue
            url = path.replace("{device_id}", "licht").replace("{satellite_id}", "x")
            for method in methods:
                assert client.request(method, url, json={}).status_code == 401, (method, path)
                checked += 1
        assert checked >= 15
        client.post("/api/login", json={"password": PASSWORD})
        evil = {"Origin": "https://boese.example"}
        resp = client.post("/api/satellites", json={"name": "a", "room": "b"}, headers=evil)
        assert resp.status_code == 403
        assert client.get("/api/satellites").json()["satellites"] == []


# --- Geräte ---


def test_rename_keeps_the_old_name_as_synonym_and_survives_a_restart(
    admin: TestClient, tmp_path: Path
) -> None:
    body = {"name": "Kochlicht", "synonyms": ["Herdlicht"]}
    assert admin.put("/api/admin/devices/licht", json=body).status_code == 200
    service = cat(admin).devices
    for name in ("Kochlicht", "Deckenlicht", "Herdlicht"):
        assert service.resolve(name).id == "licht"
    with make(tmp_path) as again:
        assert cat(again).devices.resolve("Kochlicht").id == "licht"
    # devices.yaml bleibt, wie der Nutzer sie geschrieben hat
    assert (tmp_path / "config" / "devices.yaml").read_text(encoding="utf-8") == DEVICES
    assert admin.put("/api/admin/devices/licht", json={}).json()["name"] == "Deckenlicht"


def test_same_name_in_the_same_room_is_refused(admin: TestClient) -> None:
    resp = admin.put("/api/admin/devices/licht", json={"name": "stehlampe"})
    assert resp.status_code == 409
    assert admin.put(
        "/api/admin/devices/licht", json={"name": "Stehlampe", "room": "Bad"}
    ).is_success


async def test_a_locked_device_is_never_switched(admin: TestClient) -> None:
    assert admin.put("/api/admin/devices/licht", json={"locked": True}).is_success
    assert device(admin, "licht")["controllable"] is False
    with pytest.raises(Exception, match="gesperrt"):
        await cat(admin).devices.command("licht", "on")
    assert admin.sent == []  # type: ignore[attr-defined]


def test_overrides_can_only_raise_the_risk() -> None:
    specs = {s.id: s for s in parse_allowlist(DEVICES).specs}
    overrides = DeviceOverrides()
    overrides.set_device("haustuer", DeviceOverride(risk="low", type="light"))
    door = overrides.apply(specs["haustuer"])
    assert door.effective_risk == "high" and door.type == "door"
    overrides.set_device("licht", DeviceOverride(risk="high"))
    assert overrides.apply(specs["licht"]).effective_risk == "high"
    careful = specs["licht"].model_copy(update={"risk": "high"})
    overrides.set_device("licht", DeviceOverride(risk="low"))
    assert overrides.apply(careful).effective_risk == "high"


def test_switch_can_be_shown_as_light(admin: TestClient) -> None:
    assert admin.put("/api/admin/devices/lampe", json={"type": "light"}).json()["type"] == "light"
    assert admin.put("/api/admin/devices/lampe", json={"type": "door"}).status_code == 422


def test_a_broken_overrides_file_locks_everything_and_is_kept(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "overrides.json"
    path.write_text('{"devices": {"licht": {"locked": tr', encoding="utf-8")
    with make(tmp_path) as client:
        client.post("/api/login", json={"password": PASSWORD})
        assert not any(d["controllable"] for d in client.get("/api/admin/devices").json())
        assert "overrides.json" in client.get("/api/admin/overview").json()["problems"][0]
        assert client.put("/api/admin/devices/licht", json={"name": "X"}).status_code == 409
    assert "locked" in path.read_text(encoding="utf-8")


# --- Räume ---


def test_renaming_a_room_moves_devices_satellites_and_shortcuts(admin: TestClient) -> None:
    created = admin.post("/api/satellites", json={"name": "Küche", "room": "Küche"}).json()
    state = cat(admin)
    from cat.intents.learned import Action, Shortcut

    key = "kueche|mach das licht an"
    state.learner._entries[key] = Shortcut(key, [Action("set", "licht", "on")], active=True)
    seen: list[tuple[str, str]] = []
    state.on_room_renamed.append(lambda old, new: seen.append((old, new)))

    body = {"room": "Küche", "name": "Wohnküche"}
    assert admin.post("/api/admin/rooms/rename", json=body).is_success
    assert device(admin, "licht")["room"] == "Wohnküche"
    assert state.satellites.get(created["id"]).room == "Wohnküche"
    assert state.learner.match("Mach das Licht an", "Wohnküche") is not None
    assert seen == [("Küche", "Wohnküche")]
    # und wieder zurück: keine Reste in der Datei
    admin.post("/api/admin/rooms/rename", json={"room": "Wohnküche", "name": "Küche"})
    assert device(admin, "licht")["room"] == "Küche"
    assert json.loads(state.settings.overrides_file.read_text(encoding="utf-8"))["rooms"] == {}


def test_merged_rooms_are_renamed_together(admin: TestClient) -> None:
    def rename(old: str, new: str) -> int:
        body = {"room": old, "name": new}
        return admin.post("/api/admin/rooms/rename", json=body).status_code

    assert rename("Bad", "Küche") == 200
    assert rename("Küche", "Unten") == 200
    assert {device(admin, d)["room"] for d in ("licht", "lampe", "rollo")} == {"Unten"}
    assert rename("Gibtsnicht", "X") == 404


# --- Satelliten ---


def test_satellite_lifecycle_shows_the_token_once(admin: TestClient, tmp_path: Path) -> None:
    body = {"name": "Küche Süd", "room": "Küche", "kind": "pi"}
    created = admin.post("/api/satellites", json=body).json()
    assert created["id"] == "kueche-sued"
    assert admin.post("/api/satellites", json=body).json()["id"] == "kueche-sued-2"
    path = tmp_path / "config" / "satellites.yaml"
    assert created["token"] not in path.read_text(encoding="utf-8")
    assert created["token"] not in (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    registry = SatelliteRegistry.load(path)
    found = registry.authenticate(created["token"])
    assert found is not None and (found.name, found.kind) == ("Küche Süd", "pi")

    fresh = admin.post("/api/satellites/kueche-sued/token").json()["token"]
    assert registry.authenticate(created["token"]) is None
    assert registry.authenticate(fresh) is not None
    edit = {"name": "Herd", "room": "Bad", "kind": "other"}
    assert admin.patch("/api/satellites/kueche-sued", json=edit).is_success
    assert registry.authenticate(fresh).room == "Bad"  # type: ignore[union-attr]
    assert admin.delete("/api/satellites/kueche-sued").is_success
    assert registry.authenticate(fresh) is None
    assert admin.delete("/api/satellites/kueche-sued").status_code == 404
    listing = admin.get("/api/satellites").json()["satellites"]
    assert [s["id"] for s in listing] == ["kueche-sued-2"]


def test_a_broken_satellite_file_is_not_overwritten(admin: TestClient, tmp_path: Path) -> None:
    path = tmp_path / "config" / "satellites.yaml"
    path.write_text("satellites: 5", encoding="utf-8")
    resp = admin.post("/api/satellites", json={"name": "a", "room": "b"})
    assert resp.status_code == 409
    assert path.read_text(encoding="utf-8") == "satellites: 5"


def test_announcement_needs_a_connection(admin: TestClient) -> None:
    admin.post("/api/satellites", json={"name": "a", "room": "b"})
    resp = admin.post("/api/satellites/a/announce", json={"text": "Hallo"})
    assert resp.status_code == 409 and "nicht verbunden" in resp.json()["detail"]


# --- Szenarien ---


def test_scenes_are_started_through_the_usual_checks(admin: TestClient) -> None:
    started: list[str] = []

    async def trigger(scene: Scene) -> None:
        started.append(scene.trigger)

    devices = cat(admin).devices
    devices.scenes.set([Scene("Terrasse", 1, "Gemalter Himmel", "TL_Recall_1")])
    devices.trigger_scene = trigger
    assert admin.get("/api/admin/scenes").json()[0]["name"] == "Gemalter Himmel"
    url, body = "/api/admin/scenes/start", {"trigger": "TL_Recall_1"}
    assert admin.post(url, json=body).is_success and started == ["TL_Recall_1"]
    admin.patch("/api/admin/settings", json={"values": {"device_control": "readonly"}})
    assert admin.post(url, json=body).status_code == 409 and len(started) == 1
    # Nur erkannte Szenarien, kein beliebiges openHAB-Item
    assert admin.post(url, json={"trigger": "Haustuer"}).status_code == 404


def test_automations_without_openhab_explain_themselves(admin: TestClient) -> None:
    data = admin.get("/api/admin/automations").json()
    assert data["automations"] == [] and "openHAB" in data["error"]


# --- Einstellungen ---


def fields(client: TestClient) -> dict[str, dict[str, Any]]:
    return {f["key"]: f for f in client.get("/api/admin/settings").json()["fields"]}


def test_live_and_restart_settings(admin: TestClient, tmp_path: Path) -> None:
    values = {"filler_delay_s": 2.5, "wake_phrases": "hey cat, cat", "learn_after": 4}
    assert admin.patch("/api/admin/settings", json={"values": values}).is_success
    state = cat(admin)
    assert state.settings.filler_delay_s == 2.5
    assert admin.get("/api/voice").json()["wake"]["phrases"] == ["hey cat", "cat"]
    assert state.settings.learn_after == 2  # erst nach dem Neustart
    now = fields(admin)
    assert now["learn_after"]["pending"] and not now["filler_delay_s"]["pending"]
    assert admin.get("/api/admin/overview").json()["restart"]["pending"] == 1
    with make(tmp_path) as again:
        assert cat(again).settings.learn_after == 4
        assert cat(again).settings_store.pending() == []
    assert admin.patch("/api/admin/settings", json={"reset": ["learn_after"]}).is_success
    assert fields(admin)["learn_after"]["value"] == 2
    assert admin.get("/api/admin/overview").json()["restart"]["pending"] == 0


def test_more_control_needs_the_password_less_does_not(admin: TestClient) -> None:
    def control(value: str, password: str | None = None) -> int:
        body = {"values": {"device_control": value}, "password": password}
        return admin.patch("/api/admin/settings", json=body).status_code

    devices = cat(admin).devices
    assert control("readonly") == 200 and devices.control == "readonly"
    assert control("full") == 403 and control("full", "falsch") == 403
    # Zurück auf die .env (full) ist genauso eine Lockerung
    reset = admin.patch("/api/admin/settings", json={"reset": ["device_control"]})
    assert reset.status_code == 403 and devices.control == "readonly"
    assert control("full", PASSWORD) == 200 and devices.control == "full"
    audit = cat(admin).settings.audit_file.read_text(encoding="utf-8")
    assert PASSWORD not in audit


def test_password_guessing_is_limited(admin: TestClient) -> None:
    admin.patch("/api/admin/settings", json={"values": {"device_control": "readonly"}})
    body = {"values": {"device_control": "full"}, "password": "falsch"}
    codes = [admin.patch("/api/admin/settings", json=body).status_code for _ in range(6)]
    assert codes == [403] * 5 + [429]


@pytest.mark.parametrize(
    "values",
    [
        {"password": "neu"},
        {"openhab_url": "http://boese"},
        {"lan_only": False},
        {"filler_delay_s": -1},
        {"filler_delay_s": True},
        {"learn_after": 1.5},
        {"learn": "ja"},
        {"device_control": "alles"},
        {"tts_voice": "../../etc/passwd"},
        {"wake_phrases": " , "},
    ],
)
def test_other_or_wrong_settings_are_refused(admin: TestClient, values: dict[str, Any]) -> None:
    assert admin.patch("/api/admin/settings", json={"values": values}).status_code == 422
    assert not cat(admin).settings.ui_settings_file.exists()


def test_a_broken_settings_file_falls_back_to_readonly(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.json").write_text("{kaputt", encoding="utf-8")
    with make(tmp_path) as client:
        assert cat(client).devices.control == "readonly"
        client.post("/api/login", json={"password": PASSWORD})
        assert "settings.json" in client.get("/api/admin/overview").json()["problems"][0]


# --- Übersicht, Protokoll, Neustart ---


def test_overview_never_contains_secrets(admin: TestClient) -> None:
    text = admin.get("/api/admin/overview").text
    assert PASSWORD not in text and "x" * 32 not in text
    assert {"name": "CAT_PASSWORD", "set": True} in json.loads(text)["secrets"]


def test_audit_is_newest_first_and_searchable(admin: TestClient, tmp_path: Path) -> None:
    admin.put("/api/admin/devices/licht", json={"name": "Kochlicht"})
    admin.post("/api/satellites", json={"name": "a", "room": "b"})
    with (tmp_path / "audit.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("kaputte Zeile\n")
    rows = admin.get("/api/admin/audit").json()
    assert [r["tool"] for r in rows["entries"]] == ["satellite_create", "device_edit"]
    found = admin.get("/api/admin/audit", params={"q": "kochlicht"}).json()["entries"]
    assert [r["device_name"] for r in found] == ["Kochlicht"]
    assert admin.get("/api/admin/audit", params={"failed": True}).json()["entries"] == []


def test_restart_only_inside_the_container(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cat.api_admin.restart_available", lambda: False)
    assert admin.post("/api/admin/restart").status_code == 409
