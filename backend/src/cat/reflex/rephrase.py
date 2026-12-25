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
        # "Kannst du mir die Uhrzeit sagen?" ohne "Kannst du mir"
        (r"^(?P<x>.{3,}) (?:sagen|nennen|verraten)$", r"Sag mir \g<x>"),
        (r"^(?P<x>.{3,}) vorlesen$", r"Lies \g<x> vor"),
        (r"^(?P<x>.{3,}) (?P<v>erzahlen)$", r"Erzähl \g<x>"),
        (r"^was kannst du (?:denn |so )*alles (?:machen|tun)$|^was kannst du (?:so |denn )*(?:machen|tun)$", "Was kannst du"),
        # Listen
        (r"^was (?:steht|ist) (?:denn |so |noch |alles )+auf (?:der|meiner|unserer) liste$", "Was steht auf der Einkaufsliste"),
        (r"^(?!was|wie|wer|wo|wann|warum|welche|ist|sind|steht|hast|habe|haben)(?:(?:setz\w*|schreib\w*|pack\w*|tu\w*|fug\w*|nimm|mach\w*) )?(?P<x>.+?) (?:(?:auf|zu|in) (?:(?:die|der|meine|meiner|unsere|unserer) )?|zur |zum |meine[mr] |unsere[mr] )"
         r"(?:einkaufs ?liste|liste|einkauf)(?: (?:hinzu|drauf|dazu|setzen|schreiben|hinzufugen|erganzen))?$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^(?!was|wie|wer|wo|wann|warum|welche|ist|sind|steht|hast|habe|haben)(?:(?:losch\w*|streich\w*|nehme?|nimm|entfern\w*) )?(?P<x>.+?) (?:von|vom|aus) (?:(?:der|dem|meine[mr]|unsere[mr]) )?(?:einkaufs ?liste|liste|einkauf)"
         r"(?: (?:raus|runter|weg|herunter|streichen|loschen|nehmen|entfernen|raus ?nehmen|runter ?nehmen))?$", r"Streich \g<x> von der Einkaufsliste"),
        (r"^(?:notier\w*|vermerk\w*) (?P<x>.+?) (?:zum einkaufen|fur den einkauf)$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^was (?:steht|ist) (?:auf (?:der|meiner|unserer) liste|noch einzukaufen)$", "Was steht auf der Einkaufsliste"),
        (r"^was (?:brauchen wir|muss ich kaufen|mussen wir kaufen|fehlt noch)(?: noch)?(?: vom einkaufen)?$", "Was steht auf der Einkaufsliste"),
        (r"^was (?:muss|soll) ich (?:(?:heute |noch )+(?:erledigen|machen|tun)|erledigen)$", "Was steht auf der Aufgabenliste"),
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
        (r"^(?:mach\w*|schalt\w*|stell\w*|stopp\w*) (?:die |das )?(?:musik |radio |wiedergabe )?(?P<x>in (?:\d|eine[rm]? |einund|zwei|drei|vier|funf|sech|sieb|acht|neun|zehn|elf|zwolf|andert).*?) (?:(?:die |das )?(?:musik|radio|wiedergabe) )?(?:aus|ab)$",
         r"Sleeptimer \g<x>"),
        (r"^(?:schlage?|empfiehl|empfehle?) (?:mir |uns )?(?:mal )?(?:etwas |ein paar )?(?P<x>.*(?:musik|lieder|songs?|playlist).*?) vor(?:,? und spiele? (?:sie|es|das|die))?(?: ab)?$",
         r"Spiele \g<x>"),
        (r"^(?P<x>(?:(?!mach|schalt|stell|dreh|die\b)[\w-]+ )?[\w-]*(?:musik|lieder)) (?:anmachen|abspielen|spielen|starten|an)$", r"Spiele \g<x>"),
        (r"^(?:zahle?|liste?|lies|nenne?|zeige?) (?:(?:mir|uns|mal|alle) )*(?:meine |unsere )?(?:playlists?|wiedergabelisten?)(?: (?:auf|vor))?$", "Welche Playlists habe ich"),
        (r"^(?:mache?|schalte?) (?:die |das )?(?:musik|radio) wieder (?:an|ein)$", "Weiter"),
        (r"^mache? (?:mal )?(?P<x>(?:et)?was von .+|(?!die |das )[\w-]*(?:musik|lieder|songs)) (?:an|rein)$", r"Spiele \g<x>"),
        (r"^(?:ein |spiele? ein )?(?:anderes|neues) lied$|^(?:das|dieses) (?:lied|song) (?:gefallt mir nicht|mag ich nicht|ist (?:blod|doof|schlecht))$", "Nächstes Lied"),
        (r"^dreh (?:mal )?(?:richtig )?auf$", "Lauter"),
        (r"^weiter (?:mit|zum) (?:dem )?nachsten (?:lied|song|titel)$", "Nächstes Lied"),
        (r"^(?:hore?) (?:bitte )?auf (?:musik )?(?:zu spielen|damit|mit der musik)$", "Musik stopp"),
        (r"^(?P<w>leiser|lauter|langsamer|schneller|deutlicher) (?:reden|sprechen)$", r"Sprich \g<w>"),
        (r"^(?!ich|wir|lass|was (?!von)|wie|wo|mit|ein spiel)(?P<x>.+) (?:spielen|abspielen)$", r"Spiele \g<x>"),
        (r"^(?:lege?|mache?) (?:mal |uns |mir |bitte )*(?:et)?was von (?P<x>.+) (?:auf|an|rein)$", r"Spiele was von \g<x>"),
        (r"^wie (?:war|meinst du) das(?: noch ?mal)?$", "Wiederhole das"),
        (r"^store? (?:mich|uns) nicht (?P<x>(?:bis|fur) .+)$", r"Nicht stören \g<x>"),
        (r"^(?:ich mochte|ich will|lass mich) (?P<x>.+ )?nicht gestort werden$|^(?:bitte )?nicht storen(?: bitte)?$", r"Nicht stören \g<x>"),
        (r"^mache? (?:mir |uns |mal |bitte )*musik$|^musik(?: bitte)?$", "Spiele Musik"),
        (r"^spiele? (?:meine|eine|die|unsere) playlist$", "Welche Playlists habe ich"),
        (r"^was (?:hore ich|horen wir|hore ich da|ist das fur (?:ein lied|musik))(?: (?:gerade|da|hier|jetzt))*$", "Was läuft gerade"),
        (r"^(?:mache?|stelle?|drehe?) die musik auf (?P<x>.+)$", r"Lautstärke auf \g<x>"),
        (r"^mache? (?:das |dieses )(?:lied|song|stuck) aus$", "Musik aus"),
        (r"^(?:spiele? )?(?:noch ?mal|noch einmal) das (?:letzte|vorige) lied$", "Voriges Lied"),
        (r"^wie laut (?:ist|lauft) (?:die |gerade die )?musik(?: gerade)?$", "Wie hoch ist die Lautstärke"),
        (r"^(?:welches|was fur ein) album ist das$", "Was läuft gerade"),
        (r"^sage? (?:mal |bitte )?durch[:,]? (?P<x>.{4,})$", r"Durchsage: \g<x>"),
        (r"^wer ist (?:der|die) (?:sanger(?:in)?|band|kunstler(?:in)?)$|^wer (?:singt|spielt)(?: (?:da|hier|gerade))*$", "Was läuft gerade"),
        (r"^(?P<x>(?:musik|(?:et)?was|lieder|songs?) von .+) (?:anmachen|auflegen|anstellen)$", r"Spiele \g<x>"),
        (r"^(?P<x>in (?:\d|ein|zwei|drei|vier|funf|sech|sieb|acht|neun|zehn|elf|zwolf|andert).*?) (?:die |das )?(?:musik|radio) (?:aus|ausmachen|stoppen)$", r"Sleeptimer \g<x>"),
        (r"^nein,? das (?:meinte|wollte) ich nicht$|^das (?:meinte|wollte) ich nicht$|^nicht das$", "Das war falsch"),
        # Termine, Notizen, Erinnerungen
        (r"^wie lange (?:muss|braucht|brauchen|mussen) (?:der|die|das) (?P<x>[\w-]+) noch$", r"Wie lange läuft der \g<x>-Timer noch"),
        (r"^(?:mir |uns )?(?P<x>(?:in|nach) .+?) bescheid (?:geben|sagen)$", r"Stell einen Timer: \g<x>"),
        (r"^(?:hast du|habe ich|gibt es) (?:schon |noch )?(?:einen|den) wecker(?: (?:fur )?(?:morgen|heute))?(?: (?:gestellt|fruh))?$", "Wann klingelt mein Wecker"),
        (rf"^(?P<x>{_TIME} .+) eintragen$", r"Trag \g<x> in den Kalender ein"),
        (r"^was habe ich (?P<t>heute|morgen|ubermorgen|am \w+) (?:alles |so )?(?:vor|zu tun|geplant)$", r"Welche Termine habe ich \g<t>"),
        (r"^(?P<x>[\w-]+(?:,? (?:und )?[\w-]+){0,4}) (?:aufschreiben|notieren)$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^(?:wir haben|es ist|ich habe) (?:fast |bald )(?:keine?n? )(?P<x>[\w-]+) mehr$|^(?:wir haben|es ist|ich habe) (?:nur noch wenig|kaum noch|wenig) (?P<y>[\w-]+)$", r"Wir brauchen \g<x>\g<y>"),
        (r"^(?:wie (?:steht|weit ist|lauft)|was macht) (?P<x>(?:der|mein) [\w-]*timer)$", r"Wie lange läuft \g<x> noch"),
        (r"^(?:klingelt|lautet) (?:morgen |heute |noch )*(?:ein|mein|der) wecker(?: (?:morgen|heute))?$|^(?:fur|auf) wann (?:ist|steht) (?:der|mein) wecker(?: gestellt)?$", "Wann klingelt mein Wecker"),
        (rf"^vergiss nicht,? mich (?P<x>an .+?) (?P<t>{_TIME} .+?) zu erinnern$", r"Erinnere mich \g<t> \g<x>"),
        (r"^(?:steht|liegt) (?P<t>heute|morgen|ubermorgen|am \w+) (?:noch )?(?:et)?was an$", r"Welche Termine habe ich \g<t>"),
        (r"^neue aufgabe[:,]? (?P<x>.+)$", r"Setz \g<x> auf die Aufgabenliste"),
        (r"^welche aufgaben (?:habe ich|gibt es|stehen|sind)(?: (?:noch|heute|an|offen))*$|^was (?:muss|soll) ich noch alles (?:machen|erledigen)$", "Was steht auf der Aufgabenliste"),
        (r"^(?P<a>teile?|dividiere?) (?P<x>[\w,.]+) durch (?P<y>[\w,.]+)$", r"\g<x> durch \g<y>"),
        (r"^multipliziere? (?P<x>[\w,.]+) mit (?P<y>[\w,.]+)$", r"\g<x> mal \g<y>"),
        (r"^(?:in|nach) (?P<x>.+) (?:klingeln|bimmeln)$|^(?:klingle|klingel|bimmel) (?:in|nach) (?P<y>.+)$", r"Stell einen Timer auf \g<x>\g<y>"),
        (rf"^ich (?:brauche?|will|mochte|hatte gerne?) (?:einen wecker )?(?P<x>{_TIME} .+?)(?: (?:geweckt werden|einen wecker))$|"
         rf"^ich (?:brauche?|will|mochte|hatte gerne?) (?:einen wecker (?:fur )?)(?P<y>{_TIME} .+)$|"
         rf"^ich (?:brauche?|will|mochte|hatte gerne?) (?P<d>heute |morgen |ubermorgen )einen wecker (?P<z>{_TIME} .+)$",
         r"Weck mich \g<x>\g<y>\g<d>\g<z>"),
        (rf"^sage? (?:mir|uns) (?P<t>{_TIME} .+?),? dass (?P<x>.+)$", r"Erinnere mich \g<t> daran, dass \g<x>"),
        (rf"^ich (?:darf|will|sollte) (?P<t>{_TIME}(?: (?:fruh|vormittag|mittag|nachmittag|abend|nacht))?) (?P<x>.+) (?:nicht|bloss nicht|auf keinen fall) vergessen$",
         r"Erinnere mich \g<t> an \g<x>"),
        (r"^(?:merke? dir,? dass )?(?:ich|wir) (?:muss |mussen )?(?:noch |auch |unbedingt )*(?P<x>[\w-]+(?: (?:und )?[\w-]+){0,3}?) kaufen(?: (?:muss|mussen))?$",
         r"Wir brauchen \g<x>"),
        (r"^(?:habe? ich|haben wir) (?P<t>heute|morgen|ubermorgen|am \w+) (?:et)?was (?:vor|geplant)$|^(?:habe? ich|haben wir) (?P<u>heute|morgen|ubermorgen|am \w+) (?:einen )?termine?$",
         r"Welche Termine habe ich \g<t>\g<u>"),
        (r"^kaufe? (?:bitte |noch |mal )*(?!dir|mir|euch|doch|das |es )(?P<x>.+?)(?: ein)?$", r"Setz \g<x> auf die Einkaufsliste"),
        (r"^was (?:fehlt|brauchen wir)(?: noch)? (?:zum|vom|fur den) einkauf(?:en)?$", "Was steht auf der Einkaufsliste"),
        (r"^wann (?:muss|soll) ich (?:morgen |heute )?(?:aufstehen|raus)$", "Wann klingelt mein Wecker"),
        (rf"^(?:ich habe|wir haben) (?P<t>{_TIME} .+?) (?:einen |ein )?termin(?: (?:beim|bei|mit|zum|fur|in|im))?(?: (?:der|dem|den|die))? (?P<x>(?!und\b)[^,]+)$",
         r"Trag \g<t> \g<x> in den Kalender ein"),
        (rf"^trage? (?:mir |uns |bitte |mal )*(?P<x>(?:.* )?{_TIME} .+) ein$", r"Trag \g<x> in den Kalender ein"),
        (r"^(?:denke?|vergiss nicht) ?(?:bitte )?(?:dran|daran)?,? dass (?P<x>.+)$", r"Erinnere mich daran, dass \g<x>"),
        (r"^(?:schreibe?|notiere?) (?:mir |mal |bitte |noch )*(?!das |es |alles |was |dass |einen |die )(?P<x>[\w-]+(?:,? (?:und )?[\w-]+){0,4}) auf$",
         r"Setz \g<x> auf die Einkaufsliste"),
        # Wetter und Temperatur
        (r"^muss ich (?P<x>heute |morgen )?(?:eine |die )?jacke (?:anziehen|mitnehmen)$", r"Brauche ich \g<x>eine Jacke"),
        (r"^(?:wie (?:ist|hoch ist)|was ist) die (?:ausen ?)?temperatur (?:drausen|ausen)$|^(?:ausen ?temperatur|temperatur (?:drausen|ausen))$|^wie (?:ist|hoch ist) die ausen ?temperatur$",
         "Wie ist das Wetter"),
        (r"^wie viel fahrenheit sind (?P<n>[\w,]+) grad(?: celsius)?$", r"\g<n> Grad Celsius in Fahrenheit"),
        (r"^ist es (?:drausen|ausen) (?:gerade |heute |sehr )*(?:kalt|warm|heis|kuhl|schon|nass|glatt)$", "Wie ist das Wetter"),
        (r"^(?:kann ich|konnen wir|kann man|lohnt es sich) (?P<x>heute |morgen |am \w+ )?(?:abend )?(?:zu )?(?:grillen|raus ?gehen|spazieren gehen|baden|baden gehen|im garten sitzen|drausen sitzen)$",
         r"Wie wird das Wetter \g<x>"),
        (r"^(?:haben wir|ist es) (?:schon|noch nicht|erst) \w+(?: uhr(?: \w+)?)?$", "Wie spät ist es"),
        (r"^was fur (?:einen|ein) (?:wochentag|tag) (?:haben wir|ist)(?: heute)?$", "Welches Datum haben wir"),
        (r"^welche[sn]? datum (?:ist|haben wir|war) (?:am )?(?P<x>(?:nachste[nr]? )?(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag))$", r"Welches Datum ist \g<x>"),
        # Licht ohne Verb oder als Wunsch
        (r"^(?:mache? |bitte )?(?:mal )?licht(?: machen| bitte)?$", "Mach das Licht an"),
        (r"^ich (?:hatte gerne?|brauche?|will|mochte) (?:mehr )?licht (?P<x>.+)$", r"Mach das Licht \g<x> an"),
        (r"^(?:mache?|schalte?) (?P<x>(?:im|in der|auf der) [\w-]+(?: [\w-]+)?) alles aus$|^(?:mache?|schalte?) alles (?P<y>(?:im|in der|auf der) [\w-]+(?: [\w-]+)?) aus$",
         r"Mach alle Lichter \g<x>\g<y> aus"),
        (r"^(?:ist|wird) (?P<x>heute |morgen |ubermorgen |am \w+ )?(?:schones|gutes|schlechtes) wetter$", r"Wie wird das Wetter \g<x>"),
        (r"^scheint (?P<x>heute |morgen )?(?:noch )?(?:mal )?die sonne(?: (?:noch|heute|morgen))?$", r"Wie wird das Wetter \g<x>"),
        (r"^regnet s(?: (?P<x>heute|morgen|gerade|noch))?$|^regnet['’]s(?: (?P<y>heute|morgen|gerade|noch))?$", r"Regnet es \g<x>\g<y>"),
        (r"^muss ich (?P<x>heute |morgen )?(?:fruh )?(?:eis )?kratzen$", r"Gibt es \g<x>Frost"),
        (r"^mache? (?P<x>die kuche|das [\w-]+|den [\w-]+) hell$", r"Licht \g<x> an"),
        (r"^ist es (?:warm genug|zu warm|zu kalt|warm|kalt) (?P<x>(?:im|in der) [\w-]+)$", r"Wie warm ist es \g<x>"),
        (r"^mache? es (?P<x>(?:im|in der) [\w-]+) (?:schon |kuschelig |gemutlich |richtig |mollig )*warm$", r"Mach es \g<x> wärmer"),
        # Stimmung
        (r"^(?:mache?|stelle?) (?P<x>(?:das |die )?(?:licht|lampen?|lichter)\b.*?) (?:et)?was gemutlich(?:er)?$|^(?:mache?|stelle?) (?P<y>(?:das |die )?(?:licht|lampen?|lichter)\b.*?) gemutlich(?:er)?$",
         r"Stell \g<x>\g<y> auf 30 Prozent"),
        # Noch mehr Umwege zum Licht und zur Markise
        (r"^(?P<x>.+?) (?:ist|sind) (?:immer )?noch an,? (?:mach|schalte?) (?:das|es|die|sie) (?:mal |bitte |doch )*aus$", r"Mach \g<x> aus"),
        (r"^hast du (?P<x>(?:das|die|den|alle) .+?) aus(?:gemacht|geschaltet)$", r"Ist \g<x> aus"),
        (r"^hast du (?P<x>(?:das|die|den|alle) .+?) (?:an|ein)(?:gemacht|geschaltet)$", r"Ist \g<x> an"),
        (r"^(?P<v>mache?|schalte?) (?:drausen|ausen) das licht (?P<x>an|aus|ein)$|^(?P<w>mache?|schalte?) das licht (?:drausen|ausen) (?P<y>an|aus|ein)$",
         r"\g<v>\g<w> das Licht auf der Terrasse \g<x>\g<y>"),
        # "sollen rausfahren" kommt hier als "sollen schließen" an (intents.text.awning_terms)
        (r"^(?P<x>(?:die )?markisen?(?: [\w-]+)?) (?:sollen?|konnen|kann|mussen|muss) (?:jetzt |wieder )*(?:schliesen|zu)$", r"Mach \g<x> zu"),
        (r"^(?P<x>(?:die )?markisen?(?: [\w-]+)?) (?:sollen?|konnen|kann|mussen|muss) (?:jetzt |wieder )*(?:offnen|auf)$", r"Mach \g<x> auf"),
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
    text = re.sub(r"^[Hh]ab (?=ich|wir|du)", "Habe ", text)
    if found := _PLURAL.match(flat(text)):
        text = _VERBS[found["v"]] + text[found.end("v") :]
    if found := _BECAUSE.match(flat(text)):  # "Es regnet, fahr die Markisen ein"
        text = text[found.end() :]
    text = re.sub(r"\bauf der (Nord|Ost|Süd|West)seite\b", r"\1", text, flags=re.IGNORECASE)
    text = _URGE.sub("", without_reason(text) or text)
    return text[:1].upper() + text[1:]


