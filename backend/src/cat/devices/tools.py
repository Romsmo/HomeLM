"""Werkzeuge für das Modell: list_devices, get_state, set_state, show_devices."""

import time
from typing import Any

from cat.agent.tools import Tool, ToolContext, ToolError
from cat.devices.commands import DeviceError, UnknownDevice, is_controllable
from cat.devices.models import DeviceInfo, DeviceSpec
from cat.devices.service import SHUTTER_STEMS, DeviceService, Suggestion
from cat.intents.replies import confirm_many, join_names, state_line
from cat.intents.text import fold, shutter_conflict, shutter_intent, tokenize
from cat.ws.protocol import StageShow

LIST_LIMIT = 25
_POSSESSIVE = frozenset("mein meine meinen meinem meiner meines".split())


def personal_refs(ref: str, speaker: str) -> list[str]:
    """Namen, die probiert werden: Mit erkanntem Sprecher zuerst "mein Rollo" -> "Rollo Roman"
    (Name der Person statt "mein"), danach unverändert. Ohne "mein" oder ohne Sprecher nur `ref`."""
    words = ref.split()
    kept = [w for w in words if fold(w).strip(".,!?") not in _POSSESSIVE]
    if not speaker or len(kept) == len(words) or not kept:
        return [ref]
    return [" ".join([*kept, speaker]), ref]


def ref_candidates(service: DeviceService, ref: str, ctx: ToolContext) -> list[str]:
    """Wie `personal_refs`, dazu der Name ohne den Raum des Satelliten, wenn ihn das Modell ergänzt
    hat und der Nutzer ihn gar nicht gesagt hat. Heißt ein Gerät genau so, gilt das zuerst:
    "Terrassenlicht Wohnzimmer" traf sonst den Verstärker im Wohnzimmer."""
    refs = personal_refs(ref, ctx.speaker)
    room = set(tokenize(ctx.room))
    if room and not room & set(tokenize(ctx.user_text)):
        kept = [w for w in ref.split() if not set(tokenize(w)) & room]
        if kept and len(kept) < len(ref.split()):
            short = " ".join(kept)
            refs = [short, *refs] if service.is_name(short) else [*refs, short]
    return refs


FULL_ROWS = 6  # bis dahin die vollständige Zeile (mit id), darüber kurz

_TYPE_DE = {
    "light": "Licht",
    "switch": "Schalter",
    "dimmer": "Dimmer",
    "shutter": "Rollladen",
    "thermostat": "Thermostat",
    "sensor": "Sensor",
    "lock": "Schloss",
    "door": "Tür",
    "garage": "Garage",
}


_STATE_WORDS = {
    "an": "an", "ein": "an", "on": "an", "eingeschaltet": "an",
    "aus": "aus", "off": "aus", "ausgeschaltet": "aus",
    "offen": "offen", "auf": "offen", "open": "offen", "oben": "offen",
    "zu": "zu", "geschlossen": "zu", "closed": "zu", "unten": "zu",
}  # fmt: skip
# Wortanfänge für Rollläden, Rollos, Jalousien und Markisen: Fragt der Nutzer nur danach, kommen
# alle Geräte dieses Typs (Markisen heißen nicht "Rollo").
_FILLER = frozenset(
    "oder sowie auch alle alles ganzen ganze einschliesslich inklusive samt".split()
)
_SHUTTER_STEMS = SHUTTER_STEMS
_STATE_TITLE = {"an": "An", "aus": "Aus", "offen": "Offen", "zu": "Zu"}


def _has_state(info: DeviceInfo, wanted: str) -> bool:
    """Passt der Zustand zu "an", "aus", "offen" oder "zu"? (Rollladen: 0 = offen, 100 = zu.)"""
    if not info.online or info.state is None:
        return False
    raw = info.state.upper()
    number = float(raw) if raw.replace(".", "", 1).isdigit() else None
    if info.type == "shutter" and number is not None:
        return number <= 0 if wanted == "offen" else number >= 100 and wanted == "zu"
    if info.type == "dimmer" and number is not None:
        return number > 0 if wanted == "an" else number <= 0 and wanted == "aus"
    return raw == {"an": "ON", "aus": "OFF", "offen": "OPEN", "zu": "CLOSED"}[wanted]


def _short_state(info: DeviceInfo) -> str:
    if not info.online:
        return "offline"
    if info.state is None:
        return "unbekannt"
    if info.type == "shutter" and info.state.replace(".", "", 1).isdigit():
        pos = float(info.state)
        return "offen" if pos <= 0 else "zu" if pos >= 100 else f"{info.state} % zu"
    return f"{info.state} {info.unit}".strip() if info.unit else info.state


