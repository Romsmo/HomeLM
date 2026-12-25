"""Auskünfte aus dem Internet, bevor das Modell rät (docs/web.md). Ab Werk aus (`CAT_WEB`).

Reihenfolge: Ort und Entfernung, Pollen, Bundesliga, ausdrückliche oder tagesaktuelle Suche, dann
Zahlen aus Wikidata und Artikel aus Wikipedia. Findet keiner etwas, kommt None zurück.
"""

import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from cat.assistant import timeparse as tp
from cat.assistant.turn import Done, Turn
from cat.assistant.words import flat
from cat.people.parse import parse_yes_no
from cat.plugins.weather import WeatherPlugin, WeatherUnavailable
from cat.web import curious, football, knowledge, places, pollen, search
from cat.web.fetch import Braking, Fetcher, WebError
from cat.web.wish import wish

if TYPE_CHECKING:
    from cat.state import AppState

log = logging.getLogger("cat.web")

Progress = Callable[[str], Awaitable[None]]
MAX_CHARS = 200

_WHERE = re.compile(
    r"^wo (?:bin ich|sind wir|wohne ich|wohnen wir|steht (?:mein|unser|das) haus|leben wir)(?: (?:hier|gerade|jetzt|eigentlich))*$|"
    r"^(?:was ist|wie lautet|wie heist|kennst du|weist du) (?:mein(?:en)?|unser(?:en)?|der|den)? ?(?:aktuelle[rn]? )?(?:standort|wohnort|adresse|ort)$|"
    r"^wie (?:ist|lautet) (?:meine|unsere) (?:adresse|anschrift)$|^(?:mein )?standort$|"
    r"^in welche[rm] (?:stadt|ort|dorf) (?:bin ich|sind wir|wohne ich|wohnen wir|leben wir)$|"
    r"^weist du,? wo (?:ich (?:bin|wohne)|wir (?:sind|wohnen))$"
)
_I_LIVE = re.compile(
    r"^(?:ich wohne|wir wohnen|ich lebe|wir leben|(?:mein|unser) (?:standort|wohnort|zuhause) ist|"
    r"(?:setze?|stelle?|andere?) (?:meinen|unseren|den) (?:standort|wohnort) auf) (?:jetzt )?(?:in |im )?(?P<x>[a-z][\w -]{2,40})$"
)
_HOW_FAR = re.compile(
    r"^wie weit (?:ist es|ists|sind es|fahre ich|fahrt man)(?: (?:denn|noch|von hier|von zu hause|von uns))*"
    r"(?: von (?P<a>[\w -]{2,40}?))? (?:bis )?(?:nach|bis|zu) (?P<b>[\w -]{2,40})$|"
    r"^wie weit(?: weg)? ist (?P<b2>[\w -]{2,40}?)(?: (?:entfernt|weg|von hier(?: entfernt| weg)?|von (?P<a2>[\w -]{2,40}?)(?: entfernt| weg)?))?$|"
    r"^(?:wie (?:gros|weit) ist |was ist )?(?:die )?entfernung (?:(?:von (?P<a3>[\w -]{2,40}?) )?(?:nach|bis)|zu) (?P<b3>[\w -]{2,40})$|"
    r"^wie viele kilometer sind es (?:von (?P<a4>[\w -]{2,40}?) )?(?:bis )?nach (?P<b4>[\w -]{2,40})$"
)
_HOW_LONG = re.compile(
    r"^wie lange (?:brauche ich|brauchen wir|fahre ich|fahren wir|fahrt man|braucht man|dauert (?:es|die fahrt))"
    r"(?: (?:mit dem auto|von hier|ungefahr|etwa))* (?:bis )?nach (?P<b>[\w -]{2,40}?)(?: mit dem auto)?$"
)
_NO_PLACE = re.compile(
    r"^(?:der|die|das|den|dem|mein\w*|dein\w*|unser\w*|zum|zur|hause|oben|unten|hier|mond|sonne|mars|es|du|ich)\b"
)
_TOPIC = tuple(
    re.compile(p)
    for p in (
        r"^wer (?:ist|war|sind|waren) (?P<x>.+)$",
        r"^(?:was ist |wie lautet )?(?:die )?(?:definition|bedeutung) (?:von|des wortes) (?P<x>.+)$",
        r"^was (?:ist|sind|war|waren|bedeutet|heist)(?: (?:denn|eigentlich|genau))* (?P<x>.+)$",
        r"^was (?:weist|kannst) du (?:alles )?(?:uber|von) (?P<x>.+?)(?: (?:sagen|erzahlen))?$",
        r"^(?:erzahle?|sage?)(?: mir| uns)? (?:et)?was uber (?P<x>.+)$",
        r"^(?:erklare?|definiere?)(?: mir| uns)?(?: mal)? (?P<x>.+)$",
        r"^wo liegt (?P<x>(?!der |die |das |mein|dein)[\w -]+)$",
        r"^(?:wikipedia|lexikon|schlage?(?: mir)? nach)[ ,:]+(?P<x>.+)$",
    )
)
_ARTICLE = re.compile(r"^(?:(?:ein|eine|einen|der|die|das|den|dem|unter) )+")
# Das meint jemanden im Haus, das Gespräch oder eine Rechnung, keinen Artikel.
_NOT_A_TOPIC = re.compile(
    r"\b(?:ich|du|er|es|wir|ihr|mir|dir|uns|mich|dich|mein\w*|dein\w*|unser\w*|euer|eure\w*|hier|da|dort|los|heute|"
    r"morgen|gestern|gerade|jetzt|neu\w*|besser|schneller|schlimm|unterschied|beste[nrs]?|schonste[nrs]?|"
    r"mama|papa|oma|opa|passiert|kaputt|plus|minus|mal|geteilt|prozent|wurzel|wenn|dass|warum|wie|"
    r"auf|aus|spanisch|englisch|franzosisch|italienisch|turkisch|polnisch|russisch|latein|noch|der letzte|nachste\w*)\b"
)
_PLAIN_WORDS = frozenset(
    "das dies dieses jener alles nichts was wer schon wahr richtig falsch gut schlecht".split()
)
MAX_TOPIC_WORDS = 5

