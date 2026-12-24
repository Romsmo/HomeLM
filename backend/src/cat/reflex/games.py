"""Kleine Spiele ohne Modell: Rätsel, Zahlenraten, Schere, Stein, Papier.

Ein Spiel ist eine Rückfrage (`Done.ask`): Der nächste Satz geht zuerst hierher. Passt er nicht
zum Spiel, endet es still, und der Satz läuft den normalen Weg.
"""

import random
import re

from cat.assistant.turn import Done, Turn
from cat.assistant.words import NUM, number
from cat.intents.text import tokenize

_rng = random.SystemRandom()

# (Rätsel, Lösung, Wörter, von denen eines in der richtigen Antwort steckt)
RIDDLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Was hat Zähne, kann aber nicht beißen?", "Der Kamm. Eine Säge gilt auch.", ("kamm", "saege", "zahnrad", "reissverschluss")),
    ("Was wird nasser, je mehr es trocknet?", "Das Handtuch.", ("handtuch", "tuch", "lappen")),
    ("Was hat einen Hals, aber keinen Kopf?", "Die Flasche.", ("flasche",)),
    ("Was geht durchs Fenster, ohne es kaputt zu machen?", "Das Licht.", ("licht", "sonne", "sonnenstrahl", "blick")),
    ("Was gehört dir, aber andere benutzen es öfter als du?", "Dein Name.", ("name",)),
    ("Welcher Hahn kräht nicht?", "Der Wasserhahn.", ("wasserhahn", "gashahn")),
    ("Je mehr man wegnimmt, desto größer wird es. Was ist das?", "Ein Loch.", ("loch", "grube")),
    ("Was hat vier Beine und kann nicht laufen?", "Der Tisch. Ein Stuhl gilt auch.", ("tisch", "stuhl", "bett", "hocker", "schrank")),
    ("Was kann man nicht mit Worten ausdrücken?", "Einen Schwamm.", ("schwamm", "zitrone")),
    ("Welcher Zug fährt ohne Schienen und Räder?", "Der Vogelzug. Ein Atemzug oder ein Luftzug gilt auch.", ("vogelzug", "atemzug", "luftzug", "umzug")),
    ("Ich spreche alle Sprachen der Welt und habe nie eine gelernt. Wer bin ich?", "Das Echo.", ("echo",)),
    ("Was hat Städte, aber keine Häuser, Flüsse, aber kein Wasser?", "Die Landkarte.", ("karte", "landkarte", "atlas", "globus")),
)  # fmt: skip

_RIDDLE = re.compile(
    r"^(?:(?:gib|stelle?|sage?|erzahle?|kennst du|hast du|nenne?) (?:mir |uns )?(?:noch )?)?"
    r"(?:ein |noch ein |das )?(?:anderes |neues |weiteres |schweres |leichtes )?ratsel(?: auf| fur mich)?$"
)
_GUESS = re.compile(
    r"^(?:(?:lass uns|wollen wir|ich mochte|ich will|spiele?n?(?: wir)?|starte)\s*)?"
    r"(?:zahlenraten|zahlen raten|eine zahl raten|zahlenratespiel)(?: spielen)?$"
)
_SSP = re.compile(
    r"^(?:(?:lass uns|wollen wir|ich mochte|ich will|spiele?n?(?: wir| mit mir)?|starte)\s*)?"
    r"(?:schere[ ,-]*stein[ ,-]*papier|schnick[ ,-]*schnack[ ,-]*schnuck|stein[ ,-]*schere[ ,-]*papier|"
    r"stein[ ,-]*papier[ ,-]*schere)(?: spielen)?$"
)
_GIVE_UP = re.compile(
    r"\b(?:keine ahnung|weis nicht|weis ich nicht|auflosung|losung|losen|auflosen|gib auf|gebe auf|aufgeben|"
    r"sag es|sags|verrat\w*|was ist es|was denn|kein plan)\b"
)
_STOP = re.compile(r"\b(?:stopp?|aufhoren|ende|beenden|keine lust|schluss|genug|nicht mehr)\b")
_BEATS = {"schere": "papier", "stein": "schere", "papier": "stein"}


def matches(plain: str) -> bool:
    return any(p.match(plain) for p in (_RIDDLE, _GUESS, _SSP))


class Games:
    def __init__(self) -> None:
        self._seen: list[int] = []

    def start(self, turn: Turn) -> Done | None:
        plain = " ".join(turn.plain.split())
        if _RIDDLE.match(plain):
            return self._riddle()
        if _GUESS.match(plain):
            return self._guess(_rng.randint(1, 100), 0)
        if _SSP.match(plain):
            return Done("Okay. Schere, Stein oder Papier? Was nimmst du?", "game", self._throw)
        return None

    def _riddle(self) -> Done:
        fresh = [i for i in range(len(RIDDLES)) if i not in self._seen]
        if not fresh:
            self._seen, fresh = [], list(range(len(RIDDLES)))
        index = _rng.choice(fresh)
        self._seen.append(index)
        text, solution, right = RIDDLES[index]

        def again(hint: bool) -> "Done":
            async def answer(turn: Turn) -> Done | None:
                words = tokenize(turn.text)
                if any(w.startswith(right) or w.endswith(right) for w in words):
                    return Done(f"Richtig! {solution}", "game")
                if _GIVE_UP.search(turn.plain):
                    return Done(f"{solution}", "game")
                if _STOP.search(turn.plain):
                    return Done("Okay, dann ein andermal.", "game")
                if len(words) > 5:
                    return None
                if hint:
                    return Done(f"Leider nein. Die Lösung ist: {solution}", "game")
                wrong = again(True)
                return Done("Nein, das ist es nicht. Rate noch einmal.", "game", wrong.ask)

            return Done(text, "game", answer)

        return again(False)

    def _guess(self, secret: int, tries: int, lead: str = "") -> Done:
        async def answer(turn: Turn) -> Done | None:
            if _STOP.search(turn.plain) or _GIVE_UP.search(turn.plain):
                return Done(f"Okay. Es war die {secret}.", "game")
            found = re.search(rf"\b{NUM}", turn.plain)
            if found is None or len(turn.plain.split()) > 5:
                return None
            said = number(found.group())
            if said == secret:
                count = "beim ersten Versuch" if tries == 0 else f"mit {tries + 1} Versuchen"
                return Done(f"Richtig, {secret}! Du hast es {count} geschafft.", "game")
            return self._guess(secret, tries + 1, "Größer." if said < secret else "Kleiner.")

        text = lead or "Okay, ich denke mir eine Zahl zwischen 1 und 100. Welche ist es?"
        return Done(text, "game", answer)

    async def _throw(self, turn: Turn) -> Done | None:
        said = next((w for w in tokenize(turn.text) if w in _BEATS), None)
        if said is None:
            return Done("Okay, dann ein andermal.", "game") if _STOP.search(turn.plain) else None
        mine = _rng.choice(tuple(_BEATS))
        lead = f"Ich habe {mine.capitalize()}."
        if mine == said:
            return Done(f"{lead} Unentschieden, nochmal!", "game", self._throw)
        return Done(f"{lead} {'Du gewinnst!' if _BEATS[said] == mine else 'Ich gewinne!'}", "game")
