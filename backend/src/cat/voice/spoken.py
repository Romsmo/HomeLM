"""Macht aus geschriebenem Text gesprochenen (docs/voice.md): "am 2. Oktober 1989" wird "am zweiten
Oktober neunzehnhundertneunundachtzig".

Beide Stimmen bekommen nur Wörter. Selbst lesen sie Ziffern falsch oder holprig, und jeder Punkt
klingt für sie nach Satzende. `ends_sentence` sagt deshalb auch dem Zerteiler (`sentences.py`),
welcher Punkt ein Satzende ist.
"""

import re

from num2words import num2words

MONTHS = "Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember"
_MONTH_NAMES = MONTHS.split("|")
_DAYS = "Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag"
MAX_DIGITS = 12  # längere Zahlen sind keine Mengen (Kennungen): Ziffer für Ziffer


def cardinal(number: int) -> str:
    return num2words(number, lang="de")


def digits(number: str) -> str:
    return " ".join(cardinal(int(d)) for d in number if d.isdigit())


# --- Satzende oder nicht ---

# Nach diesen Wörtern ist "2." eine Ordnungszahl ("am 2.", "der 3. Platz").
_WEAK = (
    "am|dem|den|des|vom|zum|zur|im|beim|ins|jeden|jedem|jedes|diesen|diesem|dieses|einen|einem|"
    "einer|meinem|meinen|meiner|unserem|unseren|unserer|eurem|euren|eurer|deinem|deinen|deiner|"
    "ihrem|ihren|ihrer|seinem|seinen|seiner|keinen|keinem"
)
_NOMINATIVE = "der|die|das|dieser|diese|jeder|jede"  # "der zweite"
_MIXED = "ein|mein|dein|sein|unser|euer|ihr|kein"  # "ein zweiter"
_FEMININE = "eine|meine|deine|seine|unsere|eure|ihre|keine"  # "eine zweite"
_WITH = "ab|bis|seit|vor|nach|von|mit|bei|zu|in|an|auf|aus|hinter|über|unter|während|wegen|trotz"
_DETERMINER = re.compile(rf"\b(?:{_WEAK}|{_NOMINATIVE}|{_MIXED}|{_FEMININE})\s+$", re.I)
# Dinge, die man zählt, auch ohne Artikel davor: "2. Bundesliga", "1. FC Köln".
_COUNTED = (
    rf"{MONTHS}|Jan|Feb|Mär|Apr|Jun|Jul|Aug|Sept?|Okt|Nov|Dez|Platz|Rang|Liga|Bundesliga|FC|"
    "Weltkrieg|Advent|Weihnachtsfeiertag|Weihnachtstag|Feiertag|Stock|Stockwerk|Etage|Klasse|"
    "Spieltag|Halbzeit|Runde|Woche|Quartal|Jahrhundert|Jh|Kapitel|Teil|Staffel|Folge|Gang|Mal|"
    "Geburtstag|Hälfte|Tag|Versuch|Schritt|Generation"
)
_COUNTED_NEXT = re.compile(rf"\s*(?:{_COUNTED})\b")
# "2. bis 5. Oktober", "24. und 25. Dezember", "2./3. Oktober"
_CHAIN_NEXT = re.compile(r"\s*(?:bis|und|oder|[-–/])\s*\d{1,2}\.(?!\d)")
# So fängt ein neuer Satz an, nicht das Wort zu einer Ordnungszahl.
_OPENER = re.compile(
    r"\s+(?:Der|Die|Das|Dem|Den|Ein|Eine|Dann|Danach|Dort|Da|Ich|Du|Er|Sie|Es|Wir|Ihr|Und|Oder|"
    r"Aber|Am|Im|In|Um|Bis|Ab|Auf|An|Bei|Mit|Von|Zu|Für|Wenn|Weil|Soll|Sollen|Willst|Möchtest|"
    r"Heute|Morgen|Gestern|Jetzt|Aktuell|Damit|Davor|Dazu|Dabei|Danke|Ja|Nein|Okay|Gut|Noch|Nur|"
    r"Was|Wer|Wo|Wie|Wann|Quelle|Insgesamt|Außerdem|Draußen|Drinnen|Er|Mehr|Kein|Keine)\b"
)

