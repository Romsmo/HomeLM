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

# (Frage, Antwort, Wörter, von denen eines in der richtigen Antwort steckt)
QUIZ: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Wie heißt die Hauptstadt von Australien?", "Canberra", ("canberra",)),
    ("Welcher Planet ist der größte im Sonnensystem?", "Jupiter", ("jupiter",)),
    ("Wie viele Bundesländer hat Deutschland?", "16", ("16", "sechzehn")),
    ("Welches Tier ist das größte der Welt?", "Der Blauwal", ("blauwal", "wal")),
    ("Wer malte die Mona Lisa?", "Leonardo da Vinci", ("leonardo", "vinci")),
    ("Wie heißt der längste Fluss, der durch Deutschland fließt?", "Die Donau", ("donau",)),
    ("In welchem Jahr fiel die Berliner Mauer?", "1989", ("1989", "neunundachtzig")),
    ("Welches chemische Zeichen hat Gold?", "A U", ("au", "aurum")),
    ("Wie viele Beine hat eine Spinne?", "Acht", ("8", "acht")),
    ("Wie heißt der höchste Berg Deutschlands?", "Die Zugspitze", ("zugspitze",)),
    ("Wer schrieb den Faust?", "Johann Wolfgang von Goethe", ("goethe",)),
    ("Welches Land hat die Form eines Stiefels?", "Italien", ("italien",)),
    ("Wie viele Minuten hat ein ganzer Tag?", "1440", ("1440",)),
    ("Wie heißt der größte Ozean?", "Der Pazifik", ("pazifik", "pazifische", "pazifischer", "stille")),
    ("Welches Metall ist bei Zimmertemperatur flüssig?", "Quecksilber", ("quecksilber",)),
    ("Wie viele Zähne hat ein Erwachsener mit allen Weisheitszähnen?", "32", ("32", "zweiunddreissig")),
    ("Wer war der erste Mensch auf dem Mond?", "Neil Armstrong", ("armstrong",)),
    ("Welche Farbe entsteht aus Blau und Gelb?", "Grün", ("gruen",)),
    ("Wie heißt die Hauptstadt von Kanada?", "Ottawa", ("ottawa",)),
    ("Welches Organ pumpt das Blut durch den Körper?", "Das Herz", ("herz",)),
    ("Wie viele Spieler einer Fußballmannschaft stehen auf dem Platz?", "Elf", ("11", "elf")),
    ("Welcher Vogel legt die größten Eier?", "Der Strauß", ("strauss",)),
    ("Aus welchem Land kommt die Pizza?", "Italien", ("italien",)),
    ("Wie heißt der kleinste Staat der Welt?", "Vatikanstadt", ("vatikan", "vatikanstadt", "vatikanstaat")),
    ("Welcher Planet ist der Sonne am nächsten?", "Merkur", ("merkur",)),
    ("Wer komponierte die Zauberflöte?", "Wolfgang Amadeus Mozart", ("mozart",)),
    ("Wie viele Saiten hat eine normale Geige?", "Vier", ("4", "vier")),
    ("Welches Gas brauchen Pflanzen für die Photosynthese?", "Kohlendioxid", ("kohlendioxid", "co2", "kohlenstoffdioxid")),
    ("Wie heißt die Währung in Japan?", "Der Yen", ("yen",)),
    ("Welcher Kontinent ist der größte?", "Asien", ("asien",)),
)  # fmt: skip
ROUNDS = 5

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
    return any(p.match(plain) for p in (_RIDDLE, _GUESS, _SSP)) or plain == "quiz"


def letter() -> str:
    """Ein Buchstabe, mit dem es genug Städte und Flüsse gibt."""
    return _rng.choice("ABDEFGHIKLMNOPRSTUVWZ")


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
        if plain == "quiz":
            chosen = _rng.sample(range(len(QUIZ)), ROUNDS)
            return self._quiz(chosen, 0, f"Okay, {ROUNDS} Fragen. ")
        return None

    def _quiz(self, left: list[int], points: int, lead: str) -> Done:
        """Eine Frage nach der anderen, am Ende das Ergebnis."""
        if not left:
            return Done(f"{lead}Du hast {points} von {ROUNDS} richtig.", "game")
        question, solution, right = QUIZ[left[0]]

        async def answer(turn: Turn) -> Done | None:
            words = tokenize(turn.text)
            if any(w in right for w in words):
                return self._quiz(left[1:], points + 1, "Richtig! ")
            if _STOP.search(turn.plain):
                return Done(f"Okay, wir hören auf. Du hattest {points} richtig.", "game")
            if len(words) > 6 and not _GIVE_UP.search(turn.plain):
                return None
            return self._quiz(left[1:], points, f"Leider nein, es ist: {solution}. ")

        return Done(f"{lead}{question}", "game", answer)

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
