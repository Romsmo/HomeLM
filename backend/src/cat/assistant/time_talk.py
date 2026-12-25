"""Sprachbefehle für Timer, Wecker und Erinnerungen."""

import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime

from cat.assistant import timeparse as tp
from cat.assistant.clock import Clock, Entry, Kind
from cat.assistant.turn import Done, Turn
from cat.assistant.words import NUM, flat, join, tidy

MAX_TIMER_S = 7 * 86400
MAX_ROWS = 5  # so viele Einträge werden höchstens vorgelesen
Act = Callable[[list[Entry]], Awaitable[Done]]

_CANCEL = re.compile(
    r"\b(?:losch\w*|stopp?e?n?|beende\w*|abbrechen|brich|breche?|entfern\w*|storniere?n?|"
    r"deaktivier\w*|ausschalten|ausmachen|aus|weg)\b"
)
_PAUSE = re.compile(r"\b(?:pausier\w*|pause|anhalten|halte?|unterbrich|unterbrechen)\b")
_RESUME = re.compile(r"\b(?:weiter\w*|fortsetzen|fort|fortfuhren)\b")
_MORE = re.compile(r"\b(?:verlanger\w*|langer|mehr|dazu|drauf|erhoh\w*|hinzu)\b")
_LESS = re.compile(r"\b(?:verkurz\w*|kurzer|weniger|ab|reduzier\w*)\b")
_MOVE = re.compile(r"\b(?:verschieb\w*|verleg\w*|ander\w*)\b")
_ALL = re.compile(r"\b(?:alle[ns]?|samtliche)\b")
_QUERY = re.compile(
    r"^(?:wie lange?|wie viel|wieviel|wie viele|welche[rs]?|was fur|wann|auf wann|um wie viel|"
    r"lauft|laufen|habe ich|haben wir|gibt es|ist (?:ein|der|mein)|sind|zeige?|nenne?|sage?|"
    r"was (?:macht|ist mit))\b"
)
# Sätze über Timer, die keine Bedienung sind ("Was ist ein Timer?", "Wie funktioniert ...").
_ABOUT = re.compile(
    r"^(?:was ist (?:ein|der)|was sind|wie (?:funktionier|geht|stell)|warum|wieso|kannst)"
)

_TIMER = re.compile(r"\b(?:[\w-]*timer[ns]?|countdowns?|eieruhr|kurzzeitwecker)\b")
_SET_LEAD = re.compile(
    r"^(?:(?:stelle?|starte?|setze?|mache?|aktiviere?|erstelle?|richte|lege?|beginne?|neuer?|"
    r"noch|gib|ich (?:brauche|mochte|hatte gerne?|will)|programmiere?)\b|(?:einen?|den)?\s*[\w-]*timer|"
    rf"(?:einen?\s+)?{NUM}|(?:eine\s+)?halbe|(?:einen?\s+)?countdown|eieruhr)"
)
_NAME_BEFORE = re.compile(r"\b(?P<n>[\w-]+?)(?:\s*-\s*|\s+)?timer\b")
_NAME_AFTER = (
    re.compile(r"\b(?:namens|mit (?:dem )?namen|genannt|mit der bezeichnung)\s+(?P<n>.+)$"),
    re.compile(r"\bfur\s+(?:(?:die|den|das|der|meine[nr]?|mein|unsere[nr]?)\s+)?(?P<n>.+)$"),
    re.compile(r"\btimer\s+(?P<n>[a-z][\w-]{2,})\s*$"),  # "Timer Nudeln acht Minuten"
)
# "Stell zwei Timer, einen auf fünf und einen auf zehn Minuten"
_TWO_TIMERS = re.compile(
    rf"\bzwei timer\b,?\s*(?:(?:einen|auf|fur|mit|von|uber)\s+)*(?P<a>{NUM})\s*(?P<ua>[a-z]+)?\s*(?:,|und)\s+"
    rf"(?:(?:einen|den anderen|auf|fur|mit|von|uber)\s+)*(?P<b>{NUM})\s*(?P<ub>[a-z]+)$"
)
_NOT_A_NAME = frozenset(
    """ein eine einen einem den der die das neu neuen neuer noch zweiten dritten weiteren mir uns bitte
    mal alle allen meinen mein meine kurzzeit countdown stell stelle stopp stoppe losch losche starte
    start setz setze mach mache minuten minute stunden stunde sekunden auf timer brauche will mochte
    um pausiere verlangere verkurze laufende laufenden kein und im in letzten ersten an ab los
    jetzt danke stellen starten setzen machen anmachen anstellen einstellen aktivieren programmieren
    fur von mit""".split()
)