# "Mach mal die Musik aus bitte": Füllwörter, aber "noch mal" und "einmal" heißen etwas
_FILLERS = re.compile(
    r"(?<!noch )\b(?:mal eben|mal|bitte|doch|eben|kurz|schnell|einfach|vielleicht|cat)\b[, ]*",
    re.IGNORECASE,
)
# Diese Sätze hielte sonst die Musik oder das Wetter für ihren Auftrag. Sie werden deshalb schon vor
# dem ersten Versuch umgeschrieben. Nur eindeutige Wendungen aufnehmen.
_FIRST: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(a), b)
    for a, b in (
        (
            r"^(?:spiele?|lies|gib|sage?|was ist|zeige?)(?: mir)? (?:bitte )?(?:meine|die|eine) (?:tagliche|heutige) zusammenfassung(?: (?:ab|vor))?$|^(?:meine )?tagliche zusammenfassung$",
            "Tagesüberblick",
        ),
        (
            r"^(?:spiele?|starte?|offne|lass uns|wollen wir)(?: mit mir| mal)? (?P<x>schnick[ ,]*schnack[ ,]*schnuck|(?:schere|stein|papier)[ ,]*(?:schere|stein|papier)[ ,]*(?:schere|stein|papier)|zahlen ?raten)(?: spielen)?$",
            r"Lass uns \g<x> spielen",
        ),
        (
            r"^(?:spiele?|starte?|offne|mache?|lass uns|wollen wir|ich (?:will|mochte))(?: mit mir| mit uns| mal| bitte)* (?:(?:ein|das|noch ein|eine runde) )?(?:[\w-]*quiz(?: \w+)?|gehirnjogging|wer wird millionar|quizfragen|richtig oder falsch|trivial pursuit)(?: (?:spielen|machen))?$|"
            r"^(?:(?:gib|stelle?) (?:mir|uns) (?:eine|noch eine) quizfrage|quiz|quizfrage|gehirnjogging|wer wird millionar)$",
            "Quiz",
        ),
        (
            r"^(?:spiele?|starte?|lass uns|wollen wir|ich (?:will|mochte))(?: mit mir| mit uns| mal)* (?:eine runde )?stadt[ ,-]*land[ ,-]*fluss(?: spielen)?$|^stadt[ ,-]*land[ ,-]*fluss$",
            "Stadt Land Fluss",
        ),
        (
            r"^(?:spiele?|starte?|offne|lass uns|wollen wir)(?: mit mir| mal)* (?:zwanzig fragen|20 fragen|wer bin ich|akinator|werbung raten|escape room|exit room|song ?quiz)(?: spielen)?$",
            "Ratespiel",
        ),
        (r"^(?:google|googel|googl)(?: mal| bitte| was| etwas)+$", "Suche im Internet"),
        (r"^(?:wie lautet|was ist)(?: das)? ratsel des tages$", "Gib mir ein Rätsel"),
        (
            r"^(?:spiele?|mache?) (?:schlafgerausche|einschlafgerausche|gerausche zum (?:ein)?schlafen)(?: an)?$",
            "Spiele Regengeräusche",
        ),
        (
            r"^(?:spiele?|mache?) (?:das |den )?(?P<w>nachste[ns]?|vorige[ns]?|letzte[ns]?) (?:lied|song|titel|track)(?: (?:an|ab))?$",
            r"\g<w> Lied",
        ),
        (r"^(?P<x>spiele? .+?) (?:auf|von|bei|uber) tune ?in$", r"\g<x>"),
        (
            r"^spiele? (?P<r>im [\w-]+|in der [\w-]+) (?P<x>musik\b.*|(?:et)?was von .+)$",
            r"Spiele \g<x> \g<r>",
        ),
        (r"^(?:notiere?|notier dir|vermerke?),? dass (?P<x>.+)$", r"Merk dir, dass \g<x>"),
        (
            r"^ich habe (?P<d>morgen|ubermorgen|am \w+) frei[.,;]? weck mich (?P<x>um .+)$",
            r"Weck mich \g<d> \g<x>",
        ),
        (r"^kundige? an[:,]? (?:dass )?(?P<x>.{4,})$", r"Durchsage: \g<x>"),
        (
            r"^was ist die (?:erweiterte )?(?:wetter)?vorhersage (?:fur|in) (?P<x>[\w -]+)$",
            r"Wie wird das Wetter die nächsten Tage in \g<x>",
        ),
        (
            r"^was steht (?:heute |gerade )?in den nachrichten$|^(?:was gibt es |gibt es )neues in der welt$",
            "Was gibt es Neues",
        ),
        (
            r"^(?:sage? mir,? ob|weist du,? ob) (?P<d>heute |morgen )?die sonne (?P<d2>heute |morgen )?(?:scheint|scheinen wird|rauskommt)$|^scheint (?P<d3>heute |morgen )?die sonne(?P<d4> heute| morgen)?$",
            r"Wird es \g<d>\g<d2>\g<d3>\g<d4> sonnig",
        ),
        (
            r"^wie (?:hoch|gros) ist die (?:regen|niederschlags)wahrscheinlichkeit(?P<d> .+)?$",
            r"Regnet es \g<d>",
        ),
        (r"^fuge? (?:meiner|der) liste (?P<x>.+?) hinzu$", r"Setz \g<x> auf die Einkaufsliste"),
        (
            r"^wann (?:findet|ist) mein nachster termin(?: statt)?$|^mein nachster termin$",
            "Was ist mein nächster Termin",
        ),
        (
            r"^was steht (?P<d>morgen|ubermorgen|am \w+)(?: (?:fruh|abend|vormittag|nachmittag))? an$",
            r"Welche Termine habe ich \g<d>",
        ),
    )
)


