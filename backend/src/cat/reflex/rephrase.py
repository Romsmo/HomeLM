"""Schreibt Umgangssprache in den Satz um, den die festen Muster kennen (docs/reflex.md).

Alexa nennt das "query rewriting". Hier ist es eine kurze, geprüfte Liste: Umgeschrieben wird erst,
wenn der Satz im Original nirgends passt, und das Ergebnis muss die strengen Muster bestehen.
"""

import re

from cat.assistant.words import flat

_TIME = r"(?:um|in|morgen|heute|am|jeden|gegen|ubermorgen|nachste|nachsten)"

# (Muster auf dem geglätteten Satz, neuer Satz). \g<x> kommt aus dem Original.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(a), b)
    for a, b in (
        # "Sag mir, wie spät es ist": der Nebensatz wird zur Frage
        (r"^(?:sage?|verrate?|nenne?|weist du) ?(?:mir|uns)?,? (?P<w>wie (?:spat|viel uhr|warm|kalt|lange|hell|laut|weit)|wie|was|wann|wer|wo|welche[rs]? \w+) "
         r"(?P<x>.+?) (?P<v>ist|sind|wird|lauft|klingelt|steht|gibt)$", r"\g<w> \g<v> \g<x>"),
        (r"^(?:gib|gebe?|nenne?|sage?|verrate?|zeige?) (?:mir|uns) (?:bitte )?(?:die )?(?:aktuelle |genaue )?(?:uhrzeit|zeit)$|^wie viel uhr hat es$|^(?:die )?(?:aktuelle )?uhrzeit$",
         "Wie spät ist es"),
        (r"^(?:gib|gebe?|nenne?|sage?|verrate?|zeige?) (?:mir|uns) (?:bitte )?(?:das )?(?:aktuelle |heutige )?datum(?: von heute)?$|"
         r"^was fur (?:ein(?:en)? )?(?:tag|datum) (?:haben wir|ist)(?: heute)?$|^was haben wir (?:heute )?fur ein(?:en)? (?:tag|datum)$", "Welches Datum haben wir"),
        # Durchsagen
        (r"^(?:gib|gebe?|sage?) (?:(?:allen|uberall|im ganzen haus|in der ganzen wohnung|in allen raumen) )?(?:bescheid|bekannt)[,:]? ?(?:dass )?(?P<x>.{4,})$", r"Durchsage: \g<x>"),
        (r"^(?:lass|lasse) alle (?:wissen|horen)[,:]? ?(?:dass )?(?P<x>.{4,})$", r"Durchsage: \g<x>"),
        (r"^verkunde (?:(?:allen|uberall|im ganzen haus) )?[,:]? ?(?:dass )?(?P<x>.{4,})$", r"Durchsage: \g<x>"),
        (r"^(?:rufe?) alle zum essen$", "Durchsage: Das Essen ist fertig"),
        # Timer und Wecker
        (r"^(?:verringer\w*|reduzier\w*|kurz\w*) (?P<x>.*timer.*?) um (?P<n>.+)$", r"Verkürze \g<x> um \g<n>"),
        (r"^status (?P<x>.*timer\w*)$", "Wie lange läuft der Timer noch"),
        (r"^(?:(?:wie lange?|wie viel zeit) (?:ist |sind |habe ich |bleibt )?(?:es )?noch|restzeit|wie lange dauert es noch|"
         r"(?:zeig|sag) mir die restzeit)$", "Wie lange läuft der Timer noch"),
        (r"^wie viel zeit (?:ist|bleibt|habe ich)(?: noch)? (?:auf|bei|fur) (?P<x>.*timer)$", r"Wie lange läuft \g<x> noch"),
        (r"^(?P<x>.*timer) (?:restzeit|status)$", r"Wie lange läuft \g<x> noch"),
        (r"^auf (?:wie viel uhr|wann|welche uhrzeit) (?:steht|ist|geht) (?:mein|der) wecker(?: gestellt)?$", "Wann klingelt mein Wecker"),
        (r"^(?:ist|habe ich) (?:mein |ein |einen |der )?wecker (?:gestellt|an|gesetzt)$", "Wann klingelt mein Wecker"),
        (r"^(?:setze?|stelle?) (?:den |meinen )?(?P<x>.*timer) fort$", r"\g<x> weiter"),
        (r"^sag (?:mir |uns )?(?P<x>(?:in|nach) .+?) bescheid$", r"Stell einen Timer: \g<x>"),
        (r"^(?:denk|denke) (?:bitte )?dran,? (?:mich |uns )(?P<x>.+?) zu erinnern$", r"Erinnere mich \g<x>"),
        (rf"^(?:vergiss nicht|denk dran|denke dran|denk daran),? mich (?P<x>{_TIME}\b.+)$", r"Erinnere mich \g<x>"),
        (rf"^(?:ich (?:muss|soll|darf)) (?P<t>{_TIME} .+?) nicht vergessen,? (?P<x>.+)$", r"Erinnere mich \g<t> daran, \g<x>"),
        # Listen
        (r"^(?!was|wie|wer|wo|wann|warum|welche|ist|sind|steht|hast|habe|haben)(?:(?:setz\w*|schreib\w*|pack\w*|tu\w*|fug\w*|nimm|mach\w*) )?(?P<x>.+?) (?:(?:auf|zu|in) (?:(?:die|der|meine|meiner|unsere|unserer) )?|zur |zum |meine[mr] |unsere[mr] )"
         r"(?:einkaufs ?liste|liste|einkauf)(?: (?:hinzu|drauf|dazu|setzen|schreiben|hinzufugen|erganzen))?$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^(?!was|wie|wer|wo|wann|warum|welche|ist|sind|steht|hast|habe|haben)(?:(?:losch\w*|streich\w*|nehme?|nimm|entfern\w*) )?(?P<x>.+?) (?:von|vom|aus) (?:(?:der|dem|meine[mr]|unsere[mr]) )?(?:einkaufs ?liste|liste|einkauf)"
         r"(?: (?:raus|runter|weg|herunter|streichen|loschen|nehmen|entfernen|raus ?nehmen|runter ?nehmen))?$", r"Streich \g<x> von der Einkaufsliste"),
        (r"^(?:notier\w*|vermerk\w*) (?P<x>.+?) (?:zum einkaufen|fur den einkauf)$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^was (?:steht|ist) (?:auf (?:der|meiner|unserer) liste|noch einzukaufen)$", "Was steht auf der Einkaufsliste"),
        (r"^was (?:brauchen wir|muss ich kaufen|mussen wir kaufen|fehlt noch)(?: noch)?(?: vom einkaufen)?$", "Was steht auf der Einkaufsliste"),
        (r"^was (?:muss|soll) ich (?:heute )?(?:noch )?(?:erledigen|machen|tun)$", "Was steht auf der Aufgabenliste"),
        # Umständliche Wünsche und Kontrollfragen für Geräte
        (r"^es ware (?:super|schon|nett|toll|gut|klasse|prima),? wenn (?P<x>.+?) (?:ware|waren|ist|sind)$|"
         r"^ware (?:super|schon|nett|toll|gut|klasse|prima),? wenn (?P<y>.+?) (?:ware|waren|ist|sind)$", r"\g<x>\g<y>"),
        (r"^(?:ich|wir) (?:mochten?|wollen|will|hatten? gern\w*),? dass (?P<x>.+?) (?:geht|gehen|fahrt|fahren|ist|sind|wird)$", r"\g<x>"),
        (r"^(?P<x>.+?) (?:konnte|musste|sollte|kann|muss) (?:mal |bitte |hier )*(?:jemand|einer|wer) (?P<v>ausmachen|anmachen|ausschalten|einschalten|zumachen|aufmachen|runterlassen|hochfahren)$",
         r"\g<x> \g<v>"),
        (r"^(?:hab|habe|haben) (?:ich|wir) (?P<x>.*\b(?:licht|lampen?|leuchten?)\b.*?) (?:vergessen|brennen lassen)$", r"Ist \g<x> an"),
        (r"^(?:gucke?n?|schaue?n?|nachsehen|sieh|prufe?n?)(?: mal| bitte| nach)*,? ob (?P<x>.+?) (?P<v>ist|sind)$", r"\g<v> \g<x>"),
        (rf"^(?:mich|uns) (?:bitte |mal )?(?P<x>{_TIME} .+?) (?P<y>(?:an|daran) .+?) erinnern$", r"Erinnere mich \g<x> \g<y>"),
        (r"^(?:haben wir|ist|steht) (?:noch |schon )?(?P<x>[\w-]+) (?:noch |schon )?auf (?:der|meiner|unserer) (?:einkaufs ?)?liste$", r"Steht \g<x> auf der Einkaufsliste"),
        # Klang und Wiedergabe
        (r"^(?:man versteht|ich verstehe?|wir verstehen) dich (?:ja |hier |so )*(?:kaum|schlecht|nicht (?:gut|richtig))(?:,? (?:sprich|rede) .*deutlicher)?$", "Sprich deutlicher"),
        (r"^(?:klang|ton|equalizer) (?:zurucksetzen|normal|auf normal)$", "Bass normal"),
        (r"^(?:spul\w*|spring\w*) (?:vor|weiter)$|^(?:das )?nachste$|^uberspring\w*$", "Nächstes Lied"),
        (r"^(?:das )?(?:vorige|letzte|vorherige)$", "Voriges Lied"),
        (r"^was (?:lauft|spielt)(?: da| gerade| hier| jetzt)* fur (?:ein lied|musik|ein song)$", "Was läuft gerade"),
        (r"^(?:mach\w*|schalt\w*|stell\w*|stopp\w*) (?:die |das )?(?:musik |radio |wiedergabe )?(?P<x>in .+?) (?:(?:die |das )?(?:musik|radio|wiedergabe) )?(?:aus|ab)$",
         r"Sleeptimer \g<x>"),
        (r"^(?:schlage?|empfiehl|empfehle?) (?:mir |uns )?(?:mal )?(?:etwas |ein paar )?(?P<x>.*(?:musik|lieder|songs?|playlist).*?) vor(?:,? und spiele? (?:sie|es|das|die))?(?: ab)?$",
         r"Spiele \g<x>"),
        (r"^(?P<x>(?:(?!mach|schalt|stell|dreh|die\b)[\w-]+ )?[\w-]*(?:musik|lieder)) (?:anmachen|abspielen|spielen|starten|an)$", r"Spiele \g<x>"),
        (r"^(?:zahle?|liste?|lies|nenne?|zeige?) (?:(?:mir|uns|mal|alle) )*(?:meine |unsere )?(?:playlists?|wiedergabelisten?)(?: (?:auf|vor))?$", "Welche Playlists habe ich"),
        (r"^(?:mache?|schalte?) (?:die |das )?(?:musik|radio) wieder (?:an|ein)$", "Weiter"),
        (r"^mache? (?:mal )?(?P<x>(?:et)?was von .+|(?!die |das )[\w-]*(?:musik|lieder|songs)) (?:an|rein)$", r"Spiele \g<x>"),
        (r"^(?:ein |spiele? ein )?(?:anderes|neues) lied$|^(?:das|dieses) (?:lied|song) (?:gefallt mir nicht|mag ich nicht|ist (?:blod|doof|schlecht))$", "Nächstes Lied"),
        (r"^dreh (?:mal )?(?:richtig )?auf$", "Lauter"),
        # Noch mehr Umwege zum Licht und zur Markise
        (r"^(?P<x>.+?) (?:ist|sind) (?:immer )?noch an,? (?:mach|schalte?) (?:das|es|die|sie) (?:mal |bitte |doch )*aus$", r"Mach \g<x> aus"),
        (r"^hast du (?P<x>.*(?:licht|lampe|lichter|lampen)\b.*?) aus(?:gemacht|geschaltet)$", r"Ist \g<x> aus"),
        (r"^hast du (?P<x>.*(?:licht|lampe|lichter|lampen)\b.*?) (?:an|ein)(?:gemacht|geschaltet)$", r"Ist \g<x> an"),
        (r"^(?P<v>mache?|schalte?) (?:drausen|ausen) das licht (?P<x>an|aus|ein)$|^(?P<w>mache?|schalte?) das licht (?:drausen|ausen) (?P<y>an|aus|ein)$",
         r"\g<v>\g<w> das Licht auf der Terrasse \g<x>\g<y>"),
        (r"^(?:hole?|zieh) (?P<x>(?:die )?markisen?(?: [\w-]+)?) (?:rein|herein|ein|hoch|auf)$", r"Fahr \g<x> hoch"),
        # Einkauf und Erinnerungen
        (r"^(?P<x>[\w-]+) fehlt(?: noch| uns)?$|^(?:wir haben|es ist|ich habe) keine?n? (?P<y>[\w-]+) mehr(?: da)?$", r"Wir brauchen \g<x>\g<y>"),
        (r"^was fehlt (?:noch )?auf der (?:einkaufs ?)?liste$", "Was steht auf der Einkaufsliste"),
        (r"^(?:woran|an was) (?:sollst|willst|musst|wirst) du mich(?: noch)? erinnern$", "Welche Erinnerungen habe ich"),
        # Bescheid sagen, Heizung, was noch an ist
        (r"^sage? (?!mir|uns|bitte|mal)(?P<n>[\w-]+) bescheid,? (?:dass )?(?P<x>.{4,})$", r"Durchsage: \g<n>, \g<x>"),
        (r"^mache? es (?P<w>warmer|kalter|kuhler) (?P<x>(?:im|in der) [\w-]+)$", r"Mach die Heizung \g<x> \g<w>"),
        (r"^(?:ist|sind) (?:hier |irgendwo |uberall )?(?:noch )?(?:was|etwas|irgendwas|irgendwo was) an$", "Welche Lichter sind an"),
        (r"^rollo auf halb$", "Rollo halb zu"),
        (r"^wie spat (?:ist|es|wird) (?:das|er|sie|s)$", "Wie spät ist es"),
        (r"^ist es (?:heute |gerade |sehr )*(?:kalt|warm|heis|kuhl|schon) (?:drausen|ausen)(?: (?:heute|gerade))?$", "Wie ist das Wetter"),
        # Wetter
        (r"^(?:ist|wird) es (?P<x>heute |morgen |ubermorgen |am \w+ )?(?:schon|sonnig|nass|glatt|windig|sturmisch|nebelig|neblig)(?: (?:drausen|ausen))?$|"
         r"^scheint (?P<y>heute |morgen |ubermorgen |am \w+ )?die sonne$", r"Wie wird das Wetter \g<x>\g<y>"),
        (r"^wie viel grad (?:wird es|werden es|gibt es) (?P<x>heute|morgen|ubermorgen|am \w+)$", r"Wie warm wird es \g<x>"),
        (r"^was wird (?:das |es )?(?:denn )?(?P<x>heute |morgen |ubermorgen )?fur (?:ein )?wetter$", r"Wie wird das Wetter \g<x>"),
        (r"^(?:lohnt es sich|kann ich|konnen wir|kann man|soll ich)(?: denn)? (?P<x>heute|morgen|ubermorgen)?,? ?(?:die |unsere |meine )?wasche"
         r"(?: (?:drausen|raus|im garten|auf der terrasse))? ?(?:raus ?zu ?hangen|raus ?hangen|auf ?hangen|auf ?zu ?hangen|trocknen|zu trocknen)$",
         r"Wie wird das Wetter \g<x>"),
        (r"^wie (?P<w>warm|kalt) ist es(?: (?:drausen|ausen|gerade|heute|jetzt|im freien))*$", "Wie ist das Wetter"),
        (r"^(?:wie viel|wieviel) (?:grad|°) (?:hat es|sind es|haben wir|ist es)(?: (?:gerade|heute|jetzt|drausen|ausen))*$", "Wie ist das Wetter"),
        (r"^wie wird es (?P<x>heute|morgen|ubermorgen|am \w+)$", r"Wie wird das Wetter \g<x>"),
        (r"^(?:soll|muss) ich (?P<x>heute |morgen )?(?:einen |den )?(?:regen)?schirm (?:mitnehmen|einpacken|dabei haben)$",
         r"Brauche ich \g<x>einen Schirm"),
        (r"^wann wird es (?P<x>heute |morgen )?dunkel$", r"Wann geht \g<x>die Sonne unter"),
        (r"^wann wird es (?P<x>heute |morgen )?hell$", r"Wann geht \g<x>die Sonne auf"),
        (r"^(?:gibt|kommt) es (?P<x>heute |morgen )?(?:noch )?(?P<w>regen|schnee|ein gewitter)$", r"Regnet es \g<x>"),
        (r"^erzahle? (?:mir |uns )?(?:mal )?(?:et)?was$", "Erzähl mir einen Fakt"),
        # Nachrichten, Überblick, Wiederholen
        (r"^(?:was ist (?:in der welt|heute) (?:los|passiert)|was gibts neues|schlagzeilen|(?:die )?nachrichten"
         r"|gib mir die (?:nachrichten|schlagzeilen)|tagesschau)$", "Was gibt es Neues"),
        (r"^(?:noch ?mal|noch einmal)$|^(?:ich habe? dich )?(?:nicht verstanden|akustisch nicht verstanden)$|^(?:sag|sage) das (?:noch ?mal|noch einmal)$|^hah?$|^was$",
         "Wiederhole das"),
        (r"^wie (?:spat|viel uhr) (?:haben wir|ist) (?:es )?(?:denn |jetzt |gerade )*$", "Wie spät ist es"),
        (r"^(?:hast|weist) du (?:die )?uhrzeit$|^weist du wie spat es ist$|^sag (?:mir )?wie (?:spat|viel uhr) es ist$|^(?:sag )?(?:mir )?(?:wie spat es ist)$",
         "Wie spät ist es"),
    )
)  # fmt: skip