_WITH_SOUND = re.compile(r"\bmit (?!dem (?:namen|label|titel)\b|namen\b)[a-z]")
_ALARM = re.compile(r"\b(?:wecker[ns]?|weckzeit(?:en)?|alarm)\b|^weck(?:e|st)?\b")
_WAKE_ME = re.compile(r"^weck(?:e|st)?\s+(?:du\s+)?(?:mich|uns)\b|\b(?:mich|uns)\b.*\bwecken$")
_ALARM_SET = re.compile(
    r"^(?:(?:stelle?|setze?|mache?|aktiviere?|erstelle?|richte|neuer?|programmiere?|starte?)\b|"
    r"(?:einen?|den|mein(?:en)?)?\s*wecker\b)"
)

_REMIND = re.compile(r"^(?:erinnere?|erinnerst)\s+(?:du\s+)?(?:mich|uns)\b\s*(?:bitte\s+)?")
_REMIND_NOUN = re.compile(
    r"^(?:(?:stelle?|erstelle?|mache?|setze?|lege?|neue)\s+)?(?:(?:mir|uns|bitte|eine?|neue)\s+)*"
    r"erinnerung\s+(?=(?:an|fur|dass|um|in|am|zum|auf|heute|morgen|ubermorgen)\b)"
)
_REMINDERS = re.compile(r"\berinnerung(?:en)?\b")
_REMINDERS_ASK = re.compile(
    r"^(?:(?:welche|was fur|wie viele)\s+(?:offenen?\s+)?erinnerungen\s+"
    r"(?:habe ich|haben wir|gibt es|sind|stehen|hast du)\b.*|"
    r"(?:habe ich|haben wir|gibt es)\s+(?:noch\s+|offene\s+)*erinnerungen\b.*|"
    r"(?:zeige?|nenne?|lies|sage?)\s+(?:(?:mir|uns|bitte)\s+)*(?:meine|die|alle)\s+erinnerungen(?:\s+vor|\s+an)?|"
    r"(?:meine\s+)?erinnerungen|(?:an was|woran)\s+(?:wolltest|sollst|willst)\s+du\s+mich\s+erinnern)$"
)
_REMINDER_LEAD = re.compile(
    r"^(?:(?:bitte|daran|nochmal|noch einmal|mal|dann|auch|immer|wieder|zu|,)\s*)+"
)
_DASS_ICH = re.compile(r"^(?:dass|das)\s+(?:ich|wir)\s+(?:noch\s+|mal\s+)*")
_LEAD_WORD = re.compile(r"^(?:dass|an|fur|ans)\s+(?:(?:den|die|das|dem|der|mein(?:en|e)?)\s+)?")
_MODAL = re.compile(r"\s+(?:muss|mussen|soll|sollen|sollte|wollte|will|mochte|darf|kann)$")
_ZU = re.compile(
    r"^(?P<pre>an|ab|auf|aus|ein|mit|raus|rein|rauf|runter|hoch|zuruck|weg|vor|nach|los|um|her|hin|bei|"
    r"durch|fest|vorbei|zu|heraus|hinaus|weiter)zu(?P<verb>\w+(?:en|rn|ln))$"
)
_BARE = re.compile(rf"^(?:{NUM})$")


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _stem(label: str) -> str:
    """ "Nudeln" -> "nude": So passt auch "den Nudel-Timer"."""
    plain = flat(label)
    return plain[: max(4, len(plain) - 2)]


