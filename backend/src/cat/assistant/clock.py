"""Timer, Wecker und Erinnerungen: speichern, rechtzeitig auslösen, klingeln, stoppen."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from cat.assistant import timeparse as tp
from cat.assistant.speakers import Speaker, Speakers, same_room
from cat.assistant.store import JsonStore

log = logging.getLogger("cat.assistant")

Kind = Literal["timer", "alarm", "reminder", "sleep", "switch"]

SLEEP_MAX_S = 20.0  # spätestens dann neu nachsehen (die Uhr kann gestellt worden sein)
LATE_S = 5 * 60.0  # länger zu spät (Cat war aus): nicht mehr klingeln, nur melden
SNOOZE_S = 9 * 60.0
RING_REPEATS = 20  # so oft wiederholt ein Pi-Satellit die Ansage
RING_GAP_S = 6.0
RING_KEEP_S = 10 * 60.0  # so lange lässt sich noch "schlummern" sagen
BROWSER_RING_S = 120.0
JUST_RANG_S = 20.0  # "Stopp" direkt nach dem Ende meint noch das Klingeln
SAY_FIRST_S = 8.0  # so lange darf die Ansage das Klingeln am Echo aufhalten
REMIND_AGAIN_S = 60.0
MAX_ENTRIES = 200


@dataclass
class Entry:
    id: str
    kind: Kind
    label: str
    room: str | None
    due: float  # Unixzeit, bei pausiertem Timer ohne Bedeutung
    total: float = 0.0  # Länge eines Timers
    left: float | None = None  # pausiert: so viel fehlt noch
    repeat: tuple[int, ...] = ()
    hour: int = 0
    minute: int = 0
    devices: tuple[str, ...] = ()  # "switch": diese Geräte schalten ...
    command: str = ""  # ... mit diesem Befehl

    @property
    def running(self) -> bool:
        return self.left is None


@dataclass(eq=False)
class Ring:
    entry: Entry
    started: float
    waiting: set[str] = field(default_factory=set)  # Echo Dots, die noch klingeln
    task: asyncio.Task[None] | None = None
    browser_only: bool = False  # kein Lautsprecher verbunden: nur der Browser klingelt
    quiet_at: float | None = None  # am Gerät beendet


def _entry(raw: Any) -> Entry:
    data = {
        **raw,
        "repeat": tuple(int(d) for d in raw.get("repeat", ())),
        "devices": tuple(str(d) for d in raw.get("devices", ())),
    }
    entry = Entry(**data)
    if entry.kind not in ("timer", "alarm", "reminder", "sleep", "switch"):
        raise ValueError("unbekannte Art")
    entry.due = float(entry.due)
    return entry


class Clock:
    def __init__(
        self,
        store: JsonStore,
        speakers: Speakers,
        timezone: str,
        on_change: Callable[[], Awaitable[None]],
        on_sleep: Callable[[str | None], Awaitable[None]],
        on_switch: Callable[[Entry], Awaitable[None]],
    ) -> None:
        self._store = store
        self._speakers = speakers
        self._zone = ZoneInfo(timezone)
        self._on_change = on_change
        self._on_sleep = on_sleep
        self._on_switch = on_switch
        self.entries: list[Entry] = []
        self.rings: list[Ring] = []
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        for raw in store.load().get("entries", []):
            try:
                self.entries.append(_entry(raw))
            except (TypeError, ValueError, KeyError, AttributeError) as exc:
                log.warning("Eintrag übersprungen: %s", exc)

    def now(self) -> datetime:
        return datetime.fromtimestamp(time.time(), self._zone)

    def moment(self, entry: Entry) -> datetime:
        return datetime.fromtimestamp(entry.due, self._zone)

    # --- Lebenszyklus ---

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        tasks = [t for t in (self._task, *(r.task for r in self.rings)) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Zeitgeber: Auslösen fehlgeschlagen")
            due = min((e.due for e in self.entries if e.running), default=None)
            wait = SLEEP_MAX_S if due is None else min(max(due - time.time(), 0.05), SLEEP_MAX_S)
            try:
                await asyncio.wait_for(self._wake.wait(), wait)
            except TimeoutError:
                pass
            self._wake.clear()

    async def tick(self) -> None:
        """Löst alles aus, was fällig ist."""
        now = time.time()
        stale = [r for r in self.rings if now - r.started > RING_KEEP_S]
        for ring in stale:
            self._end(ring)
        due = [e for e in self.entries if e.running and e.due <= now]
        for entry in due:
            fired = Entry(**asdict(entry))
            if entry.repeat:
                after = max(self.now(), self.moment(entry))
                entry.due = tp.next_repeat(
                    entry.repeat, entry.hour, entry.minute, after
                ).timestamp()
            else:
                self.entries.remove(entry)
            if entry.kind == "sleep":
                await self._on_sleep(entry.room)
            elif now - fired.due > LATE_S:
                await self._speakers.note(f"Verpasst, weil Cat aus war: {self.describe(fired)}.")
            elif entry.kind == "switch":
                await self._on_switch(fired)
            else:
                self._ring(fired)
        if due or stale:
            await self.changed()

    async def changed(self) -> None:
        await self._store.save({"entries": [asdict(e) for e in self.entries]})
        self._wake.set()
        await self._on_change()

    # --- Klingeln ---

    def _ring(self, entry: Entry) -> None:
        speakers = self._speakers.in_room(entry.room) or self._speakers.all()
        ring = Ring(entry, time.time(), browser_only=not speakers)
        if entry.kind != "reminder":
            ring.waiting = {s.id for s in speakers if s.device}
        self.rings.append(ring)
        ring.task = asyncio.create_task(self._sound(ring, speakers))
        log.info("Klingelt: %s auf %d Geräten", entry.kind, len(speakers))

    async def _sound(self, ring: Ring, speakers: list[Speaker]) -> None:
        entry = ring.entry
        text = self.call(entry)
        await self._speakers.note(text)
        if ring.browser_only:
            return
        if entry.kind == "reminder":
            await self._speakers.say(text, speakers)
            await asyncio.sleep(REMIND_AGAIN_S)
            await self._speakers.say(f"Noch einmal: {text}", speakers)
            return
        others = [s for s in speakers if not s.device]
        await asyncio.gather(
            *(self._ring_device(ring, s, text) for s in speakers if s.device),
            self._repeat(text, others),
        )

    async def _ring_device(self, ring: Ring, speaker: Speaker, text: str) -> None:
        """Der Echo klingelt selbst: "Stopp", Aktivierungswort und Taste beenden es dort."""
        assert speaker.device is not None
        if ring.entry.label:
            try:
                await asyncio.wait_for(self._speakers.say(text, [speaker]), SAY_FIRST_S)
            except TimeoutError:
                log.info("Ansage auf %s dauert zu lange, es klingelt sofort", speaker.id)
        if speaker.id in ring.waiting:
            speaker.device.finish_timer(ring.entry.id, ring.entry.label or KIND[ring.entry.kind])

    async def _repeat(self, text: str, speakers: list[Speaker]) -> None:
        for _ in range(RING_REPEATS if speakers else 0):
            await self._speakers.say(text, speakers)
            await asyncio.sleep(RING_GAP_S)

    def _end(self, ring: Ring) -> None:
        if ring in self.rings:
            self.rings.remove(ring)
        if ring.task:
            ring.task.cancel()

    async def silence(self) -> bool:
        """Beendet alles, was klingelt. False, wenn nichts klingelt."""
        rings = list(self.rings)
        for ring in rings:
            self._end(ring)
            for speaker in self._speakers.all():
                if speaker.device and speaker.id in ring.waiting:
                    speaker.device.press("alarm_stop")
        if rings:
            await self.changed()
        return bool(rings)

    async def device_quiet(self, device_id: str) -> None:
        """Am Echo beendet (Taste, "Stopp" oder Aktivierungswort): Dann ist es überall aus."""
        ended = [r for r in self.rings if device_id in r.waiting]
        for ring in ended:
            ring.waiting.discard(device_id)
            ring.quiet_at = time.time()
            if ring.task and not ring.waiting:
                ring.task.cancel()
        if ended:
            await self._on_change()

    @staticmethod
    def is_sounding(ring: Ring) -> bool:
        if ring.browser_only:
            return time.time() - ring.started < BROWSER_RING_S
        return bool(ring.waiting) or bool(ring.task and not ring.task.done())

    @property
    def stoppable(self) -> bool:
        """Meint "Stopp" gerade ein Klingeln?"""
        now = time.time()
        return any(
            self.is_sounding(r) or (r.quiet_at is not None and now - r.quiet_at < JUST_RANG_S)
            for r in self.rings
        )

    def last_ring(self) -> Ring | None:
        return self.rings[-1] if self.rings else None

    async def snooze(self, seconds: float = SNOOZE_S) -> Entry | None:
        ring = self.last_ring()
        if ring is None:
            return None
        old = ring.entry
        await self.silence()
        return await self.add(
            "alarm" if old.kind == "timer" else old.kind,
            old.label,
            old.room,
            time.time() + seconds,
        )

    # --- Ändern ---

    async def add(
        self,
        kind: Kind,
        label: str,
        room: str | None,
        due: float,
        *,
        total: float = 0.0,
        when: tp.When | None = None,
        devices: tuple[str, ...] = (),
        command: str = "",
    ) -> Entry:
        if len(self.entries) >= MAX_ENTRIES:
            raise ValueError(
                "Es sind schon zu viele Einträge gespeichert. Lösch bitte erst welche."
            )
        entry = Entry(uuid.uuid4().hex[:12], kind, label, room, due, total)
        entry.devices, entry.command = devices, command
        if when is not None and when.repeat:
            moment = self.moment(entry)
            entry.repeat, entry.hour, entry.minute = when.repeat, moment.hour, moment.minute
        self.entries.append(entry)
        self.entries.sort(key=lambda e: e.due)
        self._mirror(entry)
        await self.changed()
        return entry

    async def remove(self, entries: list[Entry]) -> None:
        for entry in entries:
            if entry in self.entries:
                self.entries.remove(entry)
                if entry.kind == "timer":
                    for speaker in self._speakers.in_room(entry.room):
                        if speaker.device:
                            speaker.device.cancel_timer(entry.id)
        await self.changed()

    async def restore(self, entries: list[Entry]) -> None:
        """Gelöschte Einträge zurückholen, soweit ihre Zeit noch nicht vorbei ist."""
        for entry in entries:
            if entry not in self.entries and (entry.left is not None or entry.due > time.time()):
                self.entries.append(entry)
                self._mirror(entry)
        self.entries.sort(key=lambda e: e.due)
        await self.changed()

    async def shift(self, entry: Entry, seconds: float) -> bool:
        """Verlängern oder verkürzen. False, wenn danach nichts übrig bliebe."""
        if self.left(entry) + seconds <= 0:
            return False
        if entry.left is not None:
            entry.left += seconds
        else:
            entry.due += seconds
        entry.total = max(entry.total + seconds, self.left(entry))
        self._mirror(entry)
        await self.changed()
        return True

    async def pause(self, entry: Entry) -> None:
        if entry.running:
            entry.left = max(1.0, entry.due - time.time())
            self._mirror(entry)
            await self.changed()

    async def resume(self, entry: Entry) -> None:
        if entry.left is not None:
            entry.due, entry.left = time.time() + entry.left, None
            self._mirror(entry)
            await self.changed()

    async def move(self, entry: Entry, due: float) -> None:
        entry.due = due
        moment = self.moment(entry)
        entry.hour, entry.minute = moment.hour, moment.minute
        await self.changed()

    async def rename_room(self, old: str, new: str) -> None:
        moved = [e for e in self.entries if e.room and same_room(e.room, old)]
        for entry in moved:
            entry.room = new
        if moved:
            await self.changed()

    # --- Echo Dot: laufende Timer am Lichtring ---

    def _mirror(self, entry: Entry) -> None:
        if entry.kind != "timer":
            return  # ein Wecker als Timer würde die ganze Nacht leuchten
        for speaker in self._speakers.in_room(entry.room):
            if speaker.device:
                self._show(speaker.device, entry)

    def _show(self, device: Any, entry: Entry) -> None:
        device.show_timer(entry.id, entry.label, entry.total, self.left(entry), entry.running)

    def resend(self, device: Any, room: str) -> None:
        """Nach einer neuen Verbindung kennt das Gerät Cats Timer nicht mehr."""
        for entry in self.entries:
            if entry.kind == "timer" and entry.room and entry.room == room:
                self._show(device, entry)

    # --- Auskunft ---

    def of(self, *kinds: Kind) -> list[Entry]:
        return [e for e in self.entries if e.kind in kinds]

    @staticmethod
    def left(entry: Entry) -> float:
        return entry.left if entry.left is not None else max(0.0, entry.due - time.time())

    def name(self, entry: Entry) -> str:
        """ "Pizza-Timer", "10-Minuten-Timer", "Wecker", "Wecker „Sport“"."""
        if entry.kind == "timer":
            return f"{entry.label or tp.short_length(entry.total)}-Timer"
        if entry.kind == "alarm":
            return f"Wecker „{entry.label}“" if entry.label else "Wecker"
        return entry.label if entry.kind == "switch" else f"Erinnerung „{entry.label}“"

    def when(self, entry: Entry) -> str:
        if entry.repeat:
            return f"{tp.say_repeat(entry.repeat)} um {tp.say_time(self.moment(entry))}"
        return tp.say_moment(self.moment(entry), self.now())

    def describe(self, entry: Entry) -> str:
        if entry.kind == "timer":
            rest = tp.say_duration(self.left(entry))
            return f"{self.name(entry)}, {'pausiert, ' if not entry.running else ''}noch {rest}"
        if entry.kind == "reminder":
            return f"{self.when(entry)}: {entry.label}"
        if entry.kind == "switch":
            return f"{entry.label} {self.when(entry)}"
        return f"{self.name(entry)} {self.when(entry)}"

    def call(self, entry: Entry) -> str:
        """Was Cat beim Auslösen sagt."""
        if entry.kind == "timer":
            return f"Dein {self.name(entry)} ist abgelaufen."
        if entry.kind == "alarm":
            clock = tp.say_time(self.now())
            return (
                f"{entry.label}. Es ist {clock}." if entry.label else f"Es ist {clock}, aufwachen!"
            )
        return f"Erinnerung: {entry.label}."

    def listing(self) -> dict[str, Any]:
        return {
            "entries": [
                {
                    "id": e.id,
                    "kind": e.kind,
                    "name": self.name(e),
                    "when": self.when(e) if e.kind != "timer" else "",
                    "due": e.due if e.running else None,
                    "left": e.left,
                    "total": e.total,
                    "room": e.room,
                    "repeats": bool(e.repeat),
                }
                for e in self.entries
                if e.kind != "sleep"
            ],
            "ringing": [
                {
                    "id": r.entry.id,
                    "text": self.call(r.entry),
                    "browser": r.browser_only,  # kein Lautsprecher da: Der Browser klingelt
                }
                for r in self.rings
                if self.is_sounding(r)
            ],
            "now": time.time(),
        }


KIND: dict[str, str] = {"timer": "Timer", "alarm": "Wecker", "reminder": "Erinnerung"}
