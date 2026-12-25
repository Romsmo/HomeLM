"""Versteht Befehle an den Echo selbst: lauter, leiser, stopp, Pause, stumm, mehr Bass.

Nur Text zu Befehl, ohne Wirkung. Was hier nicht passt, bleibt None: Dann ist das Modell dran, und
das gibt einen dieser Befehle über das Werkzeug `echo` zurück.
"""

import re
from dataclasses import dataclass
from typing import Literal

from cat.assistant.words import NUM, number

Action = Literal[
    "step", "scale", "level", "ask", "mute", "unmute", "stop", "pause", "play",
    "next", "previous", "restart", "shuffle_on", "shuffle_off", "repeat_one", "repeat_off", "mic_off", "bass", "treble", "bass_step", "treble_step", "clearer",
]  # fmt: skip

# Kann nur der Musik-Player, der Echo selbst nicht
MUSIC_ONLY = frozenset(("restart", "shuffle_on", "shuffle_off", "repeat_one", "repeat_off"))
EVERYWHERE = "*"
STEP = 0.1  # "lauter" und "leiser", wie eine Stufe von 0 bis 10
BIG_STEP = 0.3
QUIET = 0.1
TONE_STEP = 2.0


@dataclass(frozen=True)
class EchoCommand:
    action: Action
    value: float = 0.0
    room: str | None = None  # genannter Raum, EVERYWHERE für alle, None: wo der Nutzer spricht
    # Kann auch etwas anderes meinen ("Stopp" den Rollladen, "weiter" das Gespräch)
    vague: bool = False


_ROOM = re.compile(
    r"\s*\b(?:(?P<all>uberall|in allen (?:raumen|zimmern)|im ganzen haus|auf allen (?:echos|geraten))|"
    r"(?P<here>hier(?: in diesem (?:raum|zimmer))?|in diesem (?:raum|zimmer))|"
    r"(?:in der|im)\s+(?!moment\b|hintergrund\b)(?P<room>[a-z][\w-]*))\b"
)
_SMALL_TALK = re.compile(r"\b(?:bitte|mal|doch|jetzt|sofort|gleich|cat)\b")

# Diese Wörter ändern nichts daran, was mit "lauter" oder "Lautstärke 5" gemeint ist. Jedes andere
# Wort ("Fernseher") heißt: Es geht nicht um den Echo.
_FILLER = frozenset(
    """mach mache macht machen stell stelle stellen dreh drehe drehen setz setze setzen schalte schalten
    regle regel andere es das dich die den der du ich ton musik radio lautsprecher echo wiedergabe
    stimme deine deinen dein sprich spreche rede noch wieder ein einen um auf stufe ist bist mir
    kannst der stufe andern verandern einstellen""".split()
)
_AMOUNT = {
    "bisschen": STEP, "wenig": STEP, "etwas": STEP, "tick": STEP, "stuck": STEP,
    "viel": BIG_STEP, "deutlich": BIG_STEP, "wesentlich": BIG_STEP, "sehr": BIG_STEP,
}  # fmt: skip