# "Mach das Licht an, man sieht ja nichts": Die Begründung ändert nichts am Befehl. Bleibt ein Wort
# übrig, das ihn einschränkt oder etwas Neues will, bleibt der Satz ganz.
_REASON = re.compile(
    r",\s*(?P<why>(?:man|wir|ich|mir|uns|sonst|weil|denn|(?:hier|da|es) (?:ist|sieht|wird|war)|"
    # nicht "Mach das Licht aus, das im Flur": Das sagt erst, welches gemeint ist
    r"(?:das|es) (?:blendet|nervt|stört|reicht|ist (?:so|zu|mir|viel))|die sonne)\b[^,]{0,60})$",
    re.IGNORECASE,
)
_LIMITS = re.compile(
    r"\b(?:nicht|nur|aber|auser|ausser|erst|wenn|falls|sobald|bis|um|uhr|minuten?|stunden?|spater|dann|"
    r"doch|lieber|stattdessen|auch|und|oder|will|mochte|brauche|soll)\b"
)


_URGE = re.compile(r"\b(?:doch )?endlich (?:mal )?", re.IGNORECASE)  # "Mach doch endlich mal ..."


def without_reason(text: str) -> str | None:
    found = _REASON.search(text)
    if found is None or _LIMITS.search(flat(found["why"])):
        return None
    return text[: found.start()].strip() or None