_ABBREVIATIONS: tuple[tuple[str, str], ...] = (
    (r"z\.\s?B\.", "zum Beispiel"), (r"z\.\s?T\.", "zum Teil"), (r"d\.\s?h\.", "das heißt"),
    (r"u\.\s?a\.", "unter anderem"), (r"u\.\s?U\.", "unter Umständen"),
    (r"o\.\s?ä\.", "oder ähnlich"), (r"i\.\s?d\.\s?R\.", "in der Regel"),
    (r"s\.\s?o\.", "siehe oben"), (r"s\.\s?u\.", "siehe unten"), (r"v\.\s?a\.", "vor allem"),
    (r"v\.\s?Chr\.", "vor Christus"), (r"n\.\s?Chr\.", "nach Christus"),
    (r"bzw\.", "beziehungsweise"), (r"bspw\.", "beispielsweise"), (r"ca\.", "circa"),
    (r"usw\.", "und so weiter"), (r"etc\.", "et cetera"), (r"evtl\.", "eventuell"),
    (r"ggf\.", "gegebenenfalls"), (r"inkl\.", "inklusive"), (r"exkl\.", "exklusive"),
    (r"zzgl\.", "zuzüglich"), (r"max\.", "maximal"), (r"vgl\.", "vergleiche"),
    (r"sog\.", "sogenannt"), (r"geb\.", "geboren"), (r"gest\.", "gestorben"),
    (r"Nr\.", "Nummer"), (r"Dr\.", "Doktor"), (r"Prof\.", "Professor"), (r"Hr\.", "Herr"),
    (r"St\.", "Sankt"), (r"Str\.", "Straße"), (r"Tel\.", "Telefon"), (r"Jh\.", "Jahrhundert"),
    (r"Mio\.", "Millionen"), (r"Mrd\.", "Milliarden"), (r"Tsd\.", "Tausend"),
    (r"Std\.", "Stunden"), (r"Sek\.", "Sekunden"),
)  # fmt: skip
_ABBREVIATION = tuple((re.compile(rf"(?<!\w){a}"), b) for a, b in _ABBREVIATIONS)
_ENDS_WITH_ABBREVIATION = re.compile(
    r"(?<!\w)(?:"
    + "|".join(a for a, _ in _ABBREVIATIONS)
    + r"|min\.|\w+str\.|[A-Za-zÄÖÜäöü]\.|(?:Mo|Di|Mi|Do|Fr|Sa|So|Jan|Feb|Aug|Sept?|Okt|Nov|Dez)\.)$"
)
_MAY_END = re.compile(r"(?:usw|etc|Chr|o\.\s?ä|Jh|Mio|Mrd|Str|Std|Sek|min)\.$")


def ends_sentence(before: str, after: str) -> bool | None:
    """Endet hier ein Satz? `before` reicht bis einschließlich Satzzeichen, `after` ist der Rest.
    None: Das zeigt erst das nächste Wort, es ist noch nicht ganz da."""
    if not before.endswith("."):
        return True
    number = re.search(r"(?<![\w,.:])(\d{1,2}|\d{1,2}\.\d{1,2})\.$", before)
    short = _ENDS_WITH_ABBREVIATION.search(before)
    following = re.match(r"\s*(\S+)(\s|$)", after)
    if following is None:
        return None
    if following[1][0].islower():
        return False  # so beginnt im Deutschen kein Satz
    if short:
        return bool(_MAY_END.search(before)) and following[1][0].isupper()
    if number is None:
        return True
    if not following[2] and following[1][-1].isalnum():
        return None  # "2. Okt": Monat oder neuer Satz?
    return not _is_ordinal(before[: number.start()], after)


def _is_ordinal(before: str, after: str) -> bool:
    """Ist "2." zwischen diesen Texten eine Ordnungszahl?"""
    if re.match(r"\s*[a-zäöüß]", after) and not re.match(r"\s*(?:bis|und|oder)\b", after):
        return True
    if _COUNTED_NEXT.match(after) or _CHAIN_NEXT.match(after):
        return True
    if not before.strip() or before.endswith("\n"):
        return True  # Aufzählung
    if not _DETERMINER.search(before):
        return False
    if re.match(r"\s*(?:$|[,;:!?)])", after) or _OPENER.match(after):
        return not re.search(r"\b(?:die|das|eine?)\s+$", before, re.I)  # "am 5." ist ein Tag
    return True


# --- Ordnungszahlen und Datum ---

_ORDINAL = re.compile(r"(?<![\w,.:])(\d{1,3})\.(?!\d)")