_STEP = re.compile(
    rf"^(?:(?P<amount>{'|'.join(_AMOUNT)}) |(?P<n>{NUM}) ?(?P<unit>prozent |% ?|stufen? )?)?"
    r"(?P<way>lauter|leiser)$"
)
_LEVEL = re.compile(rf"^lautstarke (?P<n>{NUM}) ?(?P<pct>prozent|%)?$")
_VOLUME_BY = re.compile(
    rf"^(?:(?P<verb>erhohe|erhoh|senke|senk|verringere|verringer|reduziere|reduzier) )?lautstarke "
    rf"(?P<n>{NUM}) ?(?P<pct>prozent|%)?(?: (?P<way>[a-z]+))?$"
)
_HIGHER = "hoher|hoch|rauf|erhohen|anheben|plus"
_LOWER = "niedriger|runter|herunter|senken|verringern|reduzieren|minus"
# Feste Wendungen nach dem Streichen der Füllwörter
_VOLUME: tuple[tuple[re.Pattern[str], Action, float], ...] = (
    (re.compile(rf"^(?:lautstarke (?:{_HIGHER})|erhohe lautstarke)$"), "step", STEP),
    (
        re.compile(rf"^(?:lautstarke (?:{_LOWER})|(?:senke|verringere|reduziere) lautstarke)$"),
        "step",
        -STEP,
    ),
    (re.compile(r"^(?:viel |etwas |bisschen )?zu laut$|^nicht so laut$"), "step", -STEP),
    (
        re.compile(
            r"^(?:viel |etwas |bisschen )?zu leise$|^nicht so leise$|"
            r"^(?:hore|hor) (?:nicht|nichts|kaum|schlecht)$|^(?:verstehe|versteh) (?:kaum|schlecht)$"
        ),
        "step",
        STEP,
    ),
    (
        re.compile(
            r"^(?:volle|maximale|hochste) (?:lautstarke|pulle)$|^(?:ganz|voll) laut$|"
            r"^so laut wie moglich$|^lautstarke (?:maximum|maximal|max|voll|volle|hochste|maximale)$"
        ),
        "level",
        1.0,
    ),
    (
        re.compile(
            r"^(?:minimale|niedrigste|leiseste) lautstarke$|^ganz leise$|^so leise wie moglich$|"
            r"^lautstarke (?:minimum|minimal|min|niedrigste|minimale)$"
        ),
        "level",
        QUIET,
    ),
    (re.compile(r"^halbe lautstarke$"), "level", 0.5),
    (re.compile(r"^halb so laut$"), "scale", 0.5),
    (re.compile(r"^doppelt so laut$"), "scale", 2.0),
)
_TONE = {"bass": "bass", "basse": "bass", "tiefen": "bass", "hohen": "treble"}
_TONE_LEVEL = re.compile(rf"^(?P<what>{'|'.join(_TONE)}) (?P<minus>minus |-)?(?P<n>{NUM})$")
_TONE_ZERO = re.compile(rf"^(?P<what>{'|'.join(_TONE)}) (?:normal|neutral|zurucksetzen|zuruck)$")
_TONE_UP = re.compile(
    rf"^(?:mehr|zu wenig) (?P<a>{'|'.join(_TONE)})$|"
    rf"^(?P<b>{'|'.join(_TONE)}) (?:mehr|lauter|starker|{_HIGHER})$"
)
_TONE_DOWN = re.compile(
    rf"^(?:weniger|zu viel|nicht so viel) (?P<a>{'|'.join(_TONE)})$|"
    rf"^(?P<b>{'|'.join(_TONE)}) (?:weniger|leiser|schwacher|{_LOWER})$"
)