def format_device(info: DeviceInfo) -> str:
    if not info.online:
        state = "offline"
    elif info.state is None:
        state = "unbekannt (kein Wert gemeldet)"
    else:
        state = _short_state(info)
    steuerbar = "steuerbar" if info.controllable else "nur lesbar"
    return (
        f"{info.id} | {info.name} | {info.room} | {_TYPE_DE[info.type]} | {state} | "
        f"Risiko {info.risk} | {steuerbar}"
    )


def _state_word(info: DeviceInfo) -> str:
    """Zustand für Aufzählungen: an, aus, offen, zu, sonst der Wert."""
    for word in ("an", "aus", "offen", "zu"):
        if _has_state(info, word):
            return word
    return _short_state(info)


def _unknown_text(
    exc: UnknownDevice, service: DeviceService | None = None, command: str | None = None
) -> str:
    """Statt zu raten: sagen, dass der Begriff unbekannt ist, und anbieten, ihn zu erklären.
    Der Vorschlag wird gemerkt: Ein "ja, das meine ich" lernt den Begriff (und führt den
    ursprünglichen Befehl aus)."""
    near = exc.near[:2]
    if service is not None and near and exc.ref:
        service.suggestion = Suggestion(exc.ref, list(near), command, time.monotonic())
    example = (
        f"Mit {exc.ref} meine ich {' und '.join(near)}" if near else f"Mit {exc.ref} meine ich ..."
    )
    return (
        f"„{exc.ref}“ kenne ich nicht, deshalb habe ich nichts gemacht. "
        f"Erkläre es mir, zum Beispiel: „{example}“."
    )


async def _first(refs: list[str], call: Any) -> Any:
    """Probiert die Namen der Reihe nach; der erste Treffer gilt, sonst der erste Fehler."""
    error: DeviceError | None = None
    for candidate in refs:
        try:
            return await call(candidate)
        except DeviceError as exc:
            error = error or exc
    assert error is not None
    raise error


async def _group_state(service: DeviceService, group: list[DeviceSpec], ctx: ToolContext) -> str:
    """Zustand mehrerer Geräte in einem Satz: "A, B und C sind alle zu." oder je Gerät."""
    infos = [await service.refresh_one(s, notify=False) for s in group]
    words = {_state_word(i) for i in infos}
    if len(words) == 1 and words <= set(_STATE_TITLE):
        text = f"{join_names([i.name for i in infos])} sind alle {words.pop()}."
    else:
        text = "; ".join(f"{i.name}: {_state_word(i)}" for i in infos) + "."
    ctx.final_replies.append(text)
    return text


def _resolve_personal(service: DeviceService, ref: str, ctx: ToolContext) -> list[DeviceSpec]:
    error: DeviceError | None = None
    for candidate in ref_candidates(service, ref, ctx):
        try:
            return service.resolve_many(candidate, control=True)
        except DeviceError as exc:
            error = error or exc
    assert error is not None
    raise error