def _ending(before: str) -> str:
    """Die Beugung nach dem, was davor steht: "der zweite", "am zweiten", "zweiter"."""
    # "am Freitag, 2. Oktober": Es zählt das Wort vor dem Wochentag.
    before = re.sub(rf"(?:{_DAYS}),?\s+$", "", before)
    if re.search(r"\b(?:ist|war|heute)\s+$", before, re.I):
        return "e"  # "Heute ist der zweite Oktober"
    if re.search(rf"\b(?:{_WITH})\s+(?:der|dieser|jeder)\s+$", before, re.I):
        return "n"  # "in der zweiten Woche"
    if re.search(rf"\b(?:{_NOMINATIVE}|{_FEMININE})\s+$", before, re.I):
        return ""
    if re.search(rf"\b(?:{_WEAK}|{_WITH})\s+$", before, re.I):
        return "n"
    return "r"


def _ordinals(text: str) -> str:
    out, last, ending = "", 0, "r"
    for found in _ORDINAL.finditer(text):
        before, after = text[: found.start()], text[found.end() :]
        if not _is_ordinal(before, after):
            continue
        between = text[last : found.start()]
        word = num2words(int(found[1]), lang="de", to="ordinal")
        counted = _COUNTED_NEXT.match(after) or _CHAIN_NEXT.match(after)
        if not before.strip() and not counted:
            out += f"{word}ns: "  # Aufzählung: "erstens: Milch"
            last = found.end() + len(after) - len(after.lstrip())
            continue
        # "vom 2. bis 5. Oktober", "der 1. und 2. Feiertag": beide gleich gebeugt.
        if not (last and re.fullmatch(r"\s*(?:bis|und|oder|[-–/])\s*", between)):
            ending = _ending(before)
        elif between.strip() in ("-", "–"):
            between = " bis "
        elif between.strip() == "/":
            between = " und "
        gap = " " if after[:1].isalpha() else ""
        if ending == "n" and _OPENER.match(after):
            gap = "."  # "Er kam am 5. Dann ...": Tag und Satzende zugleich
        if ending == "e":
            word, tail = f"der {word}", ""
        else:
            tail = ending
        out += f"{between}{word}{tail}{gap}"
        last = found.end()
    return out + text[last:]


def _date(day: str, month: str, year: str | None) -> str | None:
    if not (1 <= int(day) <= 31 and 1 <= int(month) <= 12):
        return None
    if year and len(year) == 2:
        year = f"{'20' if int(year) < 70 else '19'}{year}"
    return f"{int(day)}. {_MONTH_NAMES[int(month) - 1]}{f' {year}' if year else ''}"


def _dates(text: str) -> str:
    text = re.sub(
        r"(?<![\w.-])(\d{4})-(\d{2})-(\d{2})(?![\w-])",
        lambda m: _date(m[3], m[2], m[1]) or m[0],
        text,
    )
    return re.sub(
        r"(?<!Version )(?<!Modell )(?<![\w.,:])(\d{1,2})\.\s?(\d{1,2})\.(?:\s?((?:19|20)\d{2})(?!\d)|(\d{2})(?![\d.]))?",
        lambda m: _date(m[1], m[2], m[3] or m[4]) or m[0],
        text,
    )


_SHORT_MONTH = re.compile(r"(?<=\d\. )(Jan|Feb|Mär|Apr|Jun|Jul|Aug|Sept?|Okt|Nov|Dez)(?:\.|(?!\w))")
_SHORT_DAYS = {"Mo": "Montag", "Di": "Dienstag", "Mi": "Mittwoch", "Do": "Donnerstag",
               "Fr": "Freitag", "Sa": "Samstag", "So": "Sonntag"}  # fmt: skip
_SHORT_DAY = "|".join(_SHORT_DAYS)


def _short_names(text: str) -> str:
    text = _SHORT_MONTH.sub(lambda m: next(n for n in _MONTH_NAMES if n.startswith(m[1][:3])), text)
    text = re.sub(
        rf"\b({_SHORT_DAY})\.?\s?[-–]\s?({_SHORT_DAY})\b\.?",
        lambda m: f"{_SHORT_DAYS[m[1]]} bis {_SHORT_DAYS[m[2]]}",
        text,
    )
    return re.sub(rf"\b({_SHORT_DAY})\.(?=,|\s\d)", lambda m: _SHORT_DAYS[m[1]], text)