# Vollständige Sätze: Hier zählt jedes Wort. "Mach das aus" ist nicht "Aus", es meint ein Gerät.
_SOUND = r"(?:(?:den |deinen )?ton |dich |die musik |das radio |den echo )"
_SHUFFLE = r"(?:die |den )?(?:zufallswiedergabe|zufallsmodus|shuffle|zufallige reihenfolge)"
_EXACT: tuple[tuple[re.Pattern[str], Action, float, bool], ...] = (
    (re.compile(r"^laut$|^(?:mach|sprich|rede) laut$"), "step", STEP, False),
    (re.compile(r"^leise$|^(?:mach|sprich|rede) leise$"), "step", -STEP, False),
    (
        re.compile(
            r"^wie laut bist du\b.*$|^wie (?:hoch )?ist (?:die |deine )?lautstarke\b.*$|"
            r"^(?:auf )?welche[r]? lautstarke\b.*$"
        ),
        "ask",
        0,
        False,
    ),
    (
        re.compile(
            rf"^(?:(?:schalte?|mache?|stelle?) {_SOUND}?)?(?:stumm|lautlos|stummschalten|stumm schalten)$|"
            r"^(?:(?:schalte?|mache?|stelle?) )?(?:den )?ton (?:aus|ab|ausschalten|ausmachen)$|^mute$"
        ),
        "mute",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:(?:schalte?|mache?|stelle?) )?(?:den )?ton (?:wieder )?(?:an|ein|anschalten|"
            r"einschalten|anmachen)$|^(?:schalte? |mache? )?(?:dich )?(?:stumm aus|stummschaltung "
            r"(?:aus|aufheben)|nicht mehr stumm|wieder laut)$|^unmute$"
        ),
        "unmute",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:stopp?|stop|halt|aus|ruhe|still|schluss|genug|aufhoren|hor auf|schweig|"
            r"halt (?:die klappe|den mund)|klappe|sei (?:still|ruhig|leise)|stoppen|ausmachen|"
            r"ausschalten|(?:schalte?|mache?) dich aus|geh aus|stopp? alles|alles stopp?|"
            r"stopp? (?:den |die )?wiedergabe|stopp? echo|echo stopp?|echo aus)$"
        ),
        "stop",
        0,
        True,
    ),
    (
        re.compile(r"^(?:mache? )?(?:eine )?(?:kurze )?pause$|^pausiere?n?$|^anhalten$"),
        "pause",
        0,
        True,
    ),
    (
        re.compile(r"^(?:mache? |spiele? )?weiter$|^weiterspielen$|^fortsetzen$|^play$"),
        "play",
        0,
        True,
    ),
    (
        re.compile(
            r"^(?:(?:spiele?|gehe?) )?(?:zum |das |den )?nachste[rnms]? (?:lied|song|titel|track|stuck)$|"
            r"^(?:(?:das |dieses )?(?:lied|song|titel) )?(?:uberspringen|skip)$|"
            r"^uberspringe? (?:das |dieses |den )?(?:lied|song|titel)$|^nachster$|^(?:ein )?lied weiter$"
        ),
        "next",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:(?:spiele?|gehe?) )?(?:zum |das |den )?(?:vorherige|vorige|letzte)[rnms]? "
            r"(?:lied|song|titel|track|stuck)$|^(?:ein )?lied zuruck$"
        ),
        "previous",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:spiele? |fang )?(?:das |dieses )?(?:lied |song |stuck )?(?:(?:noch(?: ?mal| einmal)?|wieder) )?von (?:vorne?|anfang(?: an)?)$|"
            r"^spiele? (?:das |dieses )(?:lied |song |stuck )?noch(?: ?mal| einmal)?$|"
            r"^(?:das |dieses )(?:lied |song )noch(?: ?mal| einmal)?$|"
            r"^wiederhole? (?:das |dieses |den )(?:lied|song|titel)$"
        ),
        "restart",
        0,
        False,
    ),
    (
        re.compile(
            rf"^(?:(?:schalte?|mache?|stelle?) )?{_SHUFFLE} (?:an|ein)$|^mische? (?:die )?(?:musik|lieder|playlist)$"
        ),
        "shuffle_on",
        0,
        False,
    ),
    (
        re.compile(rf"^(?:(?:schalte?|mache?|stelle?) )?{_SHUFFLE} (?:aus|ab)$"),
        "shuffle_off",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:(?:schalte?|mache?|stelle?) )?(?:die )?(?:wiederholung|dauerschleife) (?:an|ein)$|"
            r"^(?:spiele? )?(?:das |dieses )?(?:lied |song )?(?:in |auf )(?:dauerschleife|endlosschleife|schleife|wiederholung)$"
        ),
        "repeat_one",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:(?:schalte?|mache?|stelle?|beende) )?(?:die )?(?:wiederholung|dauerschleife)(?: (?:aus|ab))$"
        ),
        "repeat_off",
        0,
        False,
    ),
    (
        re.compile(
            r"^(?:(?:schalte?|mache?|stelle?) )?(?:das |dein |die |deine )?mikro(?:fon|phon)? "
            r"(?:aus|ab|stumm|ausschalten|ausmachen|stumm schalten)$|^hore? (?:mir )?nicht mehr zu$"
        ),
        "mic_off",
        0,
        False,
    ),
    (
        re.compile(r"^(?:sprich|rede) (?:etwas |bisschen )?(?:deutlicher|klarer|verstandlicher)$"),
        "clearer",
        0,
        False,
    ),
)


