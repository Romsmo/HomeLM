"""Stufe 1: alles, was ohne Sprachmodell geht (docs/reflex.md).

Ein Satz läuft durch eine feste Reihe von Lesern. Der erste, der ihn versteht, antwortet. Versteht
ihn keiner, wird er einmal umgeschrieben (`rephrase.py`) und noch einmal versucht. Danach ist das
lokale Modell dran, dann Claude. `dialog.py` ruft hier nur `answer` auf.
"""

import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cat.agent.tools import ToolContext, ToolError
from cat.assistant.turn import Done, Turn
from cat.assistant.words import flat, strip_lead
from cat.claude.text import is_explicit_request
from cat.intents import smalltalk
from cat.intents.text import awning_terms, intent_kind, is_abort
from cat.people.parse import parse_yes_no
from cat.reflex import facts, games, help
from cat.reflex.chatter import Chatter
from cat.reflex.history import HistoryTalk
from cat.reflex.rephrase import before, rephrasings
from cat.reflex.split import split
from cat.skills.speech import match_start
from cat.stage.tools import show_markdown

if TYPE_CHECKING:
    from cat.state import AppState

log = logging.getLogger("cat.reflex")

ASK_TTL_S = 60.0
MAX_CHARS = 300
_THANKS = re.compile(
    r"[\s,.!]+(?:danke(?:sch(?:ö|oe)n| dir)?|vielen dank|bitte ?(?:sch(?:ö|oe)n)?|cat)[\s.!]*$",
    re.I,
)
_NEED = re.compile(
    r"^(?:wir|ich) (?:brauchen?|brauch|benotigen?)(?: (?:noch|auch|wieder|mehr|dringend|unbedingt))* "
    r"(?P<x>[\w-]+(?: (?:und )?[\w-]+){0,4})$|^(?:(?:das|die|der) )?(?P<y>[\w-]+) (?:ist|sind) (?:(?:fast|bald) )?(?:alle|leer|aus gegangen|ausgegangen)$"
)
# "Ich brauche Ruhe", "ich brauche einen Schirm": nichts zum Einkaufen
_NOT_GOODS = re.compile(
    r"\b(?:hilfe|ruhe|pause|zeit|licht|rat|dich|euch|urlaub|geld|schlaf|ideen?|jacke|schirm|regenschirm|timer|"
    r"wecker|termin|antwort|info\w*|musik|warme|liebe|dass|zu|nicht|keine?n?|akku|batterie|lichter|lampen|"
    r"rollos?|das|es|sie|er)\b"
)
_ALL_OFF = re.compile(
    r"^(?:(?:mache?|schalte?|stelle?) )?(?:bitte )?(?:alles|alle gerate) aus(?:schalten|machen)?$"
)
_BOUGHT = re.compile(
    r"^(?P<x>[\w-]+(?: [\w-]+)?) (?:habe ich|haben wir|ist) (?:schon )?(?:gekauft|besorgt|eingekauft|da)$|"
    r"^(?:streiche?|nimm) (?:(?:die|den|das) )?(?P<z>[\w-]+(?: [\w-]+)?)(?: wieder)?(?: (?:runter|raus|weg|herunter))?$|"
    r"^(?:ich habe|wir haben) (?P<y>[\w-]+(?: [\w-]+)?) (?:schon )?(?:gekauft|besorgt|eingekauft)$"
)
_FEELS = re.compile(
    r"^(?:(?:mir ist(?: es)?|uns ist(?: es)?|ich finde es|es ist|ist es)|(?:hier|da) ist es)(?: (?:hier|mir|so|zu|viel|ganz schon|echt|etwas))* "
    r"(?P<how>kalt|kuhl|dunkel|duster|warm|heis|hell)(?: (?:hier|(?:im|in der|in) (?P<room>.+)))*$|"
    r"^(?:hier |(?:im|in der) (?P<room2>[\w-]+) )ist es (?:mir |zu |viel |so |echt |etwas )*(?P<how3>kalt|kuhl|dunkel|duster|warm|heis|hell)$|"
    r"^(?:die|das|der) (?P<room3>[\w-]+) ist (?:mir )?zu (?P<how4>kalt|dunkel|duster|warm|heis|hell)$|"
    r"^(?:mir|uns) ist (?:es )?(?P<how2>kalt|warm|heis)$|^ich friere$"
)
_GET_UP = re.compile(
    r"^ich (?:muss|will|mochte) (?P<x>.*\d.*|.*\bum\b.+) (?:aufstehen|raus|wach sein)$"
)
_NEW_LIST = re.compile(
    r"^(?:erstelle?|mache?|lege?|starte?) (?:mir )?(?:eine )?(?:neue )?(?:liste (?:namens |mit dem namen |fur )?(?P<a>[\w-]+)|"
    r"(?P<b>[\w-]*liste))(?: an)?$"
)
_RESCAN = re.compile(
    r"^(?:suche?|finde?|entdecke?|scanne?)(?: nach)?(?: (?:meine|neue[nr]?|alle))* (?:smart ?home ?)?gerate[n]?$|"
    r"^(?:lies|lade) (?:die )?gerate(?:liste)? (?:neu|noch ?mal)(?: ein)?$"
)