_YEAR_CUE = re.compile(
    rf"(?:\b(?:Jahr|Jahre|Jahres|Jahren|in|seit|von|vom|bis|ab|um|anno|nach|vor|zwischen|und|"
    rf"Anfang|Mitte|Ende|Sommer|Winter|Herbst|Frühjahr|Frühling|{MONTHS})|\()\s*$"
)
_YEAR = re.compile(r"(?<![\w.,:-])(1[1-9]\d{2})(?![\w:]|[.,]\d)")


def _years(text: str) -> str:
    """1989 ist "neunzehnhundertneunundachtzig", 1989 Meter sind "eintausend..."."""

    def word(match: re.Match[str]) -> str:
        amount = re.match(r"\s*(?:[A-ZÄÖÜ]\w|[%€$°]|(?:k|c|m)?m\b|k?g\b)", text[match.end() :])
        if amount and not _YEAR_CUE.search(text[: match.start()]):
            return match[0]
        return num2words(int(match[1]), lang="de", to="year")

    text = _YEAR.sub(word, text)
    # "WM 2026/27"
    text = re.sub(r"\b(20\d{2})/(\d{2})\b", r"\1 \2", text)
    return re.sub(
        r"\b(\d{2,4})er\b",
        lambda m: (
            num2words(int(m[1]), lang="de", to="year" if 1100 <= int(m[1]) < 2000 else "cardinal")
            + "er"
        ),
        text,
    )


# --- Uhrzeit, Spielstand, Bereiche ---

_CLOCK = re.compile(r"(?<![:\d])([01]?\d|2[0-4]):([0-5]\d)(?:\s*Uhr\b)?(?![:\d])")
_CLOCK_DOT = re.compile(r"(?<![:\d.,])([01]?\d|2[0-4])\.([0-5]\d)(?=\s*Uhr\b)(?:\s*Uhr\b)")
_SCORED = re.compile(r"(?:\b(?:mit|Endstand|Spielstand|Ergebnis|gewann|gewannen|siegte)\s+)$")


def _times(text: str) -> str:
    def clock(match: re.Match[str]) -> str:
        """ "22:44 Uhr" wird "22 Uhr 44", "07:00" wird "7 Uhr" (so, wie man es sagt)."""
        if "Uhr" not in match[0] and _SCORED.search(text[: match.start()]):
            return f"{match[1]} zu {match[2]}"
        hour, minute = int(match[1]), int(match[2])
        return f"{hour} Uhr {minute}" if minute else f"{hour} Uhr"

    text = _CLOCK_DOT.sub(lambda m: f"{m[1]}:{m[2]} Uhr", text)
    text = _CLOCK.sub(clock, text)
    text = re.sub(r"(?<![:\d])(\d{1,3}):(\d{1,3})(?![:\d])", r"\1 zu \2", text)
    return re.sub(
        r"(?<![:\d])(\d{1,2}):([0-5]\d):([0-5]\d)(?![:\d])",
        lambda m: f"{int(m[1])} Stunden {int(m[2])} Minuten {int(m[3])} Sekunden",
        text,
    )


def _ranges(text: str) -> str:
    text = re.sub(r"(?<=\d)\s?[–—]\s?(?=[-−]?\d)|(?<=Uhr)\s?[-–]\s?(?=\d)", " bis ", text)
    text = re.sub(
        r"(?<![\d.,/-])(\d+(?:,\d+)?) ?- ?(\d+(?:,\d+)?)(?![\d/-]|\.\d)", r"\1 bis \2", text
    )
    text = re.sub(r"(?<=\d)\s?[x×*]\s?(?=\d)", " mal ", text)
    text = re.sub(r"(?<=\d)\s?=\s?(?=[-−]?\d)", " ist gleich ", text)
    return re.sub(r"(?<=\d)\s?\+\s?(?=\d)", " plus ", text)


# --- Einheiten und Geld ---