def reminder_text(rest: str) -> str:
    """ "daran, dass ich den Müll rausbringen muss" -> "Den Müll rausbringen"."""
    rest = tidy(rest)
    if lead := _REMINDER_LEAD.match(flat(rest)):
        rest = tidy(rest[lead.end() :])
    plain = flat(rest)
    if found := _DASS_ICH.match(plain):
        rest = rest[found.end() :]
        if modal := _MODAL.search(flat(rest)):
            rest = rest[: modal.start()]
        elif flat(rest).endswith("e"):  # "Mama anrufe" -> "Mama anrufen"
            rest += "n"
    elif found := _LEAD_WORD.match(plain):
        rest = rest[found.end() :]
    words = rest.split()
    if words and (joined := _ZU.match(flat(words[-1]))):  # "rauszubringen"
        cut = joined.end("pre")
        words[-1] = words[-1][:cut] + words[-1][cut + 2 :]
    elif len(words) > 2 and flat(words[-2]) == "zu" and flat(words[-1]).endswith("n"):
        del words[-2]  # "Milch zu kaufen"
    return _upper(tidy(" ".join(words)))[:200]


class TimeTalk:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def handle(self, turn: Turn) -> Done | None:
        plain = turn.plain
        if _ABOUT.match(plain) and not plain.startswith("wie geht es"):
            return None
        if _REMIND.match(plain) or _REMIND_NOUN.match(plain) or _REMINDERS.search(plain):
            return await self._reminders(turn)
        if _TIMER.search(plain):
            return await self._timers(turn)
        if _ALARM.search(plain) or _WAKE_ME.search(plain):
            return await self._alarms(turn)
        return None

    # --- Auswahl ---

    def _pick(self, plain: str, entries: list[Entry]) -> list[Entry]:
        """Die genannten Einträge: per Name, Länge oder Uhrzeit, sonst alle Kandidaten."""
        if _ALL.search(plain):
            return entries
        named = [e for e in entries if e.label and _stem(e.label) in plain]
        if named:
            longest = max(len(e.label) for e in named)
            return [e for e in named if len(e.label) == longest]
        length = tp.find_duration(plain)
        if length:
            same = [e for e in entries if e.kind == "timer" and e.total == length[0]]
            if same:
                return same
        when = tp.parse_when(plain, self.clock.now())
        if when.hour is not None or when.repeat or when.day:
            hits = []
            for entry in entries:
                moment = self.clock.moment(entry)
                hour_ok = when.hour is None or (
                    moment.minute == when.minute
                    and (
                        moment.hour == when.hour or not when.exact and moment.hour % 12 == when.hour
                    )
                )
                day_ok = when.day is None or moment.date() == when.day
                if hour_ok and day_ok and (not when.repeat or when.repeat == entry.repeat):
                    hits.append(entry)
            if hits:
                return hits
        return entries

    async def _choose(self, turn: Turn, entries: list[Entry], what: str, act: Act) -> Done:
        """Führt `act` für den gemeinten Eintrag aus und fragt nach, wenn es mehrere sein können."""
        hits = self._pick(turn.plain, entries)
        if len(hits) == 1 or _ALL.search(turn.plain):
            return await act(hits)

        async def again(answer: Turn) -> Done | None:
            alive = [e for e in hits if e in self.clock.entries]
            chosen = self._pick(answer.plain, alive)
            if not chosen or len(chosen) == len(alive) and not _ALL.search(answer.plain):
                return None
            return await act(chosen)

        rows = join(list(dict.fromkeys(self._short(e) for e in hits))[:MAX_ROWS], "oder")
        return Done(f"{what} meinst du: {rows}?", "ask", again)

    def _short(self, entry: Entry) -> str:
        """Woran man einen Eintrag in einer Rückfrage erkennt."""
        if entry.kind == "timer":
            return self.clock.name(entry)
        return self.clock.when(entry) if entry.kind == "alarm" else f"„{entry.label}“"

    def _rows(self, entries: list[Entry]) -> str:
        rows = [f"{_upper(self.clock.describe(e))}." for e in entries[:MAX_ROWS]]
        more = len(entries) - MAX_ROWS
        return " ".join(rows) + (f" Und {more} weitere." if more > 0 else "")

    # --- Timer ---

    async def _timers(self, turn: Turn) -> Done | None:
        plain = turn.plain
        timers = self.clock.of("timer")
        length = tp.find_duration(plain)
        setting = bool(_SET_LEAD.match(plain))
        none = Done("Es läuft gerade kein Timer.", "timer_query")
        if _QUERY.match(plain):
            if not timers:
                return none
            hits = self._pick(plain, timers)
            return Done(self._rows(hits), "timer_query")
        if length and (_MORE.search(plain) or _LESS.search(plain)):
            if not timers:
                return none
            sign = 1 if _MORE.search(plain) else -1
            # Die Dauer im Satz ist die Änderung, nicht der Name des Timers.
            blind = Turn(tp.cut(turn.text, [length[1]]), turn.channel, turn.room)
            return await self._choose(
                blind, timers, "Welchen Timer", lambda hits: self._shift(hits, sign * length[0])
            )
        if _RESUME.search(plain):
            paused = [t for t in timers if not t.running]
            if not paused:
                return Done("Es ist kein Timer pausiert.", "timer_resume")
            return await self._choose(turn, paused, "Welchen Timer", self._resume)
        if _PAUSE.search(plain):
            running = [t for t in timers if t.running]
            return (
                await self._choose(turn, running, "Welchen Timer", self._pause) if running else none
            )
        if _CANCEL.search(plain):
            return (
                await self._choose(turn, timers, "Welchen Timer", self._cancel) if timers else none
            )
        if not setting or re.search(r"\b(?:wissen|was|wie|warum)\b", plain):
            return None
        return await self._new_timer(turn, length)

    async def _new_timer(self, turn: Turn, length: tuple[float, tp.Span] | None) -> Done:
        if both := _TWO_TIMERS.search(turn.plain):
            unit = both["ub"]
            lengths = [
                tp.find_duration(f"{n} {u}")
                for n, u in ((both["a"], both["ua"] or unit), (both["b"], unit))
            ]
            if all(lengths):
                told = [await self._start(turn, "", found[0]) for found in lengths if found]
                return Done(" ".join(t.text for t in told), "timer_set")
        label = self._timer_name(turn, length[1] if length else None)
        now = self.clock.now()
        if length is None:
            until = tp.resolve(tp.parse_when(turn.plain, now), now, guess_evening=True)
            if until is None:

                async def with_length(answer: Turn) -> Done | None:
                    text = f"{answer.plain} minuten" if _BARE.match(answer.plain) else answer.plain
                    found = tp.find_duration(text)
                    return await self._start(turn, label, found[0]) if found else None

                return Done("Wie lange soll der Timer laufen?", "ask", with_length)
            length = (until.timestamp() - now.timestamp(), (0, 0))
        return await self._start(turn, label, length[0])

    async def _start(self, turn: Turn, label: str, seconds: float) -> Done:
        if not 1 <= seconds <= MAX_TIMER_S:
            return Done("Ein Timer kann höchstens 7 Tage laufen.", "timer_set")
        entry = await self.clock.add(
            "timer", label, turn.room, time.time() + seconds, total=seconds
        )
        name = f"{label}-Timer" if label else "Timer"
        return Done(f"{name} läuft, {tp.say_duration(entry.total)}.", "timer_set")

    @staticmethod
    def _timer_name(turn: Turn, span: tp.Span | None) -> str:
        text = tp.cut(turn.text, [span]) if span else turn.text
        plain = flat(text)
        for pattern in _NAME_AFTER:
            if found := pattern.search(plain):
                name = tidy(text[found.start("n") : found.end("n")])
                name = re.sub(r"(?i)\s+(?:auf|von|mit|an|ein|stellen|starten)$", "", name).strip()
                if name and flat(name) not in _NOT_A_NAME:
                    return _upper(name)[:60]
        for found in _NAME_BEFORE.finditer(plain):
            name = tidy(text[found.start("n") : found.end("n")])
            if name and flat(name) not in _NOT_A_NAME and not name[0].isdigit():
                return _upper(name)[:60]
        return ""

    async def _shift(self, entries: list[Entry], seconds: float) -> Done:
        entry = entries[0]
        if not await self.clock.shift(entry, seconds):
            return Done("So viel Zeit hat der Timer nicht mehr.", "timer_shift")
        return Done(f"Okay, {self.clock.describe(entry)}.", "timer_shift")

    async def _pause(self, entries: list[Entry]) -> Done:
        for entry in entries:
            await self.clock.pause(entry)
        return Done(f"Okay, {join([self.clock.describe(e) for e in entries])}.", "timer_pause")

    async def _resume(self, entries: list[Entry]) -> Done:
        for entry in entries:
            await self.clock.resume(entry)
        return Done(f"Okay, {join([self.clock.describe(e) for e in entries])}.", "timer_resume")

    async def _cancel(self, entries: list[Entry]) -> Done:
        kind = entries[0].kind
        names = join([self.clock.name(e) for e in entries])
        await self.clock.remove(entries)
        verb = "ist" if len(entries) == 1 else "sind"
        if len(entries) > 3:
            words: dict[Kind, str] = {
                "timer": "Timer",
                "alarm": "Wecker",
                "reminder": "Erinnerungen",
            }
            names = f"{len(entries)} {words[kind]}"
        return Done(f"Okay, {names} {verb} gelöscht.", f"{kind}_cancel")

    # --- Wecker ---

    async def _alarms(self, turn: Turn) -> Done | None:
        plain = turn.plain
        if re.search(r"\b(?:hat|hatte|war)\b", plain):  # "Mein Wecker hat nicht geklingelt"
            return None
        alarms = self.clock.of("alarm")
        none = Done("Es ist kein Wecker gestellt.", "alarm_query")
        length = tp.find_duration(plain)
        way = re.search(r"\b(?:(?P<early>fruher|eher|vor)|spater|nach hinten)\b", plain)
        shifted = bool(length and way and alarms)  # "Weck mich eine halbe Stunde später"
        if not shifted and _WAKE_ME.search(plain) and not re.search(r"\bnicht\b", plain):
            return await self._new_alarm(turn)
        if _QUERY.match(plain):
            if not alarms:
                return none
            return Done(self._rows(alarms), "alarm_query")
        now = self.clock.now()
        if _MOVE.search(plain) and " auf " in plain:
            if not alarms:
                return none
            source, target = turn.text.rsplit(" auf ", 1)
            when = tp.parse_when(flat(f"auf {target}"), now)
            if when.hour is None:
                return None
            pick = Turn(source, turn.channel, turn.room)
            return await self._choose(pick, alarms, "Welchen", lambda hits: self._move(hits, when))
        if length and way:
            if not alarms:
                return none
            by = -length[0] if way["early"] else length[0]
            blind = Turn(tp.cut(turn.text, [length[1]]), turn.channel, turn.room)
            return await self._choose(blind, alarms, "Welchen", lambda hits: self._push(hits, by))
        if _CANCEL.search(plain) or re.search(r"\bnicht\b", plain):
            return await self._choose(turn, alarms, "Welchen", self._cancel) if alarms else none
        if _ALARM_SET.match(plain) and "alarm" not in plain:  # "Alarm" kann die Anlage meinen
            return await self._new_alarm(turn)
        return None

    async def _push(self, entries: list[Entry], seconds: float) -> Done:
        """ "Stell den Wecker eine halbe Stunde früher"."""
        entry = entries[0]
        due = self.clock.moment(entry).timestamp() + seconds
        if due <= time.time():
            return Done("Diese Zeit ist schon vorbei.", "alarm_move")
        await self.clock.move(entry, due)
        return Done(f"Okay, {self.clock.describe(entry)}.", "alarm_move")

    async def _move(self, entries: list[Entry], when: tp.When) -> Done:
        entry, now = entries[0], self.clock.now()
        if entry.repeat and not when.repeat:
            assert when.hour is not None
            moment: datetime | None = tp.next_repeat(entry.repeat, when.hour, when.minute, now)
        else:
            day = when.day or self.clock.moment(entry).date()
            moment = tp.resolve(replace(when, day=day), now)
        if moment is None:
            return Done("Diese Zeit ist schon vorbei.", "alarm_move")
        await self.clock.move(entry, moment.timestamp())
        return Done(f"Okay, {self.clock.describe(entry)}.", "alarm_move")

    async def _new_alarm(self, turn: Turn) -> Done:
        when = tp.parse_when(turn.plain, self.clock.now())
        if not when.repeat and when.day and re.search(r"\bam wochenende\b", turn.plain):
            when = replace(when, day=None, repeat=(5, 6))  # beide Tage, die Antwort nennt sie
        found = _NAME_AFTER[0].search(turn.plain)
        label = _upper(tidy(turn.text[found.start("n") : found.end("n")])) if found else ""
        return await self._set(turn, "alarm", label, when, "Um wie viel Uhr soll ich dich wecken?")

    # --- Erinnerungen ---

    async def _reminders(self, turn: Turn) -> Done | None:
        plain = turn.plain
        lead = _REMIND.match(plain) or _REMIND_NOUN.match(plain)
        if lead:
            rest = turn.text[lead.end() :]
            when = tp.parse_when(flat(rest), self.clock.now())
            label = reminder_text(tp.cut(rest, when.spans))
            if label:
                return await self._set(
                    turn, "reminder", label, when, "Wann soll ich dich erinnern?"
                )

            async def with_text(answer: Turn) -> Done | None:
                later = tp.parse_when(answer.plain, self.clock.now())
                text = reminder_text(tp.cut(answer.text, later.spans))
                merged = when if later.empty else later
                question = "Wann soll ich dich erinnern?"
                return await self._set(turn, "reminder", text, merged, question) if text else None

            return Done("Woran soll ich dich erinnern?", "ask", with_text)
        entries = self.clock.of("reminder")
        none = Done("Es gibt keine offenen Erinnerungen.", "reminder_query")
        if _REMINDERS_ASK.match(plain):
            if not entries:
                return none
            return Done(self._rows(entries), "reminder_query")
        if re.match(r"^(?:losche?|losch|entferne?|streiche?|storniere?|beende)\b", plain):
            return await self._choose(turn, entries, "Welche", self._cancel) if entries else none
        return None

    async def _set(self, turn: Turn, kind: Kind, label: str, when: tp.When, question: str) -> Done:
        now = self.clock.now()
        guess = kind == "reminder"
        # Ein Wecker "morgen" ohne Uhrzeit ist unklar, eine Erinnerung "am Freitag" nicht.
        open_time = when.hour is None and when.delta is None
        moment = None if open_time and kind == "alarm" else tp.resolve(when, now, guess)
        if moment is None and not open_time:
            return Done("Diese Zeit ist heute schon vorbei. Sag mir bitte auch den Tag.", "ask")
        if moment is None:

            async def with_time(answer: Turn) -> Done | None:
                text = f"um {answer.plain}" if _BARE.match(answer.plain) else answer.plain
                later = tp.parse_when(text, self.clock.now())
                if later.hour is None and later.delta is None and kind == "alarm" or later.empty:
                    return None
                merged = replace(
                    later,
                    day=later.day or when.day,
                    repeat=later.repeat or when.repeat,
                )
                if when.part and not later.exact and later.hour is not None:
                    merged.hour, merged.exact = tp.with_part(later.hour, when.part), True
                return await self._set(turn, kind, label, merged, question)

            return Done(question, "ask", with_time)
        entry = await self.clock.add(kind, label, turn.room, moment.timestamp(), when=when)
        if kind == "alarm":
            at = f"um {tp.say_time(moment)}" if when.delta is not None else self.clock.when(entry)
            note = (
                " Mit Musik wecken kann ich nicht, ich klingele."
                if _WITH_SOUND.search(turn.plain)
                else ""
            )
            return Done(f"Okay, ich wecke dich {at}.{note}", "alarm_set")
        return Done(f"Okay, ich erinnere dich {self.clock.when(entry)}: {label}.", "reminder_set")

    def today(self) -> list[str]:
        """Was heute noch klingelt oder erinnert (für den Tagesüberblick)."""
        now = self.clock.now()
        rows = [
            e
            for e in self.clock.of("alarm", "reminder")
            if self.clock.moment(e).date() == now.date()
        ]
        if not rows:
            return []
        return [self._rows(rows)]