def build_device_tools(service: DeviceService) -> list[Tool]:
    async def list_devices(args: dict[str, Any], ctx: ToolContext) -> str:
        room = args.get("room")
        room = room.strip() if isinstance(room, str) else ""
        query = args.get("query")
        query = query.strip() if isinstance(query, str) else ""
        wanted = args.get("state")
        if isinstance(wanted, str) and wanted.strip():
            wanted = _STATE_WORDS.get(wanted.strip().lower())
            if wanted is None:
                raise ToolError("state: an, aus, offen oder zu.")
        else:
            wanted = None
        term = service.lexicon.lookup(query) if service.lexicon is not None and query else None
        words = [t for t in tokenize(query) if len(t) >= 4 and t not in _FILLER]
        if term is not None:
            known = {i.id: i for i in service.snapshot(include_unlisted=True)}
            infos = [known[i] for i in term.ids if i in known]
        elif words and all(t[:5] in _SHUTTER_STEMS for t in words):
            infos = [i for i in service.snapshot(room or None) if i.type == "shutter"]
            stems = {t[:5] for t in words}
            if stems == {"marki"}:  # nur Markisen
                infos = [i for i in infos if "marki" in fold(f"{i.name} {i.room}")]
            elif "marki" not in stems:  # Rollos, Rollläden, Jalousien: ohne Markisen
                infos = [i for i in infos if "marki" not in fold(f"{i.name} {i.room}")]
        elif query:
            infos = service.search(query, 60)
            if room:
                infos = [i for i in infos if i.room.lower() == room.lower()]
        else:
            infos = service.snapshot(room or None)
        if wanted:
            before = infos
            infos = [i for i in infos if _has_state(i, wanted)]
            if not infos:
                text = f"Kein passendes Gerät ist {wanted}."
                if query and before:  # "Sind alle Rollos offen?": sagen, wie sie wirklich stehen
                    states = {_state_word(i) for i in before}
                    if len(states) == 1 and states <= set(_STATE_TITLE):
                        text = f"{join_names([i.name for i in before])} sind alle {states.pop()}."
                    else:
                        text += " " + "; ".join(f"{i.name}: {_state_word(i)}" for i in before) + "."
                ctx.final_replies.append(text)
                return text
            names = [f"{i.name} ({i.room})" for i in infos[:LIST_LIMIT]]
            more = len(infos) - len(names)
            text = f"{_STATE_TITLE[wanted]} sind: " + ", ".join(names)
            text += f" und {more} weitere." if more > 0 else "."
            ctx.final_replies.append(text)
            return text
        if not infos:
            if query:
                return f"Zu '{query}' gibt es kein Gerät."
            if room:
                return f"Im Raum '{room}' gibt es keine Geräte."
            return "Es sind keine Geräte freigegeben (Allowlist leer)."
        shown = infos[:LIST_LIMIT]
        if len(infos) <= FULL_ROWS:
            lines = ["id | Name | Raum | Typ | Zustand | Risiko | Steuerung"]
            lines += [format_device(i) for i in shown]
        else:
            # Lange Listen kurz halten: jede Zeile kostet auf der CPU Prompt-Zeit. Namen genügen,
            # get_state und set_state finden das Gerät damit selbst (id nur bei gleichen Namen).
            names = [i.name.lower() for i in shown]
            lines = [
                f"{i.name} ({i.room}): {_short_state(i)}"
                + ("" if i.controllable else " [nur lesbar]")
                + ("" if i.risk == "low" else f" [Risiko {i.risk}]")
                + (f" [id {i.id}]" if names.count(i.name.lower()) > 1 else "")
                for i in shown
            ]
        if len(infos) > len(shown):
            lines.append(
                f"... und {len(infos) - len(shown)} weitere. Mit room oder query eingrenzen."
            )
        if not query and not room:
            rooms: dict[str, int] = {}
            for info in infos:
                rooms[info.room] = rooms.get(info.room, 0) + 1
            lines.append("Räume: " + ", ".join(f"{r} ({n})" for r, n in sorted(rooms.items())))
            extra = len(service.specs) - len(service.listed_specs)
            if extra > 0:
                lines.append(
                    f"Dazu {extra} technische Geräte (Status, Anlagen), die nur über query "
                    "gefunden werden."
                )
        return "\n".join(lines)

    async def get_state(args: dict[str, Any], ctx: ToolContext) -> str:
        ref = args.get("device")
        if not isinstance(ref, str) or not ref:
            raise ToolError("Parameter 'device' fehlt.")
        group = service.named_group(ref)
        if group:  # "Wie sind die Markisen?", "Alle Rollos": alle Geräte dieses Namens
            return await _group_state(service, group, ctx)
        try:
            try:
                info = await _first(
                    ref_candidates(service, ref, ctx), lambda r: service.get_state(r)
                )
            except UnknownDevice:
                if not await service.refresh_catalog():  # neu in openHAB? sofort nachsehen
                    raise
                info = await _first(
                    ref_candidates(service, ref, ctx), lambda r: service.get_state(r)
                )
        except UnknownDevice as exc:
            # Kein einzelnes Gerät, aber vielleicht eine Gruppe ("Lichter", "Rollos"): auflisten.
            infos = [i for i in service.search(ref, 12) if i.type != "sensor"][:8]
            if infos:
                words = {_state_word(i) for i in infos}
                if len(infos) >= 2 and len(words) == 1 and words <= set(_STATE_TITLE):
                    text = f"{join_names([i.name for i in infos])} sind alle {words.pop()}"
                else:
                    text = f"Zu „{ref}“ gibt es: " + ", ".join(
                        f"{i.name} ({_state_word(i)})" for i in infos
                    )
                ctx.final_replies.append(text + ".")
                return text + "."
            ctx.clarify = _unknown_text(exc, service)
            raise ToolError(str(exc)) from exc
        except DeviceError as exc:
            raise ToolError(str(exc)) from exc
        final = state_line(service.resolve(info.id), info)
        lines = [format_device(info)]
        similar = service.similar_with_state(info)
        if similar:
            lines.append(
                "Hinweis: Für dieses Gerät meldet openHAB keinen Wert. Ähnliche Geräte mit Wert "
                "(ob sie dasselbe Gerät sind, ist unklar):"
            )
            lines += [format_device(i) for i in similar]
            first = similar[0]
            final += f" Ähnliches Gerät: {state_line(service.resolve(first.id), first)}"
        ctx.final_replies.append(final)
        return "\n".join(lines)

    async def set_state(args: dict[str, Any], ctx: ToolContext) -> str:
        ref, command = args.get("device"), args.get("command")
        if not isinstance(ref, str) or not isinstance(command, str):
            raise ToolError("Parameter 'device' und 'command' werden benötigt.")
        refreshed = False
        while True:
            try:
                targets = _resolve_personal(service, ref, ctx)
                if not any(is_controllable(t.type) for t in targets) and not refreshed:
                    # Nur ein Sensor gefunden: vielleicht gibt es das Gerät in openHAB neu.
                    refreshed = True
                    if await service.refresh_catalog():
                        continue
                break
            except UnknownDevice as exc:
                if not refreshed:  # neu in openHAB? sofort nachsehen, dann noch einmal
                    refreshed = True
                    if await service.refresh_catalog():
                        continue
                ctx.clarify = _unknown_text(exc, service, command.strip().lower())
                raise ToolError(str(exc)) from exc
            except DeviceError as exc:
                raise ToolError(str(exc)) from exc
        if (
            targets
            and all(t.type == "shutter" for t in targets)
            and command.strip().lower() in {"on", "off", "an", "aus", "ein"}
            and (intent := shutter_intent(ctx.user_text))
        ):
            command = intent  # "Schließe die Markisen" mit "off" vom Modell: gemeint ist runter
        if any(t.type == "shutter" for t in targets) and (
            word := shutter_conflict(ctx.user_text, command)
        ):
            raise ToolError(
                f'Der Nutzer will {word}, du hast aber "{command}" gesendet (up oder 0 Prozent = '
                "öffnen, down oder 100 Prozent = schließen). Nichts wurde geschaltet. Rufe "
                "set_state mit dem richtigen Befehl noch einmal auf."
            )
        done: list[tuple[DeviceSpec, str]] = []
        reports: list[str] = []
        errors: list[str] = []
        for spec in targets:
            try:
                result = await service.command_detailed(spec.id, command, source="agent")
            except DeviceError as exc:
                errors.append(str(exc))
                continue
            done.append((result.spec, result.command))
            reports.append(result.text)
        if not reports:
            raise ToolError("; ".join(errors))
        ctx.final_replies.append("\n".join([*confirm_many(done), *errors]))
        return "\n".join([*reports, *(f"Fehler: {e}" for e in errors)])

    async def show_devices(args: dict[str, Any], ctx: ToolContext) -> str:
        room = args.get("room")
        room = room.strip() if isinstance(room, str) else ""
        title = f"Geräte: {room}" if room else "Geräte"
        item = ctx.stage.add("devices", title, content=room)
        await ctx.emit(StageShow(item=item))
        return "Das Geräte-Panel mit Live-Zuständen wird auf der Stage angezeigt."

    room_param = {"type": "string", "description": "Raumname, z. B. Wohnzimmer (optional)."}
    return [
        Tool(
            name="list_devices",
            description=(
                "Listet Smart-Home-Geräte mit Raum, Typ, Zustand und Risiko, oder sucht sie: "
                "mit query (Name, Raum oder Stichwort, z. B. 'Rollo Roman') findest du jedes "
                "Gerät, auch technische. Nur diese Geräte existieren für dich."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "room": room_param,
                    "query": {"type": "string", "description": "Suchbegriff (optional)."},
                    "state": {
                        "type": "string",
                        "enum": ["an", "aus", "offen", "zu"],
                        "description": "Nur Geräte in diesem Zustand (optional).",
                    },
                },
            },
            handler=list_devices,
        ),
        Tool(
            name="get_state",
            description="Liest den aktuellen Zustand eines Geräts (id oder Name).",
            parameters={
                "type": "object",
                "properties": {"device": {"type": "string", "description": "id oder Name."}},
                "required": ["device"],
            },
            handler=get_state,
        ),
        Tool(
            name="set_state",
            description=(
                "Steuert ein Gerät. Befehle: on/off (Licht, Schalter, Dimmer), Zahl 0-100 "
                "(Dimmer: Helligkeit; Rollladen: Prozent geschlossen, 0 = ganz offen, "
                "100 = ganz zu), up/down/stop (Rollladen), Zahl 5-30 (Thermostat), "
                "lock/unlock (Schloss), open/close (Tür, Garage). Bei Risiko high fragt das "
                "System den Nutzer selbst um Bestätigung; behaupte nie, etwas sei erledigt, "
                "solange das Werkzeug keinen Erfolg meldet."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "device": {"type": "string", "description": "id oder Name."},
                    "command": {"type": "string", "description": "Befehl, siehe Beschreibung."},
                },
                "required": ["device", "command"],
            },
            handler=set_state,
            risk="medium",
        ),
        Tool(
            name="show_devices",
            description="Zeigt ein Live-Panel der Geräte (mit Schaltern) auf der Stage.",
            parameters={"type": "object", "properties": {"room": room_param}},
            handler=show_devices,
        ),
    ]