def before(text: str) -> str:
    """Der Satz für den ersten Versuch. `text` ohne Anrede und Satzzeichen am Ende."""
    return _by_rule(" ".join(text.split()), _FIRST) or text


_SHORT_ES = re.compile(
    r"\b(wie|was|wo|wird|ist|gibt|geht|regnet|schneit|mach|hat)(?:['’]s|\ss)\b", re.I
)


def _bare(text: str) -> str:
    text = _SHORT_ES.sub(r"\1 es", text)
    out = " ".join(_FILLERS.sub("", text).split()).strip(" ,")
    return out[:1].upper() + out[1:]


def rephrasings(text: str) -> list[str]:
    """Alle Fassungen des Satzes, die beste zuerst, ohne ihn selbst. `text` ohne Anrede und
    Satzzeichen am Ende."""
    text = " ".join(text.split())
    out: list[str] = []
    short = _simpler(text)
    for version in dict.fromkeys((text, short, _bare(short))):
        if not version:
            continue
        for found in (_by_rule(version), version):
            if found and found not in out and flat(found) != flat(text):
                out.append(found)
    return out


def rephrase(text: str) -> str | None:
    """Die beste Fassung, None wenn es keine gibt."""
    return next(iter(rephrasings(text)), None)


def _by_rule(text: str, rules: tuple[tuple[re.Pattern[str], str], ...] = _RULES) -> str | None:
    plain = flat(text)
    for pattern, new in rules:
        if found := pattern.match(plain):
            named = {
                k: text[found.start(k) : found.end(k)] if found[k] else ""
                for k in found.groupdict()
            }
            out = re.sub(r"\\g<(\w+)>", lambda m, values=named: values[m.group(1)], new)
            return " ".join(out.split())
    return None