SAME_PLACE_KM = 20.0
BEFORE_S = 600.0


class WebService:
    def __init__(self, state: "AppState") -> None:
        self._state = state
        self.enabled = state.settings.web
        self.fetch = Fetcher(state.assistant.http)
        self.home = places.Home(state.settings)
        self.football = football.Football(self.fetch)
        self.facts = knowledge.Facts(self.fetch)
        self.search = search.WebSearch(state.audit, state.settings.claude_web_model)

    # --- Eingang ---

    async def answer(self, turn: Turn, progress: Progress | None = None) -> Done | None:
        """Kennt das Internet die Antwort? None, wenn das Modell dran ist."""
        plain = " ".join(turn.plain.split())
        text = " ".join(turn.text.split())
        if len(text) > MAX_CHARS or len(text) != len(plain):
            return None
        if _WHERE.match(plain):
            return self._where(turn)
        if not self.enabled:
            return None
        for part in (self._move, self._distance, self._pollen, self._football):
            try:
                if done := await part(turn, text, plain):
                    return done
            except WebError as exc:
                return Done(f"Das kann ich gerade nicht nachsehen, {exc}.", "web")
        if done := await self._search(turn, text, plain, progress):
            return done
        try:
            if done := await self._know(text, plain):
                return done
        except Braking:
            pass  # die Websuche geht trotzdem
        except WebError:
            return None  # kein Internet: Das lokale Modell weiß es vielleicht
        if curious.surely(plain) and self._public(text, plain):
            return await self._look_up(text, plain, False, progress)
        return None

    async def find(self, question: str) -> str | None:
        """Das Modell gibt die Frage auf. None, wenn sie nicht ins Internet gehört."""
        plain = " ".join(flat(question).split())
        if (
            not self.enabled
            or not curious.worth_a_search(plain)
            or not self._public(question, plain)
        ):
            return None
        done = await self._look_up(question, plain, False, None)
        return done.text if done else None

    def _public(self, text: str, plain: str) -> bool:
        """Kein Gerät und niemand aus dem Haus: Darüber steht nichts im Internet, und es soll das
        Haus nicht verlassen."""
        if self._state.devices.mentions_device(text):
            return False
        family = {w for p in self._state.people.store.all() for w in flat(p.name).split()}
        words = set(plain.split())
        return family.isdisjoint(words | {w.removesuffix("s") for w in words})  # "Lenas"

    # --- Ort ---

    def _where(self, turn: Turn) -> Done:
        name = self.home.name
        if not name:
            known = (
                "Ich kenne nur die Koordinaten vom Wetter"
                if self.home.spot
                else "Das weiß ich noch nicht"
            )
            hint = (
                "Sag zum Beispiel: Ich wohne in Köln."
                if self.enabled
                else "Eintragen geht mit CAT_WEATHER_NAME in der .env."
            )
            return Done(f"{known}. {hint}", "place")
        room = f", im Raum {turn.room}" if turn.room and "wohn" not in turn.plain else ""
        if re.search("adresse|anschrift", turn.plain):
            return Done(f"Ihr wohnt in {name}. Straße und Hausnummer kenne ich nicht.", "place")
        return Done(f"Ihr seid zu Hause in {name}{room}.", "place")

    async def _move(self, turn: Turn, text: str, plain: str) -> Done | None:
        found = _I_LIVE.match(plain)
        if found is None or _NO_PLACE.match(found["x"]):
            return None
        place = await places.find_place(self.fetch, text[found.start("x") : found.end("x")])
        if place is None:
            return None
        spot = self.home.spot
        # Gleicher Name genügt nicht: In der .env können Koordinaten eines anderen Orts stehen.
        near = spot and places.distance_km(spot, (place.lat, place.lon)) < SAME_PLACE_KM
        if place.name == self.home.name and near:
            return Done(f"Ja, {place.name} habe ich als euren Ort gespeichert.", "place")

        async def confirm(answer: Turn) -> Done | None:
            yes = parse_yes_no(answer.text)
            if yes is None:
                return None
            if not yes:
                return Done("Okay, der Ort bleibt, wie er war.", "place")
            self.home.save(place)
            await self._state.audit.record("web.home", {}, "Wohnort geändert", source="web")
            if refresh := self._state.widget_refresher:
                self._state.spawn(_quietly(refresh("weather")))
            return Done(f"Okay, ihr wohnt in {place.name}. Das gilt auch für das Wetter.", "place")

        return Done(f"Soll ich {place.full} als euren Ort speichern?", "ask", confirm)

    async def _distance(self, turn: Turn, text: str, plain: str) -> Done | None:
        found = _HOW_FAR.match(plain)
        by_car = False
        if found is None:
            found, by_car = _HOW_LONG.match(plain), True
        if found is None:
            return None
        parts = {
            k[0]: text[found.start(k) : found.end(k)] for k, v in found.groupdict().items() if v
        }
        goal, start = parts["b"], parts.get("a", "")
        if any(_NO_PLACE.match(p.lower()) for p in (goal, start) if p):
            return None
        to = await places.find_place(self.fetch, goal)
        if to is None:
            return None
        if start:
            origin = await places.find_place(self.fetch, start)
            if origin is None:
                return None
            spot, name = (origin.lat, origin.lon), origin.name
        elif self.home.spot:
            spot, name = self.home.spot, ""
        else:
            return self._where(turn)
        km = places.distance_km(spot, (to.lat, to.lon))
        return Done(places.say_distance(name, to.name, km, by_car), "distance")

    async def weather_at(self, name: str) -> dict[str, Any] | None:
        """Wetterdaten eines anderen Ortes, None wenn er nicht zu finden ist."""
        manager = self._state.plugins
        plugin = manager.running("weather") if manager else None
        if not self.enabled or not isinstance(plugin, WeatherPlugin):
            return None
        try:
            place = await places.find_place(self.fetch, name)
            return await plugin.at(place.lat, place.lon, place.name) if place else None
        except (WebError, WeatherUnavailable):
            return None

    async def _pollen(self, turn: Turn, text: str, plain: str) -> Done | None:
        if not pollen.asks_pollen(plain):
            return None
        if self.home.spot is None:
            return self._where(turn)
        now = self._state.assistant.clock.now()
        day = tp.parse_when(plain, now).day or now.date()
        return Done(await pollen.answer(self.fetch, self.home.spot, day, now.date()), "pollen")

    # --- Fußball ---

    async def _football(self, turn: Turn, text: str, plain: str) -> Done | None:
        asked = football.wants(plain)
        if asked is None:
            return None
        now = self._state.assistant.clock.now()
        reply = await self.football.answer(*asked, now)
        return Done(reply, "football") if reply else None

    # --- Suche ---

    async def _search(
        self, turn: Turn, text: str, plain: str, progress: Progress | None
    ) -> Done | None:
        if search.is_current(plain) or football.wants(plain):
            if self._state.devices.mentions_device(text):
                return None
            return await self._look_up(text, plain, False, progress)
        return None

    async def wished(self, turn: Turn, progress: Progress | None = None) -> Done | None:
        """Der Nutzer will ausdrücklich, dass Cat googelt. Das geht vor allem anderen."""
        query = wish(turn.text) if self.enabled else None
        if query is None:
            return None
        if query := query or self._asked_before(turn.text):
            return await self._look_up(query, flat(query), True, progress)

        async def more(answer: Turn) -> Done | None:
            return await self._look_up(answer.text, answer.plain, True, None)

        return Done("Ja. Wonach soll ich suchen?", "ask", more)

    def _asked_before(self, text: str) -> str:
        """ "Dann google das" meint die Frage davor, wenn sie noch nicht lange her ist."""
        for said in reversed(self._state.chat):
            if said.role != "user" or text.lower() in said.text.lower():
                continue
            if time.time() - said.ts > BEFORE_S or len(said.text) > MAX_CHARS:
                return ""
            return wish(said.text) or said.text
        return ""

    async def _look_up(
        self, query: str, plain: str, explicit: bool, progress: Progress | None
    ) -> Done | None:
        reason = self.search.unavailable()
        if reason:
            if explicit and (known := await self._article(query)):
                return known
            return Done(
                f"Dafür müsste ich im Internet suchen, das geht gerade nicht. {reason}", "web"
            )
        if progress:
            await progress("Moment, ich suche im Internet.")
        now = self._state.assistant.clock.now()
        when = f"{tp.DAY_NAMES[now.weekday()]}, {now:%d.%m.%Y, %H:%M} Uhr"
        place = self.home.name if search.is_local(plain) else ""
        await self._state._claude_working(True)
        try:
            found = await self.search.ask(query, when, place)
        finally:
            await self._state._claude_working(False)
        if not found.ok:
            if explicit and (known := await self._article(query)):
                return known
            return Done(f"Die Suche hat nicht geklappt. {found.text}".strip(), "web")
        source = f" Quelle: {found.source}." if found.source else ""
        return Done(f"{found.text}{source}", "web")

    # --- Wissen ---

    async def _article(self, term: str) -> Done | None:
        try:
            found = await knowledge.lookup(self.fetch, term)
        except WebError:
            return None
        return Done(found[1], "wiki") if found else None

    async def _know(self, text: str, plain: str) -> Done | None:
        if self._state.devices.mentions_device(text):
            return None
        if asked := knowledge.asks_fact(plain):
            kind, a, b = asked
            name = text[a:b]
            article = ""
            if cut := _ARTICLE.match(plain[a:b]):
                article, name = name[: cut.end()], name[cut.end() :]
            if not _NOT_A_TOPIC.search(plain[a:b]) and name:
                today = self._state.assistant.clock.now().date()
                reply = await self.facts.answer(kind, name, today)
                await self._note("wikidata", name, reply)
                if reply and plain[a:b].startswith(("der ", "die ", "das ")):
                    reply = f"{article[:1].upper()}{article[1:]}{reply}"  # "Der Eiffelturm ist ..."
                return Done(reply, "wikidata") if reply else None
            return None
        for index, pattern in enumerate(_TOPIC):
            found = pattern.match(plain)
            if found is None:
                continue
            raw = found["x"]
            cut = _ARTICLE.match(raw)
            start = found.start("x") + (cut.end() if cut else 0)
            topic, name = plain[start : found.end("x")], text[start : found.end("x")]
            words = topic.split()
            if not words or len(words) > MAX_TOPIC_WORDS or _NOT_A_TOPIC.search(topic):
                return None
            if topic in _PLAIN_WORDS or re.search(r"\d", topic):
                return None
            # "Wer ist der Chef": ein Amt, kein Name. "Wer ist Roman": vermutlich jemand im Haus.
            if index == 0 and (cut or self._is_person(words)):
                return None
            hit = await knowledge.lookup(self.fetch, name)
            await self._note("wikipedia", name, hit[0] if hit else None)
            return Done(hit[1], "wiki") if hit else None
        return None

    def _is_person(self, words: list[str]) -> bool:
        known = {w for p in self._state.people.store.all() for w in p.name.lower().split()}
        return len(words) == 1 and words[0] in known

    async def _note(self, tool: str, term: str, result: str | None) -> None:
        await self._state.audit.record(
            f"web.{tool}",
            {"term": term},
            result or "nichts gefunden",
            ok=bool(result),
            source="web",
        )


async def _quietly(work: Awaitable[bool]) -> None:
    await work
