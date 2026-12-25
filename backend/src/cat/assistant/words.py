"""Deutsche Sprache auf Zeichenebene: gleich lange Kleinschreibung, Zahlen, Aufzählungen."""

import re

# Jedes Zeichen bleibt genau ein Zeichen: Fundstellen im geglätteten Text gelten so auch im
# Original, aus dem Namen und Listeneinträge kommen ("intents.text.fold" macht ä zu ae).
_FLAT = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "s", "é": "e", "è": "e", "–": "-"})


def flat(text: str) -> str:
    """ "Übermorgen früh" -> "ubermorgen fruh". Immer so lang wie das Original."""
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text).translate(_FLAT)


def _number_words() -> dict[str, float]:
    ones = "null ein zwei drei vier funf sechs sieben acht neun".split()
    small = dict(zip(ones, range(10), strict=True))
    words: dict[str, float] = {k: float(v) for k, v in small.items()}
    words |= {w: 1.0 for w in ("eins", "eine", "einen", "einer", "einem", "eines")}
    words |= {"zwo": 2.0, "zehn": 10.0, "elf": 11.0, "zwolf": 12.0, "sechzehn": 16.0}
    words |= {"siebzehn": 17.0, "hundert": 100.0, "einhundert": 100.0, "tausend": 1000.0}
    for name in ("drei", "vier", "funf", "acht", "neun"):
        words[f"{name}zehn"] = small[name] + 10.0
    tens = {"zwanzig": 20, "dreisig": 30, "dreissig": 30, "vierzig": 40, "funfzig": 50}
    tens |= {"sechzig": 60, "siebzig": 70, "achtzig": 80, "neunzig": 90}
    for name, value in tens.items():
        words[name] = float(value)
        for one in ones[1:]:
            words[f"{one}und{name}"] = float(value + small[one])
    words |= {"anderthalb": 1.5, "eineinhalb": 1.5, "einundeinhalb": 1.5}
    for one in ones[2:]:
        words[f"{one}einhalb"] = small[one] + 0.5
        words[f"{one}undeinhalb"] = small[one] + 0.5
    return words


NUMBERS = _number_words()
# Längste zuerst, sonst fände "ein" schon in "einundzwanzig" ein Ende.
NUM = r"(?:\d+(?:[.,]\d+)?|(?:" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + r")(?![a-z]))"


def number(token: str) -> float:
    token = token.strip()
    if token[0].isdigit():
        return float(token.replace(",", "."))
    return NUMBERS[token]


def german(value: float, digits: int = 2) -> str:
    """12.5 -> "12,5", 3.0 -> "3"."""
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".") if digits else f"{value:.0f}"
    return "0" if text in ("-0", "") else text.replace(".", ",")


def join(parts: list[str], last: str = "und") -> str:
    if len(parts) < 2:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} {last} {parts[-1]}"


def count(n: int, one: str, many: str) -> str:
    return f"{one}" if n == 1 else f"{n} {many}"


# Anrede und Höflichkeit am Satzanfang, die nichts am Wunsch ändert.
_LEAD = re.compile(
    r"^(?:(?:hey|hallo|okay|ok|also|ahm?|ah|ach|und|jetzt|bitte|cat|so|ja|gut|dann|du|alexa|jarvis|nabu)\b[\s,.!]*)+"
)
_POLITE = re.compile(
    r"^(?:kannst|konntest|wurdest|kannste)\s+(?:du\s+)?(?:(?:mir|bitte|mal|uns|vielleicht|eben|kurz)\s+)*|"
    r"^sei (?:bitte )?so (?:nett|lieb|gut)(?:,| und)\s+"
)


def strip_lead(text: str) -> str:
    """Schneidet "Hey Cat, kannst du bitte" ab und Satzzeichen am Ende."""
    out = " ".join(text.split())
    for pattern in (_LEAD, _POLITE):
        if found := pattern.match(flat(out)):
            out = out[found.end() :]
    return out.rstrip(" .!?,;")


def tidy(text: str) -> str:
    """Rest eines Satzes nach dem Herausschneiden von Zeitangaben."""
    return " ".join(text.split()).strip(" ,.;:!?-\"'„“”»«")
