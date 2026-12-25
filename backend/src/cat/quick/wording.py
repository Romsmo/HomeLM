"""Bringt gesprochene Umschreibungen in die knappe Form, die `HouseParser` liest (docs/reflex.md).

"Ich möchte, dass du das Licht im Flur ausmachst" heißt dasselbe wie "Licht im Flur ausmachen",
"Dreh die Heizung im Bad etwas runter" dasselbe wie "Heizung im Bad etwas kälter". Umgeschrieben
wird nur, was eindeutig dasselbe bedeutet. Der Leser danach prüft trotzdem jedes Wort.
"""

import re

from cat.intents.text import tokenize

_N = r"(?:\d+(?:[.,]\d+)?|[a-z]+)"
_LIGHT = r"(?:licht|lichter|lampe|lampen|beleuchtung)"
_HEAT = r"(?:temperatur|heizung|waerme|thermostat)"
_LITTLE = r"(?:etwas|bisschen|wenig|ein)"

# "dass du ... einschaltest" -> "... einschalten"
_WISH = re.compile(
    r"^(?:ich (?:moechte|will|haette gern|haette gerne|wuerde gern|wuerde gerne|wuensche mir)|"
    r"sorge? (?:bitte )?dafuer|es waere (?:schoen|nett|gut)) (?:dass|das|wenn) (?:du |wir )?"
    r"(?P<rest>.+?) (?P<verb>\w+?)(?P<end>st|t|est)$"
)
_WISH_STATE = re.compile(
    r"^(?:ich (?:moechte|will)|sorge? (?:bitte )?dafuer|es waere (?:schoen|nett|gut)) "
    r"(?:dass|das|wenn) (?P<rest>.+?) (?P<dir>an|aus|zu|offen|hoch|runter) "
    r"(?:ist|sind|geht|gehen|waere|faehrt|fahren)$"
)
_FINITE = {
    "einschalte": "einschalten", "ausschalte": "ausschalten", "anschalte": "anschalten",
    "abschalte": "abschalten", "anmach": "anmachen", "ausmach": "ausmachen",
    "aufmach": "aufmachen", "zumach": "zumachen", "oeffne": "oeffnen", "schliess": "schliessen",
    "schlies": "schliessen", "hochfaehr": "hochfahren", "runterfaehr": "runterfahren",
    "herunterfaehr": "herunterfahren",
}  # fmt: skip