# Danach kommt noch etwas ("Rollo auf ... fünfzig Prozent"). "an" und "zu" beenden den Befehl.
_GOES_ON = frozenset(
    "und oder aber mit ohne auf um in im am bei vom von fur ausser der die das den dem "
    "ein eine einen mein meine wenn dass bis".split()
)
_NODS = frozenset(("ja", "nein", "nee", "ne", "alles klar", "ok", "okay", "gut", "passt"))
_SHORT_ORDERS = frozenset(
    ("stopp", "stop", "leiser", "lauter", "pause", "weiter", "ruhe", "stumm", "danke")
    + ("wie spat ist es", "wie viel uhr ist es", "abbrechen")
)

Progress = Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class Answer:
    text: str
    reader: str  # wer geantwortet hat, für Log und Statistik


class Reflex:
    def __init__(self, state: "AppState") -> None:
        self._state = state
        self.chatter = Chatter(state.quick.on)
        self.games = games.Games()
        self.history = HistoryTalk(state)
        self._asked: dict[str, tuple[float, Callable[[Turn], Awaitable[Done | None]]]] = {}

    # --- Rückfragen -------------------------------------------------------------------------------

    def asking(self, channel: str) -> bool:
        asked = self._asked.get(channel)
        return asked is not None and asked[0] > time.monotonic()

    def _ask(self, channel: str, done: Done) -> str:
        if done.ask:
            self._asked[channel] = (time.monotonic() + ASK_TTL_S, done.ask)
        return done.text

    def _take(self, channel: str) -> Callable[[Turn], Awaitable[Done | None]] | None:
        """Die eben gestellte Rückfrage, damit eine weitere Antwort sie mitnehmen kann."""
        asked = self._asked.pop(channel, None)
        return asked[1] if asked else None

    async def _pending(self, turn: Turn) -> Answer | None:
        """Die Antwort auf eine eigene Rückfrage. Passt der Satz nicht dazu, ist sie vergessen."""
        asked = self._asked.pop(turn.channel, None)
        if asked is None or asked[0] <= time.monotonic():
            return None
        if is_abort(turn.text):
            return Answer("Okay, dann nicht.", "ask")
        done = await asked[1](turn)
        return Answer(self._ask(turn.channel, done), "ask") if done else None

    # --- Eingang ----------------------------------------------------------------------------------

    async def answer(
        self, text: str, channel: str, room: str | None, progress: Progress | None = None
    ) -> Answer | None:
        """Die fertige Antwort der ersten Stufe, None wenn das Modell gebraucht wird."""
        state = self._state
        skill = await state.skills.intercept(text, channel, room, progress)
        if skill is not None:  # Skill anlegen, starten oder verwalten (docs/skills.md)
            return Answer(skill, "skill")
        turn = Turn(strip_lead(text), channel, room)
        if state.quick.enabled:
            if found := await self._pending(Turn(text.strip(" .!?"), channel, room)):
                return found
            short = _THANKS.sub("", text).strip()
            if short and flat(short) not in ("ja", "nein", "ne", "nee", "wie"):
                text = short  # "Licht im Flur aus, danke"
                turn = Turn(strip_lead(text), channel, room)
        if (
            state.quick.enabled
            and len(text) <= MAX_CHARS
            and not state.assistant.asking(channel)
            and not is_explicit_request(text)
        ):
            parts = await split(
                text, lambda part: self._knows(part, room), lambda t: self._clear(t, room)
            )
            if parts:
                return await self._several(parts, channel, room)
        # "Google das", "Schau im Internet, wann ...": Das ist eindeutig und geht allem vor.
        if (
            state.quick.on("internet")
            and not state.assistant.asking(channel)
            and (told := await state.web.wished(turn, progress))
        ):
            return Answer(self._ask(channel, told), "web")
        if state.quick.enabled and (clear := before(turn.text)) != turn.text:
            log.info("Vorab umgeschrieben: %r -> %r", text, clear)
            text, turn = clear, Turn(clear, channel, room)
        if state.quick.enabled and (told := self.history.handle(turn)):
            return Answer(self._ask(channel, told), "history")
        if found := await self._one(text, channel, room):
            return found
        if not state.quick.enabled or len(text) > MAX_CHARS or is_explicit_request(text):
            return None
        for other in rephrasings(turn.text):
            log.info("Umgeschrieben: %r -> %r", text, other)
            if found := await self._one(other, channel, room):
                return Answer(found.text, f"{found.reader}+")
            if found := await self._offers(Turn(other, channel, room)):
                return found
        if found := await self._offers(turn):
            return found
        # Zuletzt das Internet: Alles im Haus geht vor (docs/web.md).
        if state.quick.on("internet") and (told := await state.web.answer(turn, progress)):
            return Answer(self._ask(channel, told), "web")
        return None

    async def _one(self, text: str, channel: str, room: str | None) -> Answer | None:
        """Ein einzelner Befehl, die Leser in fester Reihenfolge."""
        state = self._state
        # Eigene Quick-Responses gehen vor allem Eingebauten, außer Cat wartet auf eine Antwort.
        if not state.assistant.asking(channel):
            own = await state.quick.intercept(text, room)
            if own is not None:
                return Answer(own, "own")
        daily = await state.assistant.intercept(text, channel, room)
        if daily is not None:  # Timer, Listen, Durchsagen, Uhrzeit ...: nie an das Modell
            return Answer(daily, "assistant")
        taught = await state.teach.intercept(text)
        if taught is not None:  # Erklärung, Korrektur oder "merk dir": nie an das Modell
            return Answer(taught, "teach")
        scene = await state.scenes.intercept(text)
        if scene is not None:  # Szenario starten oder erklären: nie an das Modell
            return Answer(scene, "scene")
        learned = await self._learned(text, room)
        if learned is not None:
            return Answer(learned, "learned")
        house = await state.quick.house(text, room)
        if house is not None:
            return Answer(self._ask(channel, house), "house")
        return await self._small(text, channel, room)

    async def _learned(self, text: str, room: str | None) -> str | None:
        """Ein gelernter Kurzbefehl (docs/learning.md)."""
        state = self._state
        if not state.learner.enabled:
            return None
        try:
            result = await state.learner.handle(text, room)
        except Exception:
            log.exception("Gelernter Kurzbefehl fehlgeschlagen, der Agent übernimmt")
            return None
        if result is None:
            return None
        await state.audit.record(
            "learned_shortcut",
            {"text": text, "device": result.device_id, "command": result.command},
            result.text,
            source="learned",
        )
        return result.text

    async def _small(self, text: str, channel: str, room: str | None) -> Answer | None:
        """Höflichkeit, Auskünfte, Spiele, Hilfe und ehrliche Grenzen."""
        state = self._state
        who = state.current_speaker
        polite = smalltalk.answer(text, who.name if who else "")
        if polite is not None and state.quick.on("smalltalk"):
            return Answer(polite, "smalltalk")
        if not state.quick.enabled:
            return None
        turn = Turn(strip_lead(text), channel, room)
        plain = " ".join(turn.plain.split())
        if flat(text).strip(" .!?") in _NODS and not self._was_asked():
            return Answer("Okay.", "smalltalk")
        if state.quick.on("auskunft") and (
            told := facts.answer(turn.text, state.assistant.clock.now())
        ):
            return Answer(told, "facts")
        if state.quick.on("unterhaltung") and (game := self.games.start(turn)):
            return Answer(self._ask(channel, game), "game")
        if state.quick.on("hilfe") and (told := help.answer(plain, state.devices)):
            if channel == "chat" and help.about(plain) is None:
                await self._show_commands()
                told += " Alle Befehle stehen jetzt auf der großen Fläche."
            return Answer(told, "help")
        if told := self.chatter.answer(text, channel):
            return Answer(told, "chatter")
        return None

    def _was_asked(self) -> bool:
        """Endete die letzte Antwort mit einer Frage? Dann ist "Ja" eine Antwort darauf."""
        last = next((m for m in reversed(self._state.chat) if m.role == "assistant"), None)
        return last is not None and "?" in last.text[-120:]

    async def _show_commands(self) -> None:
        state = self._state
        ctx = ToolContext(emit=state.emit, stage=state.stage)
        try:
            await show_markdown(
                {"title": "Was Cat versteht", "text": help.as_markdown(state.devices)}, ctx
            )
        except ToolError as exc:
            log.warning("Befehlsliste nicht angezeigt: %s", exc)

    # --- Satzende ---------------------------------------------------------------------------------

    def complete(self, text: str, channel: str, room: str | None) -> bool:
        """Ist der Satz ein vollständiger Befehl, auf den nichts mehr folgen muss? Dann wartet Cat
        die Sprechpause nicht ab. Hat keine Wirkung. Im Zweifel False: Auf "Stell einen Timer"
        oder "Mach das Licht an" (wo?) folgt oft noch etwas."""
        state = self._state
        if not state.quick.enabled or len(text) > MAX_CHARS:
            return False
        text = awning_terms(smalltalk.self_repair(text))
        asking = self.asking(channel) or state.assistant.asking(channel)
        if asking and len(text.split()) <= 3 and (parse_yes_no(text) is not None or is_abort(text)):
            return True
        words = flat(strip_lead(text)).strip(" .!?").split()
        if not words or words[-1] in _GOES_ON:
            return False
        if " ".join(words) in _SHORT_ORDERS:
            return True
        return self._clear(text, room)

    async def understands(self, text: str, channel: str, room: str | None) -> bool:
        """Kann die erste Stufe mit diesem Text sicher etwas anfangen? Dann spart sich die
        Spracherkennung die Gegenprobe. Hat keine Wirkung."""
        if self.complete(text, channel, room):
            return True
        state = self._state
        if not state.quick.enabled or len(text) > MAX_CHARS:
            return False
        if self.asking(channel) or state.assistant.asking(channel):
            return False  # die Antwort auf eine Rückfrage kann alles sein
        if is_explicit_request(text):
            return False
        text = awning_terms(smalltalk.self_repair(text))
        if await self._knows(text, room):
            return True
        return bool(
            await split(text, lambda p: self._knows(p, room), lambda t: self._clear(t, room))
        )

    # --- Mehrere Befehle --------------------------------------------------------------------------

    async def _several(self, parts: list[str], channel: str, room: str | None) -> Answer | None:
        """Führt die Teile nacheinander aus. Versagt einer, sagt Cat das, statt ihn zu übergehen."""
        asking = [p for p in parts if self._state.quick.needs_choice(p, room)]
        if len(asking) > 1:
            return None
        parts = [p for p in parts if p not in asking] + asking  # die Rückfrage kommt zuletzt
        lines: list[str] = []
        here = room
        for part in parts:
            here = self._state.quick.room_in(part) or here
            wanted = room if self._clear(part, room) else here
            done = await self._one(part, channel, wanted)
            for other in rephrasings(strip_lead(part)) if done is None else ():
                if done := await self._one(other, channel, wanted):
                    break
            line = done.text if done else f"„{part}“ habe ich nicht verstanden."
            if lines:
                line = line.removeprefix("Okay, ")
                line = line[:1].upper() + line[1:]
            lines.append(line)
        log.info("Mehrere Befehle: %s", parts)
        return Answer(" ".join(lines), "several")

    def _clear(self, text: str, room: str | None) -> bool:
        return self._state.quick.preview_house(text, room) is not None

    async def _knows(self, part: str, room: str | None, again: bool = True) -> bool:
        """Versteht die erste Stufe diesen Teil sicher? Hat keine Wirkung."""
        state = self._state
        for other in rephrasings(strip_lead(part)) if again else ():
            if await self._knows(other, room, False):
                return True
        if state.quick.find(part) or self._clear(part, room):
            return True
        if state.quick.needs_choice(part, room):
            return True
        if match_start(part, [s for s in state.skills.store.all() if s.status == "active"]):
            return True
        if intent_kind(part) == "act" and len(state.devices.scenes.match(part)) == 1:
            return True
        if len(part.split()) >= 2 and await state.assistant.check(part) is None:
            return True
        plain = flat(strip_lead(part))
        return bool(
            facts.answer(strip_lead(part), state.assistant.clock.now())
            or ((topic := self.chatter.find(part)) and topic.area == "unterhaltung")
            or games.matches(plain)
            or (len(part.split()) <= 3 and smalltalk.answer(part))
        )

    async def preview(self, text: str) -> tuple[str, str] | None:
        """Für Verwaltung und Fehlerhilfe: was die übrigen Leser mit dem Satz täten, ohne es zu
        tun. (Wer, Einzelheiten)."""
        state = self._state
        if state.quick.on("smalltalk") and smalltalk.answer(text) is not None:
            return "Danke, Hallo und Ähnliches", ""
        if not state.quick.enabled or len(text) > MAX_CHARS or is_explicit_request(text):
            return None
        if state.quick.needs_choice(text, None):
            return "Geräte schalten", "Cat fragt zurück, welches gemeint ist."
        clean = strip_lead(text)
        plain = " ".join(flat(clean).split())
        if state.quick.on("auskunft") and facts.answer(clean, state.assistant.clock.now()):
            return "Datum, Zahlen und Zufall", ""
        if state.quick.on("unterhaltung") and games.matches(plain):
            return "Spiele und Rätsel", ""
        if state.quick.on("hilfe") and help.asks(plain):
            return "Hilfe", ""
        if topic := self.chatter.find(text):
            return "Feste Antwort", topic.id
        parts = await split(
            text, lambda part: self._knows(part, None), lambda t: self._clear(t, None)
        )
        if parts:
            return "Mehrere Befehle nacheinander", " / ".join(parts)
        for other in rephrasings(clean):
            if not await self._knows(other, None, False):
                continue
            return "Umgangssprache", f"verstanden als „{other}“"
        return None

    # --- Angebote ---------------------------------------------------------------------------------

    async def _offers(self, turn: Turn) -> Answer | None:
        """Sätze, bei denen nur noch ein Wort fehlt: "Wir brauchen Milch", "Erstelle eine Liste"."""
        plain = " ".join(turn.plain.split())
        if _ALL_OFF.match(plain):
            return self._offer(turn, "Soll ich alle Lichter ausschalten?", "Mach alle Lichter aus")
        if _RESCAN.match(plain):
            return Answer(await self._rescan(), "rescan")
        if found := _GET_UP.match(plain):
            when = turn.text[found.start("x") : found.end("x")]
            return self._offer(turn, f"Soll ich dich {when} wecken?", f"Weck mich {when}")
        if (feels := _FEELS.match(plain)) and (offer := self._comfort(feels, turn)):
            return offer
        if plain == "stadt land fluss":
            return self._letters(turn)
        lists = self._state.assistant.lists
        if found := _NEW_LIST.match(plain):
            group = "a" if found["a"] else "b"
            name = turn.text[found.start(group) : found.end(group)]
            if name and flat(name) != "liste":
                name = name[:1].upper() + name[1:]

                async def fill_list(answer: Turn) -> Done | None:
                    if len(answer.text.split()) > 12:
                        return None
                    told = await self._one(
                        f"Setz {answer.text} auf die Liste {name}", answer.channel, answer.room
                    )
                    return Done(told.text, "list") if told else None

                done = Done(f"Okay. Was soll auf die Liste {name}?", "ask", fill_list)
                return Answer(self._ask(turn.channel, done), "list")
        if bought := _BOUGHT.match(plain):
            group = next(g for g in "xyz" if bought[g])
            goods = turn.text[bought.start(group) : bought.end(group)]
            if flat(goods) in {flat(i) for i in lists.lists.get("Einkaufsliste", [])}:
                return await self._one(
                    f"Streich {goods} von der Einkaufsliste", turn.channel, turn.room
                )
        found = _NEED.match(plain)
        if found is None or _NOT_GOODS.search(found["x"] or found["y"]):
            return None
        group = "x" if found["x"] else "y"
        goods = turn.text[found.start(group) : found.end(group)]
        if self._state.devices.mentions_device(goods):
            return None

        known = {flat(i) for i in lists.lists.get("Einkaufsliste", [])}
        if flat(goods) in known:
            return Answer(f"{goods} steht schon auf der Einkaufsliste.", "list")
        shown = goods[:1].upper() + goods[1:]
        return self._offer(
            turn,
            f"Soll ich {shown} auf die Einkaufsliste setzen?",
            f"Setz {goods} auf die Einkaufsliste",
        )

    def _letters(self, turn: Turn) -> Answer:
        """Stadt, Land, Fluss: Cat zieht den Buchstaben und stoppt auf Wunsch die Zeit."""
        letter = games.letter()
        question = f"Euer Buchstabe ist {letter}. Soll ich eine Minute stoppen?"
        return self._offer(turn, question, "Stell einen Timer auf eine Minute")

    def _offer(self, turn: Turn, question: str, command: str) -> Answer:
        """Fragt nach und führt `command` nach einem Ja aus."""

        async def confirm(answer: Turn) -> Done | None:
            yes = parse_yes_no(answer.text)
            if yes is None:
                return None
            if not yes:
                return Done("Okay, dann nicht.", "ask")
            told = await self._one(command, answer.channel, answer.room)
            return Done(told.text, "offer") if told else None

        return Answer(self._ask(turn.channel, Done(question, "ask", confirm)), "offer")

    def _comfort(self, found: re.Match[str], turn: Turn) -> Answer | None:
        """ "Mir ist kalt", "Es ist zu dunkel": Cat bietet an, was in diesem Raum hilft."""
        quick = self._state.quick
        room = quick.room_in(turn.text) or turn.room
        if room is None:

            async def with_room(answer: Turn) -> Done | None:
                named = quick.room_in(answer.text)
                offer = (
                    self._comfort(found, Turn(turn.text, turn.channel, named)) if named else None
                )
                return Done(offer.text, "ask", self._take(turn.channel)) if offer else None

            return Answer(
                self._ask(turn.channel, Done("In welchem Raum?", "ask", with_room)), "offer"
            )
        how = found["how"] or found["how2"] or found["how3"] or found["how4"] or "kalt"
        if how in ("dunkel", "duster", "hell"):
            tries = ("Licht {} heller", "Licht {} an") if how != "hell" else ("Licht {} dunkler",)
        else:
            tries = (f"Heizung {{}} {'wärmer' if how in ('kalt', 'kuhl') else 'kälter'}",)
        for sentence in tries:
            command = sentence.format(f"im Raum {room}")
            if quick.preview_house(command, None):
                thing, _, way = sentence.partition(" {} ")
                verb = "anmachen" if way == "an" else f"{way} stellen"
                article = "die" if thing == "Heizung" else "das"
                question = f"Soll ich {article} {thing} im Raum {room} {verb}?"
                return self._offer(turn, question, command)
        return None

    async def _rescan(self) -> str:
        devices = self._state.devices
        before = {s.id for s in devices.listed_specs}
        if not await devices.refresh_catalog(0):
            return "Ich konnte die Geräteliste gerade nicht neu lesen."
        new = [s for s in devices.listed_specs if s.id not in before]
        if not new:
            return f"Ich habe nachgesehen: nichts Neues, ich kenne {len(before)} Geräte."
        names = ", ".join(s.name for s in new[:5])
        return f"Ich habe {'ein neues Gerät' if len(new) == 1 else f'{len(new)} neue Geräte'} gefunden: {names}."
