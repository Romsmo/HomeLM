"""Reparaturen, die Claude vorschlagen darf. Ausgeführt wird erst nach "Übernehmen".

Die Grenzen stehen hier, nicht im Prompt: Es gibt nur diese Arten. Sie schalten keine Geräte, geben
nichts frei und machen Cat nie unvorsichtiger. Lockern geht nur auf den Seiten der Verwaltung.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from cat.admin_ops import apply_live, name_clash, restart_available, restart_soon
from cat.devices.commands import DeviceError
from cat.devices.models import DeviceSpec
from cat.devices.overrides import DeviceOverride
from cat.settings_store import check

if TYPE_CHECKING:
    from cat.state import AppState


class FixError(Exception):
    """Geht so nicht. Die Meldung bekommen Claude und der Nutzer."""


class _Fix(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingFix(_Fix):
    tun: Literal["einstellung"]
    name: str
    wert: bool | int | float | str | None = None
    zuruecksetzen: bool = False


class DeviceFix(_Fix):
    tun: Literal["geraet"]
    geraet: str
    name: str | None = None
    raum: str | None = None
    sichtbar: bool | None = None
    gesperrt: Literal[True] | None = None
    weitere_namen: list[str] | None = None


class ForgetFix(_Fix):
    tun: Literal["kurzbefehl_vergessen"]
    satz: str


class TermFix(_Fix):
    tun: Literal["begriff_vergessen"]
    begriff: str


class QuickFix(_Fix):
    tun: Literal["quick"]
    name: str
    an: bool


class SkillFix(_Fix):
    tun: Literal["skill"]
    name: str
    an: bool


class RefreshFix(_Fix):
    tun: Literal["geraete_neu_lesen"]


class RestartFix(_Fix):
    tun: Literal["neustart"]


Fix = Annotated[
    SettingFix | DeviceFix | ForgetFix | TermFix | QuickFix | SkillFix | RefreshFix | RestartFix,
    Field(discriminator="tun"),
]
FIXES: TypeAdapter[list[Fix]] = TypeAdapter(list[Fix])


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return "an" if value else "aus"
    return "leer" if value is None or value == "" else f"„{value}“"


def _one[T](rows: list[T], key: Callable[[T], str], wanted: str, what: str) -> T:
    found = [r for r in rows if key(r).casefold() == wanted.strip().casefold()]
    if len(found) != 1:
        raise FixError(
            f"{what} „{wanted}“ gibt es nicht."
            if not found
            else f"{what} „{wanted}“ gibt es mehrmals."
        )
    return found[0]


def _device(state: "AppState", ref: str) -> DeviceSpec:
    specs = state.devices.specs
    by_id = next((s for s in specs if s.id == ref), None)
    return by_id or _one(specs, lambda s: s.name, ref, "Das Gerät")


def _override(state: "AppState", fix: DeviceFix) -> tuple[DeviceSpec, DeviceOverride]:
    """Die Anpassung ergänzt, was der Nutzer für das Gerät schon eingestellt hat."""
    spec = _device(state, fix.geraet)
    wanted = {
        "name": fix.name,
        "room": fix.raum,
        "listed": fix.sichtbar,
        "locked": fix.gesperrt,
        "synonyms": fix.weitere_namen,
    }
    changes = {k: v for k, v in wanted.items() if v is not None}
    if not changes:
        raise FixError(f"Für „{spec.name}“ steht keine Änderung da.")
    own = state.devices.overrides.device(spec.id).model_dump(exclude_none=True)
    override = DeviceOverride.model_validate({**own, **changes})
    if clash := name_clash(state, spec, override):
        raise FixError(clash)
    return spec, override


def _setting(state: "AppState", fix: SettingFix) -> tuple[dict[str, Any], Any, Any]:
    """Zeile der Einstellung, geprüfter neuer Wert und die Änderung für den Speicher."""
    store = state.settings_store
    row = next((f for f in store.listing() if f["key"] == fix.name), None)
    if row is None:
        raise FixError(f"Die Einstellung „{fix.name}“ gibt es in der Verwaltung nicht.")
    new = row["default"] if fix.zuruecksetzen else check(fix.name, fix.wert)
    if store.loosens({fix.name: new}):
        raise FixError(
            "Mehr Gerätesteuerung schaltet nur der Nutzer frei, auf der Seite Einstellungen."
        )
    if new == row["value"]:
        raise FixError(f"„{row['label']}“ steht schon auf {_show(new)}.")
    return row, new, fix.zuruecksetzen


def describe(state: "AppState", fix: Fix) -> str:
    """Prüft die Reparatur und sagt in einem Satz, was sie ändert. Wirft FixError, ValueError."""
    match fix:
        case SettingFix():
            row, new, _ = _setting(state, fix)
            later = "" if row["live"] else ", gilt nach einem Neustart"
            old = _show(row["value"])
            return f"Einstellung „{row['label']}“ von {old} auf {_show(new)} ändern{later}"
        case DeviceFix():
            spec, _ = _override(state, fix)
            parts = [
                f"Name wird „{fix.name}“" if fix.name else "",
                f"Raum wird „{fix.raum}“" if fix.raum else "",
                "sichtbar machen" if fix.sichtbar else "",
                "ausblenden" if fix.sichtbar is False else "",
                "sperren, Cat liest es dann nur noch" if fix.gesperrt else "",
                f"weitere Namen: {', '.join(fix.weitere_namen) or 'keine'}"
                if fix.weitere_namen is not None
                else "",
            ]
            return f"Gerät „{spec.name}“ ({spec.room}): {'; '.join(p for p in parts if p)}"
        case ForgetFix():
            row = _one(
                state.learner.listing(), lambda r: str(r["phrase"]), fix.satz, "Den Kurzbefehl"
            )
            return f"Gelernten Kurzbefehl „{row['phrase']}“ vergessen ({row['does']})"
        case TermFix():
            row = _one(
                state.lexicon.listing(), lambda r: str(r["term"]), fix.begriff, "Den Begriff"
            )
            return f"Erklärten Begriff „{row['term']}“ vergessen"
        case QuickFix():
            entry = _one(state.quick.store.all(), lambda e: e.name, fix.name, "Quick-Response")
            return f"Quick-Response „{entry.name}“ {'ein' if fix.an else 'aus'}schalten"
        case SkillFix():
            skill = _one(state.skills.store.all(), lambda s: s.name, fix.name, "Den Skill")
            if skill.status == "wish":
                raise FixError(f"Der Skill „{skill.name}“ ist noch nicht gebaut.")
            return f"Skill „{skill.name}“ {'ein' if fix.an else 'aus'}schalten"
        case RefreshFix():
            if state.devices.rediscover is None:
                raise FixError("openHAB ist nicht verbunden.")
            return "Geräteliste neu aus openHAB lesen"
        case RestartFix():
            if not restart_available():
                raise FixError("Cat läuft nicht im Container und kann sich nicht neu starten.")
            return "Cat neu starten (Chat, Sprache und Echo sind kurz weg)"


async def apply(state: "AppState", fix: Fix) -> None:
    """Führt eine Reparatur aus. Vorher wird noch einmal geprüft."""
    does = describe(state, fix)
    match fix:
        case SettingFix():
            _, new, reset = _setting(state, fix)
            store = state.settings_store
            live = store.save({}, [fix.name]) if reset else store.save({fix.name: new}, [])
            await apply_live(state, live)
        case DeviceFix():
            spec, override = _override(state, fix)
            await state.devices.set_override(spec.id, override)
        case ForgetFix():
            row = _one(
                state.learner.listing(), lambda r: str(r["phrase"]), fix.satz, "Den Kurzbefehl"
            )
            state.learner.forget(row["id"])
        case TermFix():
            state.lexicon.remove(fix.begriff)
        case QuickFix():
            entry = _one(state.quick.store.all(), lambda e: e.name, fix.name, "Quick-Response")
            entry.enabled = fix.an
            state.quick.store.put(entry)
        case SkillFix():
            skill = _one(state.skills.store.all(), lambda s: s.name, fix.name, "Den Skill")
            await state.skills.set_enabled(skill, fix.an, source="ui")
        case RefreshFix():
            assert state.devices.rediscover is not None
            try:
                await state.devices.rediscover()
            except DeviceError as exc:
                raise FixError(str(exc)) from exc
            await state.emit(state.devices.list_event())
        case RestartFix():
            restart_soon()
    await state.audit.record("doctor_fix", fix.model_dump(exclude_none=True), does, source="ui")