# (geschrieben, Mehrzahl, Einzahl). Nur direkt nach einer Zahl. Das Längere steht zuerst.
_UNITS: tuple[tuple[str, str, str], ...] = (
    ("°C", "Grad", ""), ("° C", "Grad", ""), ("°", "Grad", ""), ("%", "Prozent", ""),
    ("‰", "Promille", ""), ("ppm", "P P M", ""), ("km/h", "Kilometer pro Stunde", ""), ("m/s", "Meter pro Sekunde", ""),
    ("l/m²", "Liter pro Quadratmeter", ""), ("µg/m³", "Mikrogramm pro Kubikmeter", ""),
    ("μg/m³", "Mikrogramm pro Kubikmeter", ""), ("ct/kWh", "Cent pro Kilowattstunde", ""),
    ("€/kWh", "Euro pro Kilowattstunde", ""), ("€/l", "Euro pro Liter", ""),
    ("Mbit/s", "Megabit pro Sekunde", ""), ("MBit/s", "Megabit pro Sekunde", ""),
    ("km²", "Quadratkilometer", ""), ("cm²", "Quadratzentimeter", ""), ("m²", "Quadratmeter", ""),
    ("qm", "Quadratmeter", ""), ("m³", "Kubikmeter", ""), ("km", "Kilometer", ""),
    ("cm", "Zentimeter", ""), ("mm", "Millimeter", ""), ("kg", "Kilogramm", ""),
    ("mg", "Milligramm", ""), ("ml", "Milliliter", ""), ("cl", "Zentiliter", ""),
    ("kWh", "Kilowattstunden", "Kilowattstunde"), ("MWh", "Megawattstunden", "Megawattstunde"),
    ("Wh", "Wattstunden", "Wattstunde"), ("mAh", "Milliamperestunden", "Milliamperestunde"),
    ("kW", "Kilowatt", ""), ("MW", "Megawatt", ""), ("GW", "Gigawatt", ""), ("W", "Watt", ""),
    ("V", "Volt", ""), ("A", "Ampere", ""), ("kB", "Kilobyte", ""), ("KB", "Kilobyte", ""),
    ("MB", "Megabyte", ""), ("GB", "Gigabyte", ""), ("TB", "Terabyte", ""),
    ("kHz", "Kilohertz", ""), ("MHz", "Megahertz", ""), ("GHz", "Gigahertz", ""),
    ("Hz", "Hertz", ""), ("hPa", "Hektopascal", ""), ("mbar", "Millibar", ""), ("dB", "Dezibel", ""),
    ("kcal", "Kilokalorien", "Kilokalorie"), ("PS", "P S", ""), ("lx", "Lux", ""),
    ("Std", "Stunden", "Stunde"), ("min", "Minuten", "Minute"), ("Min", "Minuten", "Minute"),
    ("sek", "Sekunden", "Sekunde"), ("Sek", "Sekunden", "Sekunde"), ("ms", "Millisekunden", ""),
    ("ha", "Hektar", ""), ("m", "Meter", ""), ("g", "Gramm", ""), ("l", "Liter", ""),
    ("h", "Stunden", "Stunde"), ("s", "Sekunden", "Sekunde"), ("t", "Tonnen", "Tonne"),
    ("ct", "Cent", ""), ("Ct", "Cent", ""), ("EUR", "Euro", ""), ("€", "Euro", ""),
    ("USD", "Dollar", ""), ("$", "Dollar", ""), ("£", "Pfund", ""), ("CHF", "Franken", ""),
    ("Mio", "Millionen", "Million"), ("Mrd", "Milliarden", "Milliarde"),
)  # fmt: skip
_UNIT_WORDS = {written: (many, one or many) for written, many, one in _UNITS}
_AMOUNT = r"\d+(?:\.\d{3})*(?:,\d+)?"
_UNIT = re.compile(
    rf"(?<![\w.,])({_AMOUNT}) ?("
    + "|".join(re.escape(u) for u in sorted(_UNIT_WORDS, key=len, reverse=True))
    + r")(?![\w²³/])(?:(?<=Std|Min|min|Sek|sek|Mio|Mrd)\.(?=\s*[a-zäöü€$]|\s+(?!(?:Das|Die|Der|Es|Ich|Und|Aber|Dann|Soll)\b)[A-Z]))?"
)
_MONEY = re.compile(r"(?<![\w.,])(\d+(?:\.\d{3})*),(\d{2}|-+|–)\s?(?:€|EUR\b|Euro\b)")


def _money(match: re.Match[str]) -> str:
    """ "3,99 €" -> "3 Euro 99", "0,99 €" -> "99 Cent"."""
    whole, cents = match[1], match[2]
    if not cents.isdigit() or cents == "00":
        return f"{whole} Euro"
    return f"{int(cents)} Cent" if whole == "0" else f"{whole} Euro {int(cents)}"