# "Ich meine, wie wird das Wetter morgen?", "Macht das Licht aus", "Fahren die Rollos runter"
_START = re.compile(
    r"^(?:(?:ich meine?|ich meinte?|horen? mal|hor mal|schau mal|guck mal|hey|sorry|nein|nee|ne|computer)\b[,.!]? )+(?=\w)"
)
_VERBS = {
    "macht": "mach", "schaltet": "schalte", "stellt": "stell", "fahrt": "fahr", "fahren": "fahr",
    "spielt": "spiel", "dreht": "dreh", "setzt": "setz", "offnet": "öffne", "schliest": "schließe",
    "dimmt": "dimm",
}  # fmt: skip
_PLURAL = re.compile(
    rf"^(?P<v>{'|'.join(_VERBS)}) (?=(?:das|die|den|dem|alle|beide|mir|uns|bitte)\b)"
)


_BECAUSE = re.compile(
    r"^(?:es|mir|uns|hier|da|die sonne|ich|wir) (?!mochte|will|hatte)[^,.]{3,40}[,.] "
    r"(?=(?:mach|fahr|schalt|stell|dreh|hol|dimm|schlies|offne|zieh)\w* )"
)


def _simpler(text: str) -> str:
    """Anfang, Verbform und Begründung so, wie die festen Muster sie erwarten."""
    if found := _START.match(flat(text)):
        text = text[found.end() :]
    if found := _PLURAL.match(flat(text)):
        text = _VERBS[found["v"]] + text[found.end("v") :]
    if found := _BECAUSE.match(flat(text)):  # "Es regnet, fahr die Markisen ein"
        text = text[found.end() :]
    text = re.sub(r"\bauf der (Nord|Ost|Süd|West)seite\b", r"\1", text, flags=re.IGNORECASE)
    text = _URGE.sub("", without_reason(text) or text)
    return text[:1].upper() + text[1:]


def rephrase(text: str) -> str | None:
    """Der umgeschriebene Satz, None wenn keine Regel passt. `text` ohne Anrede und Satzzeichen."""
    text = " ".join(text.split())
    if out := _by_rule(text):
        return out
    short = _simpler(text)
    if flat(short) == flat(text):
        return None
    return _by_rule(short) or short


def _by_rule(text: str) -> str | None:
    plain = flat(text)
    for pattern, new in _RULES:
        if found := pattern.match(plain):
            named = {
                k: text[found.start(k) : found.end(k)] if found[k] else ""
                for k in found.groupdict()
            }
            out = re.sub(r"\\g<(\w+)>", lambda m, values=named: values[m.group(1)], new)
            return " ".join(out.split())
    return None
