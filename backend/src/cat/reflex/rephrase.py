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
        (r"^(?!was|wie|wer|wo|wann|warum|welche|ist|sind|steht|hast)(?:(?:setz\w*|schreib\w*|pack\w*|tu\w*|fug\w*|nimm|mach\w*) )?(?P<x>.+?) (?:(?:auf|zu|in) (?:(?:die|der|meine|meiner|unsere|unserer) )?|zur |zum |meine[mr] |unsere[mr] )"
         r"(?:einkaufs ?liste|liste|einkauf)(?: (?:hinzu|drauf|dazu|setzen|schreiben|hinzufugen|erganzen))?$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^(?!was|wie|wer|wo|wann|warum|welche|ist|sind|steht|hast)(?:(?:losch\w*|streich\w*|nehme?|nimm|entfern\w*) )?(?P<x>.+?) (?:von|vom|aus) (?:(?:der|dem|meine[mr]|unsere[mr]) )?(?:einkaufs ?liste|liste|einkauf)"
         r"(?: (?:raus|runter|weg|herunter|streichen|loschen|nehmen|entfernen|raus ?nehmen|runter ?nehmen))?$", r"Streich \g<x> von der Einkaufsliste"),
        (r"^(?:notier\w*|vermerk\w*) (?P<x>.+?) (?:zum einkaufen|fur den einkauf)$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^was (?:steht|ist) (?:auf (?:der|meiner|unserer) liste|noch einzukaufen)$", "Was steht auf der Einkaufsliste"),
        (r"^was (?:brauchen wir|muss ich kaufen|mussen wir kaufen|fehlt noch)(?: noch)?(?: vom einkaufen)?$", "Was steht auf der Einkaufsliste"),
        (r"^was (?:muss|soll) ich (?:heute )?(?:noch )?(?:erledigen|machen|tun)$", "Was steht auf der Aufgabenliste"),
        # Klang und Wiedergabe
        (r"^(?:klang|ton|equalizer) (?:zurucksetzen|normal|auf normal)$", "Bass normal"),
        (r"^(?:spul\w*|spring\w*) (?:vor|weiter)$|^(?:das )?nachste$|^uberspring\w*$", "Nächstes Lied"),
        (r"^(?:das )?(?:vorige|letzte|vorherige)$", "Voriges Lied"),
        (r"^was (?:lauft|spielt)(?: da| gerade| hier| jetzt)* fur (?:ein lied|musik|ein song)$", "Was läuft gerade"),
        (r"^(?:mach\w*|schalt\w*|stell\w*|stopp\w*) (?:die |das )?(?:musik |radio |wiedergabe )?(?P<x>in .+?) (?:(?:die |das )?(?:musik|radio|wiedergabe) )?(?:aus|ab)$",
         r"Sleeptimer \g<x>"),
        # Wetter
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


def rephrase(text: str) -> str | None:
    """Der umgeschriebene Satz, None wenn keine Regel passt. `text` ohne Anrede und Satzzeichen."""
    text = " ".join(text.split())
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
