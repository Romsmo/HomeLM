"""Wann Cat von selbst im Internet nachschlägt (docs/web.md).

Das kleine Modell erfindet Namen und Zahlen, statt zu sagen, dass es sie nicht kennt. Klare
Faktenfragen gehen deshalb ohne Modell in die Suche. Beim Rest entscheidet das Modell: Gibt es auf,
sucht Cat, sofern die Frage dafür taugt. Alle Funktionen bekommen den geglätteten Satz (`flat`).
"""

import re

# Fragen, deren Antwort im Haus, im Gespräch oder im Geschmack liegt, nicht im Internet.
_AT_HOME = re.compile(
    r"\b(?:ich|mich|mir|mein\w*|du|dich|dir|dein\w*|wir|uns|unser\w*|ihr|euch|euer|eure\w*|cat|"
    r"er|sie|ihn|ihm|ihnen|das hier|hier|da|dort|daran|davon|dazu|damit|"
    r"mama|mami|papa|papi|oma|opa|mutter|vater|bruder|schwester|"
    r"timer|wecker|erinnerung\w*|einkaufsliste|liste\w*|termine?|kalender|notiz\w*|durchsage|"
    r"licht\w*|lampen?|rollos?|rolll?aden|markisen?|heizung|steckdosen?|fenster|haustur|garage\w*|"
    r"fernbedienung|schlussel|handy|mull\w*|tonne|besuch|elternabend|schule|training|postbote|"
    r"essen|abendessen|mittagessen|"
    r"besser|schoner|schneller|schlimm\w*|passiert|los|kaputt|wichtig|richtig|falsch|neues?|angerufen|"
    r"geklingelt|angelassen|prozent|wurzel|plus|minus|mal|\w*regen\w*|witz\w*|soll\w*|wurdest|findest|magst|empfiehlst|unterschied|"
    r"warum|wieso|weshalb|wozu|wetter|temperatur|uhr|spat)\b|"
    r"\bauf \w+isch$|\bin (?:dezimal|hexadezimal|binar)\b"
)
# "Wer hat den": Da fehlt das Ende, vermutlich verhört.
_CUT_OFF = re.compile(
    r"\b(?:der|die|das|den|dem|des|ein|eine[nmrs]?|und|oder|von|vom|in|im|am|an|auf|zu|zum|zur|mit|"
    r"fur|ist|hat|war|sind|es|eigentlich)$"
)
_DONE = (
    r"(?:gewonnen|verloren|erfunden|entdeckt|geschrieben|komponiert|gemalt|gebaut|gegrundet|gesungen|"
    r"regiert|besiegt|entwickelt|produziert|moderiert|gespielt|erschaffen|geschossen|geheiratet|"
    r"gedreht|entworfen|bestiegen|unterschrieben)"
)
_MOST = r"\w{3,}ste[nrsm]?"
_SURE = tuple(
    re.compile(p)
    for p in (
        rf"^wer hat\b.+\b{_DONE}$",
        r"^wer (?:gewann|erfand|entdeckte|schrieb|malte|baute|grundete|komponierte|sang|singt|spielt|"
        r"spielte|regiert|regierte|fuhrt|moderiert|trainiert|besitzt|produziert|heiratete) \w.+",
        rf"^(?:wer|was|wie heist|wie heisen|wo) (?:ist|war|sind|waren|liegt)?\s?(?:der|die|das) {_MOST}\b.+",
        r"^(?:in|aus|auf|an|zu|seit|von) (?:welche[mnrs]?|wann|wem)\b.+",
        r"^wann (?:war|waren|wurden?|starb|erscheint|erschien|startet|startete|begann|endete|fiel|entstand|"
        r"gab|lebte|findet)\b.+",
        r"^wann (?:kommt|kommen)\b.+\b(?:raus|heraus|ins kino|in die kinos|auf netflix)$",
        r"^wo (?:liegt|liegen|findet|fand|wurde|wurden|wachst|wachsen|lebt|leben|spielt|steht) \w.+",
        r"^was (?:kostet|kosten|kostete|verdient|verdienen|wiegt|wiegen|passierte|geschah|bedeutet|heist)\b.+",
        r"^wie viele? (?!(?:tage|stunden|minuten|sekunden|wochen|monate|liter|gramm|ist|sind|mal|zeit|geld)\b)"
        r"\w+ (?:hat|haben|gibt es|gab es|leben|lebten|starben|sterben|spielen|passen|wohnen|braucht|kostet)\b.+",
        r"^wie viel (?:kostet|kosten|verdient|wiegt|wiegen)\b.+",
        r"^wie (?:hoch|gros|lang|alt|schwer|schnell|tief|weit|teuer|heis|breit|stark|giftig|gefahrlich) "
        r"(?:ist|war|sind|waren|wird|werden|kann|konnen) \w.+",
        r"^wie (?:alt|gros|schwer|schnell|lange) (?:wird|werden|lebt|leben)\b.+",
        r"^wie (?:heist|heisen|hies|hiesen) (?:der|die|das) \w.+",
        rf"^welche[rsnm]? \w+ (?:ist|war|hat|haben|sind) (?:der|die|das|den) (?:{_MOST}|meisten)\b.*",
        rf"^welche[rsnm]? \w+ (?:hat|haben|gewann|gehort|gehoren|liegt|liegen)\b.*(?:{_DONE}|zu \w+|in \w+)$",
        r"^wie (?:ging|ist) .+ (?:aus|ausgegangen)$",
    )
)
# Wissen, für das es keinen Artikel gab: "Was ist Kombucha", "Wer ist Max Mustermann".
_TOPIC = re.compile(
    r"^(?:wer|was) (?:ist|war|sind|waren) (?!(?:der|die|das|den)\b)(?:eine? )?\w{4,}.*"
)
_QUESTION = re.compile(
    r"^(?:wer|was|wann|wo|woher|wohin|wie|welche[mnrs]?|wessen|wem|wen|gibt es|gab es|stimmt es|ist es wahr|"
    r"weist du|kennst du|erzahle? mir (?:etwas |was )?(?:uber|von)|(?:in|aus|auf|seit|von|zu) (?:welche[mnr]?|wann))\b"
)
_VAGUE = re.compile(
    r"^(?:wo (?:ist|sind|liegt|steht) (?:der|die|das|den)\b|wie (?:geht|ware|mach|macht|kann|konnte|fuhlt)|"
    r"was (?:ist los|gibt|geht|machst|macht|denkst|meinst|ware|tun|nun|ist das|kann man)|wer (?:ist da|kommt|klingelt))"
)
MAX_WORDS = 16


def _outside(plain: str) -> bool:
    words = plain.split()
    if not 3 <= len(words) <= MAX_WORDS or _CUT_OFF.search(plain):
        return False
    # "weißt du", "kennst du" gehören zur Frage und machen sie nicht persönlich.
    body = re.sub(r"^(?:weist|kennst) du |^erzahle? mir ", "", plain)
    return not _AT_HOME.search(body)


def surely(plain: str) -> bool:
    """Eine Faktenfrage, die gleich in die Suche geht."""
    if not _outside(plain) or _VAGUE.match(plain):
        return False
    return any(p.match(plain) for p in _SURE) or bool(_TOPIC.match(plain))


def worth_a_search(plain: str) -> bool:
    """Das Modell kennt die Antwort nicht. Könnte sie im Internet stehen?"""
    return _outside(plain) and bool(_QUESTION.match(plain)) and not _VAGUE.match(plain)