def about_music(plain: str, amps: list[str]) -> tuple[str, bool]:
    """ "Mach die Weihnachtsmusik auf der Yamaha lauter" meint die laufende Musik. `amps`: Namen der
    Anlagen, geglättet. Zurück kommt der Satz mit "musik" und ob eine Anlage genannt war."""
    out = re.sub(r"\b[a-z]+musik\b", "musik", plain)
    if not amps:
        return out, False
    names = "|".join(re.escape(a) for a in sorted(amps, key=len, reverse=True))
    out = re.sub(rf"\b(?:auf|an|von|bei) (?:der|dem|die|den) (?:{names})\b", "", out)
    out = re.sub(rf"\b(?:die|den|der|das) (?:{names})\b|\b(?:{names})\b", "musik", out)
    named = re.search(rf"\b(?:{names})\b", plain) is not None
    if named:  # "Stell die Yamaha auf 30 Prozent"
        out = re.sub(rf"\bmusik auf ({NUM}) ?(prozent|%)", r"lautstarke \1 \2", out)
    return " ".join(out.split()), named


def parse_echo(plain: str) -> EchoCommand | None:
    """Der Befehl in einem geglätteten Satz (`Turn.plain`), sonst None."""
    room: str | None = None
    if found := _ROOM.search(plain):
        room = EVERYWHERE if found["all"] else found["room"]
        plain = plain[: found.start()] + " " + plain[found.end() :]
    plain = " ".join(_SMALL_TALK.sub(" ", plain).replace(",", " ").split())
    if len(plain) > 60:
        return None
    for pattern, action, value, vague in _EXACT:
        if pattern.match(plain):
            return EchoCommand(action, value, room, vague)

    words = plain.split()
    core = " ".join(w for w in words if w not in _FILLER)
    if found := _STEP.match(core):
        step = _AMOUNT.get(found["amount"] or "", STEP)
        if found["n"]:
            step = number(found["n"]) / (100 if "p" in (found["unit"] or "") or "%" in core else 10)
        return EchoCommand("step", step if found["way"] == "lauter" else -step, room)
    if found := _LEVEL.match(core):
        value = number(found["n"])
        return EchoCommand("level", value / (100 if found["pct"] or value > 10 else 10), room)
    if found := _VOLUME_BY.match(core):  # "Erhöhe die Lautstärke um 20 Prozent"
        way = found["verb"] or found["way"] or ""
        up, down = way.startswith("erhoh") or way in _HIGHER.split("|"), way in _LOWER.split("|")
        down = down or way.startswith(("senk", "verringer", "reduzier"))
        if up != down:
            value = number(found["n"])
            step = value / (100 if found["pct"] or value > 10 else 10)
            return EchoCommand("step", step if up else -step, room)
    for pattern, action, value in _VOLUME:
        if pattern.match(core):
            return EchoCommand(action, value, room)
    if found := _TONE_LEVEL.match(core):
        value = number(found["n"]) * (-1 if found["minus"] else 1)
        return EchoCommand("bass" if _TONE[found["what"]] == "bass" else "treble", value, room)
    if found := _TONE_ZERO.match(core):
        return EchoCommand("bass" if _TONE[found["what"]] == "bass" else "treble", 0.0, room)
    for pattern, step in ((_TONE_UP, TONE_STEP), (_TONE_DOWN, -TONE_STEP)):
        if found := pattern.match(core):
            low = _TONE[found["a"] or found["b"]] == "bass"
            return EchoCommand("bass_step" if low else "treble_step", step, room)
    return None