def _units(text: str) -> str:
    def word(match: re.Match[str]) -> str:
        many, one = _UNIT_WORDS[match[2]]
        return f"{match[1]} {one if match[1] == '1' else many}"

    text = re.sub(rf"([€$£])\s?({_AMOUNT})", r"\2 \1", text)
    text = _MONEY.sub(_money, text)
    text = _UNIT.sub(word, text)
    text = re.sub(r"\b(Million(?:en)?|Milliarden?)\s?€", r"\1 Euro", text)
    text = re.sub(r"\b(Million(?:en)?|Milliarden?)\s?\$", r"\1 Dollar", text)
    for sign, name in (("°C", " Grad"), ("°", " Grad"), ("%", " Prozent"), ("€", " Euro"),
                       ("§", " Paragraf "), ("²", " Quadrat"), ("³", " Kubik")):  # fmt: skip
        text = text.replace(sign, name)
    return text


# --- Eins ---

_FEMININE_NOUN = re.compile(
    r"(?:\w*(?:ung|heit|keit|ion|schaft|tät|uhr|stadt|person|nacht|e))$", re.I
)
_MASCULINE = frozenset(
    "Tag Monat Termin Timer Wecker Punkt Eintrag Artikel Euro Cent Meter Kilometer".split()
)
_NOT_FEMININE = re.compile(r"(?:auge|ende|junge|name|käse|gebäude|gemüse|kunde)$", re.I)
_LABEL = re.compile(
    r"\b(?:Platz|Nummer|Kanal|Teil|Folge|Rang|Formel|Stufe|Raum|Zimmer|Klasse|Tor|Linie|Gleis|"
    r"Kapitel|Seite|Komma|zu|mal|plus|minus|durch)\s+$"
)
_ONE = re.compile(r"(?<![\w.,:/-])1(?= (?P<next>[A-Za-zÄÖÜäöüß]\w+))")


def _ones(text: str) -> str:
    """ "1 Minute" ist eine Minute, "in 1 Tag" ist "in einem Tag"."""

    def word(match: re.Match[str]) -> str:
        before, noun = text[: match.start()], match["next"]
        if noun == "Uhr":
            return "ein"
        if _LABEL.search(before):
            return "eins"
        if noun[0].islower():
            if noun in ("und", "oder", "bis", "zu", "mal", "plus", "minus", "ist", "von"):
                return "eins"
            return "eine" if noun.endswith("e") else "ein" if re.search("e[rs]$", noun) else "eins"
        feminine = bool(_FEMININE_NOUN.match(noun)) and not _NOT_FEMININE.search(noun)
        if re.search(r"\b(?:in|vor|nach|seit|mit|von|aus|bei)\s+(?:\w+ \w+ und )?$", before, re.I):
            return "einer" if feminine else "einem"
        if noun in _MASCULINE and re.search(
            r"\b(?:für|um|auf|über|noch)\s+$|\b(?:hast|habe|hat|haben|gibt)\b[^.!?]*$", before, re.I
        ):
            return "einen"
        return "eine" if feminine else "ein"

    return _ONE.sub(word, text)


# --- Zahlen ---

_PHONE = re.compile(r"(?<![\w.,])(?:\+\d{2}|0\d{2,5})(?:[\s/-]+\d{2,}){1,6}")
_EMERGENCY = re.compile(r"(?<=\b(?:die|der) )11[02]\b(?!\s+[A-ZÄÖÜ])|(?<=Notruf )11[02]\b")
_FRACTIONS = {"½": "ein halb", "¼": "ein Viertel", "¾": "drei Viertel"}
_PARTS = {"1/2": "ein halb", "1/3": "ein Drittel", "2/3": "zwei Drittel", "1/4": "ein Viertel",
          "3/4": "drei Viertel"}  # fmt: skip
_NUMBER = re.compile(r"\d+(?:\.\d{3})*(?:,\d+)?(?!\.\d)")