_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(a), b)
    for a, b in (
        (r"^ich (?:moechte|will|wuerde gerne?|haette gerne?) (?=.*(?:en|an|aus|auf|zu)$)", ""),
        (r"\bknipse?\b", "mach"),
        (rf"^loesche? (?P<x>.*\b{_LIGHT}\b.*)$", r"mach \g<x> aus"),
        (r"^aktiviere? (.+)$", r"mach \1 an"),
        (r"^deaktiviere? (.+)$", r"mach \1 aus"),
        (r"^starte? (.+)$", r"mach \1 an"),
        (r"^halte? (.+) an$", r"stopp \1"),
        (r"\b(?P<x>\w*)(?:rullo|rolo|rollow|rohlo|rolloh)(?P<s>s?)\b", r"\g<x>rollo\g<s>"),  # verhört
        (r"^fahren (?=(?:das|die|den|alle)\b)", "fahr "),
        # "das Dachrollo bei Roman": Der Raum sagt schon, welches
        (r"\bdach(?=(?:rollo|rollos|rollladen) (?:bei|von|in|im) [a-z])", ""),
        (r"\bmacht\b", "mach"),  # die Spracherkennung hört oft "macht" und "schaltet"
        (r"\bschaltet\b", "schalt"),
        (r"^(?P<v>schalte?|drehe?|mache?) (?P<x>.+) ab$", r"\g<v> \g<x> aus"),
        (r"\b(?:abdrehen|abstellen)$", "ausschalten"),
        (r"^(?:ver)?aendere? (?P<x>.+ auf .+)$", r"stell \g<x>"),
        (r"\bgrad celsius\b", "grad"),
        (r"(?<=\d) (?P<u>prozent |grad )?(?:ein|einstellen|setzen|stellen)$", r" \g<u>"),
        (r"\b(?:die )?position (?:von |vom |der |des )?(?=[a-z])", ""),
        (r"\bhier in de[mr] ", "in dem "),
        (r"\b(?:hier )?(?:in|im) (?:diesem|dem) (?:raum|zimmer|bereich)\b|\bhier\b", ""),
        (r"\bim raum (?=[a-z])", "in "),
        (r"\bdreh (?P<x>.*\b(?:licht|lichter|lampe|lampen)\b.*) auf$", r"mach \g<x> an"),
        (r"\bnach oben\b", "hoch"),
        (r"\bnach unten\b", "runter"),
        (r"^(?P<x>.+) (?:aktivieren|einschalten)$", r"\g<x> an"),
        (r"^(?P<x>.+) deaktivieren$", r"\g<x> aus"),
        (r"\bauf (?:die )?(?:hoechste|groesste|maximale|hellste|volle) (?:stufe|position)\b", "auf 100 prozent"),
        (r"\bauf (?:die )?(?:niedrigste|geringste|kleinste|minimale|dunkelste) (?:stufe|helligkeit)\b", "auf 5 hell"),
        (r"\bauf (?:die )?(?:hoechste|groesste|hellste) helligkeit\b", "auf 100 hell"),
        (r"\bbis auf\b", "ausser"),
        (r"\bdas (?:grosse|normale|obere) licht\b", "das licht"),
        # "Alle Lichter aus außer dem Flurlicht": die Richtung ans Ende
        (r"^(?P<x>.+?) (?P<d>an|aus|zu|hoch|runter) (?:ausser|nur nicht) (?P<y>.+)$", r"\g<x> ausser \g<y> \g<d>"),
        (r"^oeffne (?P<x>.+?) (?:zur haelfte|halb)$", r"fahr \g<x> auf 50 prozent"),
        (r"\b(?:ein(?:en)? )?(?:klein(?:es|en)? )(?=(?:bisschen|wenig|tick)\b)", ""),
        (r"\beinen tick\b", "etwas"),
        # Überall
        (
            r"\b(?:ueberall|im ganzen haus|in der ganzen wohnung|im gesamten haus)\b(.*?)\b"
            r"(?:das |die |alle )*(licht|lichter|lampen)\b",
            r"\1 alle lichter",
        ),
        (
            r"\b(?:das |die |alle )*(licht|lichter|lampen)\b(.*?)\b(?:ueberall|im ganzen haus|"
            r"in der ganzen wohnung|im gesamten haus)\b",
            r"alle lichter \2",
        ),
        (r"^alles licht\b", "alle lichter"),
        # Helligkeit
        (
            r"^(?:erhoehe?|steigere?|verstaerke?) (?:die )?helligkeit (?:von |vom |der |des |im |in )?(.+)$",
            r"\1 heller",
        ),
        (
            r"^(?:senke?|verringere?|reduziere?|vermindere?) (?:die )?helligkeit "
            r"(?:von |vom |der |des |im |in )?(.+)$",
            r"\1 dunkler",
        ),
        (r"^(?P<v>\w+ )?(?:die )?helligkeit (?:von |vom |der |des )?(?P<x>.+)$", r"\g<v>\g<x>"),
        (r"\b(?:auf|zu) (?:die |halbe |halber )?(?:haelfte|helligkeit halb)\b", "auf 50 prozent"),
        (r"\bzur haelfte(?: (?:zu|runter|herunter|hoch|auf|offen))?\b", "auf 50 prozent"),
        (r"\bauf halbe(?:r)? (?:helligkeit|hoehe|kraft|staerke)\b", "auf 50 prozent"),
        (r"\bhalb (?:zu|auf|offen|runter|herunter|hoch|hell)\b", "auf 50 prozent"),
        (r"\bauf (?:ein )?drittel\b", "auf 33 prozent"),
        (r"\bauf (?:ein )?viertel\b", "auf 25 prozent"),
        (
            r"\b(?:auf (?:volle[rn]? (?:helligkeit|kraft|staerke)|maximum|maximal|max|voll|"
            r"maximale helligkeit)|(?:ganz|voll|maximal|richtig) hell)\b",
            "auf 100 hell",
        ),
        (
            r"\b(?:auf (?:minimum|minimal|min|minimale helligkeit)|(?:ganz|sehr) dunkel)\b",
            "auf 5 hell",
        ),
        (rf"^dimme? (.+?) um ({_N}) prozent(?: (?:runter|herunter|ab))?$", r"\1 um \2 prozent dunkler"),
        (rf"^dimme? (.+?) (?:um ({_N}) prozent )?(?:hoch|rauf|auf)$", r"\1 heller"),
        (r"^dimme? (.+?)(?: (?:runter|herunter|ab))?$(?<!prozent)(?<!\d)", r"\1 dunkler"),
        # Wärme
        (rf"^heize? (.+?) auf ({_N})(?: grad)?$", r"heizung \1 auf \2 grad"),
        (rf"^(?P<v>\w+ )?(?:die |das )?{_HEAT} (?P<x>.*?)auf (?P<n>{_N})(?: grad)?$",
         r"\g<v>heizung \g<x>auf \g<n> grad"),
        (rf"^(?:erhoehe?|steigere?) (?:die |das )?{_HEAT} (.*?)um ({_N}) grad$",
         r"heizung \1 \2 grad waermer"),
        (rf"^(?:senke?|verringere?|reduziere?) (?:die |das )?{_HEAT} (.*?)um ({_N}) grad$",
         r"heizung \1 \2 grad kaelter"),
        (rf"^(?:erhoehe?|steigere?) (?:die |das )?{_HEAT} ?(.*)$", r"heizung \1 waermer"),
        (rf"^(?:senke?|verringere?|reduziere?) (?:die |das )?{_HEAT} ?(.*)$", r"heizung \1 kaelter"),
        (rf"^(?P<v>\w+ )?(?P<x>.*\bheizung\b.*?)(?P<l>(?: {_LITTLE})*) (?:runter|herunter|niedriger)$",
         r"\g<v>\g<x>\g<l> kaelter"),
        (rf"^(?P<v>\w+ )?(?P<x>.*\bheizung\b.*?)(?P<l>(?: {_LITTLE})*) (?:hoch|hoeher|rauf)$",
         r"\g<v>\g<x>\g<l> waermer"),
        (r"^(?P<v>\w+ )?es (?P<x>(?:im|in|auf|am) .+?) (?P<w>(?:\w+ )*(?:waermer|kaelter|kuehler))$",
         r"\g<v>heizung \g<x> \g<w>"),
        (r"^(?P<v>\w+ )?es (?P<x>(?:im|in|auf|am) .+?) (?P<w>(?:\w+ )*(?:heller|dunkler))$",
         r"\g<v>licht \g<x> \g<w>"),
        # Rollläden ein Stück
        (r"\b(?:ein )?(?:stueckchen|stueck|bisschen|wenig|etwas|weiter) (?:hoch|rauf|auf|hinauf|herauf|hoeher)(?: machen| fahren)?$", "hoeher"),
        (r"\b(?:ein )?(?:stueckchen|stueck|bisschen|wenig|etwas|weiter) (?:runter|herunter|zu|tiefer)(?: machen| fahren)?$", "tiefer"),
        # "Licht an in der Küche", "Das Licht im Flur kann aus"
        (rf"^(?P<x>(?:\w+ ){{0,2}}(?:{_LIGHT}|rollos?|rollladen|rolllaeden|heizung)) (?P<d>an|aus|hoch|runter|zu|auf) (?P<r>(?:im|in|am) .+)$",
         r"\g<x> \g<r> \g<d>"),
        (r"^(?P<x>.+) (?:kann|koennen|soll|sollen|darf) (?:jetzt |wieder )*(?P<d>an|aus|hoch|runter|zu)(?: gehen)?$", r"mach \g<x> \g<d>"),
        # Farbe
        (r"^(?:aendere?|wechsle?|wechsele?|stelle?|setze?|mache?) (?:die )?farbe (?:von |vom |der |des )?(.+)$",
         r"stell \1"),
        (r"^faerbe? (.+)$", r"stell \1"),
        (r"\bin (?=(?:hell|dunkel|warm|kalt)?(?:rot|blau|gruen|gelb|orange|lila|violett|pink|rosa|tuerkis|weiss)$)",
         "auf "),
    )
)  # fmt: skip


def simplify(text: str) -> str:
    """Der Satz in Kleinbuchstaben ohne Umlaute, Umschreibungen ersetzt."""
    plain = " ".join("prozent" if t == "%" else t for t in tokenize(text))
    plain = re.sub(r"^(?:(?:bitte|mal|doch|cat|hey|ok|okay) )+", "", plain)
    plain = re.sub(r"\b(?:bitte|mal|doch|eben|vielleicht) ?", "", plain).strip()
    if found := _WISH.match(plain):
        for stem, verb in _FINITE.items():
            if found["verb"] in (stem, stem.rstrip("e")):
                plain = f"{found['rest']} {verb}"
                break
    elif found := _WISH_STATE.match(plain):
        way = {"offen": "auf"}.get(found["dir"], found["dir"])
        plain = f"mach {found['rest']} {way}"
    for pattern, new in _RULES:
        plain = " ".join(pattern.sub(new, plain).split())
    return plain