def spell_numbers(text: str) -> str:
    """Alle übrigen Zahlen auf Deutsch ausschreiben."""

    def word(match: re.Match[str]) -> str:
        whole, _, decimals = match[0].replace(".", "").partition(",")
        if len(whole) > MAX_DIGITS or (len(whole) > 1 and whole[0] == "0"):
            spoken = digits(whole)
        else:
            spoken = cardinal(int(whole))
        return f"{spoken} Komma {digits(decimals)}" if decimals else spoken

    text = re.sub(
        r"(?<![\d./])([123])/([234])(?![\d./])", lambda m: _PARTS.get(m[0], f"{m[1]} {m[2]}"), text
    )
    text = re.sub(r"(?<=\d)/(?=\d)", " ", text)
    for sign, name in _FRACTIONS.items():
        text = re.sub(rf"(?<=\d)\s?{sign}", f" {name}", text).replace(sign, name)
    # Version 3.5, 192.168.0.10
    text = re.sub(
        r"(?<![\d.])\d+(?:\.\d+)+(?![\d,])",
        lambda m: (
            m[0] if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", m[0]) else m[0].replace(".", " Punkt ")
        ),
        text,
    )
    text = re.sub(r"(?<![\w,.)])[-−](?=\d)", "minus ", text)
    text = re.sub(r"(?<![\w,.)])\+(?=\d)", "plus ", text)
    text = re.sub(r"(?<![\w,.])1(?:-mal| ?x)\b", "einmal", text)
    text = re.sub(r"(?<![\w,.])(\d+)(?:-mal| ?x)\b", lambda m: cardinal(int(m[1])) + "mal", text)
    # "16-jährig" ist ein Wort, "5-Sterne-Hotel" sind mehrere.
    text = re.sub(
        r"(?<![\w,.])(\d+)-(?=[a-zäöü]|Jähr)", lambda m: cardinal(int(m[1])).lower(), text
    )
    text = re.sub(r"(?<=\d)-(?=[A-Za-zÄÖÜ])|(?<=[A-Za-zÄÖÜäöü])-(?=\d)", " ", text)
    text = re.sub(r"(?<=\d)(?=[A-Za-zÄÖÜäöü])|(?<=[A-Za-zÄÖÜäöüß])(?=\d)", " ", text)
    return _NUMBER.sub(word, _ones(text))


# --- Alles zusammen ---

_ROMAN = {"II": 2, "III": 3, "IV": 4, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "XI": 11, "XII": 12,
          "XIII": 13, "XIV": 14, "XV": 15, "XVI": 16, "XXIII": 23}  # fmt: skip
_KING = re.compile(rf"(?<=[a-zäöüß] )({'|'.join(sorted(_ROMAN, key=len, reverse=True))})\.?(?!\w)")
_DOMAIN = re.compile(
    r"\b(?:https?://)?(?:www\.)?((?:[\w-]+\.)+(?:de|com|org|net|eu|at|ch|info|tv))\b(?:/\S*)?"
)
_ACRONYM = re.compile(r"(?<![\w-])[BCDFGHJKLMNPQRSTVWXZ]{2,4}(?![\w-])")


def in_words(text: str) -> str:
    """Datum, Zahlen, Einheiten und Abkürzungen als Wörter. Ein zweiter Durchlauf ändert nichts."""
    text = re.sub(r"(?<=\d)[\u202f\u00a0\u2009](?=\d{3}(?!\d))", ".", text)
    text = re.sub(r"[\u202f\u00a0\u2009]", " ", text)
    text = _DOMAIN.sub(lambda m: m[1].replace(".", " Punkt "), text)
    if re.search(r"\d", text):
        text = _PHONE.sub(lambda m: ("plus " if m[0][0] == "+" else "") + digits(m[0]), text)
        text = _EMERGENCY.sub(lambda m: digits(m[0]), text)
        text = _short_names(_dates(text))
        text = _units(_times(text))
    text = re.sub(r"(?<=[a-zäöü])str\.(?=\s\d|\s[a-zäöü]|,|$)", "straße", text)
    text = re.sub(r"\b(\d+) min\.", r"\1 Minuten", text)
    for pattern, spoken in _ABBREVIATION:
        text = pattern.sub(spoken, text)
    text = _KING.sub(
        lambda m: "der " + num2words(_ROMAN[m[1]], lang="de", to="ordinal").capitalize(), text
    )
    text = re.sub(
        r"(?<=[a-zäöüß] )([IVX])\.(?=,| [a-zäöü])",
        lambda m: {"I": "der Erste", "V": "der Fünfte", "X": "der Zehnte"}[m[1]],
        text,
    )
    text = _ACRONYM.sub(lambda m: " ".join(m[0]), text)
    text = re.sub(r"\bCO(?=[2₂])", "C O ", text).replace("₂", "2")
    text = re.sub(r"\s?&\s?", " und ", text)
    if re.search(r"[\d½¼¾]", text):
        text = spell_numbers(_ranges(_years(_ordinals(text))))
    return " ".join(text.split())
