"""Sätze zum Kalender verstehen: was ansteht, was eingetragen werden soll, wann etwas ist.

Reine Textarbeit ohne Kalenderzugriff. Fragen gelten nur als verstanden, wenn jedes Wort bekannt
ist oder zu einem eingetragenen Termin gehört. Im Zweifel ist das Modell dran.
"""

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from cat.assistant import timeparse as tp
from cat.assistant.caldav import Event
from cat.assistant.calendar_edit import name_words
from cat.assistant.words import NUM, flat, join, number, tidy

OPEN_DAYS = 14  # so weit schaut "Was steht noch an?" ohne Zeitangabe
SPOKEN = 6  # mehr Termine am Stück merkt sich beim Zuhören niemand


def plain_calendar(text: str) -> str:
    """ "Familienkalender" heißt für die Satzmuster einfach "Kalender"."""
    return re.sub(r"(?i)\bfamilien-? ?kalender\b", "Kalender", text)


def _flat(text: str) -> str:
    return " ".join(
        re.sub(r"[,;:!?](?=\s|$)|(?<!\d)\.(?=\s|$)", " ", flat(plain_calendar(text))).split()
    )


# --- "Was steht noch an?" ---


@dataclass(frozen=True)
class Asked:
    first: date
    last: date
    label: str = ""  # "nächste Woche", leer bei einem einzelnen Tag
    nearest: int = 0  # nur die nächsten n Termine
    coming: bool = False  # Vergangenes von heute weglassen
    open: bool = False  # ohne Zeitangabe gefragt: steht bald nichts an, dann weiter vorne suchen
    who: str = ""  # nur Termine, in denen dieser Name steht
    sure: bool = True  # "Termin" oder "Kalender" kommt vor


_POLITE = re.compile(
    r"^(?:(?:kannst|konntest|wurdest) du |(?:sage?|verrate?|erzahle?) (?=mir|uns)|weist du |"
    r"ich (?:mochte|will|wurde gerne?) (?:gerne? )?wissen |(?:mir |uns |bitte |mal )*sagen )"
    r"(?:(?:mir|uns|bitte|mal|eigentlich|denn|kurz|sagen|nachschauen|nachsehen|schauen) )*"
)
# "Schau im Kalender, wann ... ist", "Guck mal im Kalender nach, ob ..."
_LOOK = re.compile(
    r"^(?:(?:kannst|konntest|wurdest) du )?(?:(?:schaue?|sieh|sehe|gucke?|suche?|finde?|prufe?|check|"
    r"(?:mir|uns|mal|bitte|doch|kurz|noch|eben|nach|im|in|den|dem|unserem|unseren|meinem|meinen|heraus|raus)) )*"
    r"(?:kalender )(?:(?:nach|bitte|mal|heraus|raus|schauen|nachschauen|gucken|nachsehen|und|sag|sage|mir) )*"
    r"(?=(?:wann|ob|was|welche|wie|um|an welchem)\b)"
)
_THING = r"(?:termine?n?|kalender|ereignis(?:se)?n?|veranstaltung(?:en)?|verabredung(?:en)?)"
_HAS_THING = re.compile(rf"\b{_THING}\b")
# Woran man die Frage erkennt, auch ohne "Termin" oder "Kalender".
_STANDS = re.compile(
    r"\b(?:steht|stehen|liegt)\b.*\ban\b|\ban(?:steht|stehen|liegt)\b|"
    r"\b(?:habe?|haben|habt)\b.*\b(?:vor|geplant)\b|\bgeplant\b|\bauf uns zu(?:kommt)?\b|"
    r"\bwas kommt (?:als nachstes|demnachst|bald)\b|^was ist als nachstes$"
)
_FREE = re.compile(r"^(?:bin|sind|habe?|haben) (?:ich|wir) .*\b(?:frei|zeit)$")
_OPENING = re.compile(
    rf"^(?:was|welche|wie ?viele|gibt|gibts|habe?|haben|hat|steht|stehen|liegt|ist|sind|bin|lies|lese|"
    rf"zeige?|sage?|nenne?|schau|schaue|guck|gucke|sieh|wann|mein|meine|unser|unsere|die nachsten|"
    rf"(?:alle |nachste )?{_THING})\b"
)
_KNOWN = frozenset(
    """was welche welcher welches wie viele wieviele gibt gibts es habe hab ich haben wir hat steht
    stehen liegt ist sind bin lies lese vor zeig zeige sag sage nenn nenne schau schaue guck gucke
    sieh nach mal mir uns bei an ansteht anstehen anliegt im in den dem die der das ein einen eine
    einem unserem meinem unseren meinen mein meine meiner unser unsere unserer kalender termin
    termine terminen kalendereintrag ereignis ereignisse veranstaltung veranstaltungen verabredung
    verabredungen noch so alles alle denn jetzt nun eigentlich etwas irgendwas irgendetwas nichts
    los geplant auf zu zukommt kommt als nachstes nachster nachste nachsten demnachst bald frei zeit
    eingetragen drin und fur von am schon wieder ganz generell insgesamt allgemein uberhaupt
    wichtiges besonderes anstehende anstehenden kommende kommenden bitte wann dran heutigen
    morgigen""".split()
)
_WHO = re.compile(
    r"\bhat (?P<a>[a-z]{3,})\b|\bbei (?:der |dem )?(?P<b>[a-z]{3,})\b|\btermine (?:von|fur) (?P<c>[a-z]{3,})\b"
)
_AHEAD = re.compile(
    rf"\b(?:(?:in|innerhalb|fur|wahrend) )?(?:der |den |die )?(?:nachsten?|nachster|kommenden?) "
    rf"(?:(?P<n>{NUM}|paar) )?(?P<u>tagen?|wochen|monaten?)\b"
)
_WEEK = re.compile(
    r"\b(?:in |fur )?(?:der |die )?(?P<w>diese[rns]?|nachste[rns]?|kommende[rns]?|ubernachste[rns]?) "
    r"(?P<u>wochenende|woche|monat|jahr)s?\b"
)
_WEEK_IN = re.compile(r"\b(?:in |fur )(?:der |die )woche\b")
_IN_MONTH = re.compile(rf"\b(?:im|fur|fur den) (?P<m>{'|'.join(tp.MONTHS)})\b(?! \d)")
_NEAREST = re.compile(rf"\bnachsten (?P<n>{NUM}) (?={_THING})")
_ONE = re.compile(rf"\bnachste[rns]? (?:{_THING}|kalendereintrag)\b|\bals nachstes\b")
_MANY = re.compile(r"\bnachsten (?:termine|ereignisse|veranstaltungen|verabredungen)\b")
_SOON = re.compile(r"\b(?:demnachst|bald|in nachster zeit|in der nachsten zeit)\b")
_UNTIL = re.compile(r"\bbis (?:zum )?(?=\d|\w+tag\b|mittwoch\b|sonnabend\b)")


def _month(first: date) -> date:
    """Der letzte Tag des Monats."""
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _period(plain: str, today: date) -> tuple[date, date, str, tuple[int, int]] | None:
    """(erster Tag, letzter Tag, Bezeichnung, Fundstelle) für Zeiträume statt einzelner Tage."""
    monday = today - timedelta(days=today.weekday())
    if found := _AHEAD.search(plain):
        unit, amount = found["u"][:3], found["n"]
        n = 0 if amount in (None, "paar") else int(number(amount))
        if unit == "tag":
            days = n or 7
        elif unit == "woc":
            days = 7 * (n or 3)
        else:
            days = 30 * (n or 3)
        if days > 366:
            return None
        name = {"tag": "Tagen", "woc": "Wochen", "mon": "Monaten"}[unit]
        some = f"{n} " if n > 1 else ""
        return today, today + timedelta(days=days), f"in den nächsten {some}{name}", found.span()
    if found := _WEEK.search(plain):
        word, unit = found["w"], found["u"]
        steps = 2 if word.startswith("uber") else 0 if word.startswith("diese") else 1
        if unit == "wochenende":
            # "nächstes Wochenende" meint unter der Woche das kommende.
            steps = max(0, steps - 1) if today.weekday() < 5 else steps
            first = monday + timedelta(days=5 + 7 * steps)
            return max(first, today), first + timedelta(days=1), "am Wochenende", found.span()
        if unit == "woche":
            first = monday + timedelta(days=7 * steps)
            label = ("diese Woche", "nächste Woche", "übernächste Woche")[steps]
            return max(first, today), first + timedelta(days=6), label, found.span()
        if unit == "monat":
            first = today.replace(day=1)
            for _ in range(steps):
                first = _month(first) + timedelta(days=1)
            label = f"im {tp.MONTH_NAMES[first.month - 1]}"
            return max(first, today), _month(first), label, found.span()
        year = today.year + steps
        label = "dieses Jahr" if steps == 0 else f"im Jahr {year}"
        return max(date(year, 1, 1), today), date(year, 12, 31), label, found.span()
    if found := _WEEK_IN.search(plain):
        return today, monday + timedelta(days=6), "diese Woche", found.span()
    if found := _IN_MONTH.search(plain):
        month = tp.MONTHS.index(found["m"]) + 1
        first = date(today.year + (month < today.month), month, 1)
        label = f"im {tp.MONTH_NAMES[month - 1]}"
        return max(first, today), _month(first), label, found.span()
    if found := re.search(r"\b(?:am |furs |fur das )?wochenende\b", plain):
        first = max(today, monday + timedelta(days=5))
        return first, monday + timedelta(days=6), "am Wochenende", found.span()
    return None


def asks_calendar(text: str, now: datetime) -> Asked | None:
    """ "Was steht noch an?", "Welche Termine haben wir nächste Woche?", "Bin ich morgen frei?" """
    plain = _flat(text)
    plain = _LOOK.sub("", _POLITE.sub("", plain))
    if not _OPENING.match(plain):
        return None
    thing, free = bool(_HAS_THING.search(plain)), bool(_FREE.match(plain))
    if not (thing or free or _STANDS.search(plain)):
        return None
    if re.match(
        rf"(?:was|wie viele?) (?:ist|sind|bedeutet) (?:(?:ein|eine|der|die|das) )?{_THING}$", plain
    ):
        return None  # "Was ist ein Kalender?"
    if re.search(
        r"\bwann (?!(?:ist|sind|habe|haben) (?:ich |wir )?(?:mein|unser|der|die|das) nachste)",
        plain,
    ):
        return None  # "Wann ist der Zahnarzttermin?" fragt nach einem bestimmten Termin
    today = now.date()
    rest, who = plain, ""
    if named := _WHO.search(plain):
        who = named["a"] or named["b"] or named["c"]
        rest = tp.cut(rest, [named.span(named.lastgroup or 0)])
        if who in _KNOWN or who in ("uns", "mir", "wer", "jemand"):
            who, rest = "", plain
    until = _UNTIL.search(rest)
    period = _period(rest, today)
    if period:
        rest = tp.cut(rest, [period[3]])
    many = _NEAREST.search(rest)
    if many:
        rest = tp.cut(rest, [many.span("n")])
    # "im Wohnzimmer an" und Uhrzeiten sind keine Kalenderfragen.
    when = tp.parse_when(rest, now)
    if when.repeat or when.hour is not None or when.delta is not None:
        return None
    words = re.findall(r"[a-z0-9]+", tp.cut(_SOON.sub(" ", rest), when.spans))
    if not set(words) - {"bis", "zum"} <= _KNOWN:
        return None
    if period:
        first, last, label, _ = period
        return Asked(first, last, label, coming=first == today, who=who, sure=thing)
    if when.day:
        if until:
            day = when.day.day
            label = f"bis zum {day}. {tp.MONTH_NAMES[when.day.month - 1]}"
            return Asked(today, when.day, label, coming=True, who=who, sure=thing)
        still = when.day == today and "noch" in words
        return Asked(when.day, when.day, coming=still, who=who, sure=thing)
    if free or when.part or until:
        return None
    ahead = today + timedelta(days=OPEN_DAYS)
    far = today + timedelta(days=365)
    if many:
        return Asked(today, far, nearest=max(1, int(number(many["n"]))), coming=True, who=who)
    if _MANY.search(rest):
        return Asked(today, far, nearest=3, coming=True, who=who)
    if _ONE.search(rest):
        return Asked(today, far, nearest=1, coming=True, who=who, sure=thing)
    label = "in den nächsten zwei Wochen"
    return Asked(today, ahead, label, coming=True, open=True, who=who, sure=thing)


def coming(events: list[Event], now: datetime) -> list[Event]:
    """Ohne das, was heute schon vorbei ist."""
    return [e for e in events if e.all_day or (e.end or e.start + timedelta(hours=1)) > now]


# --- "Trag morgen um 15 Uhr Friseur ein" ---


@dataclass(frozen=True)
class Wanted:
    title: str
    when: tp.When
    length: timedelta | None = None  # "von 14 bis 18 Uhr", "für zwei Stunden"
    last: date | None = None  # letzter Tag bei "vom 3. bis 10. August"


_VERB = (
    r"(?:trage?|schreibe?|setze?|fuge?|nimm|mache?|erstelle?|lege?|packe?|notiere?|vermerke?|"
    r"speichere?|plane?|merke?|tue?)"
)
_INF = (
    r"(?:(?:ein|auf|hinzu|hinein|rein|dazu)?(?:zu)?(?:tragen|schreiben|setzen|fugen|nehmen|legen|packen|"
    r"planen|tun)|anlegen|anzulegen|erstellen|machen|notieren|vermerken|speichern)"
)
_KIND = r"(?:termin|kalendereintrag|eintrag|ereignis|event|veranstaltung|verabredung)"
_INTO = r"(?:(?:in|zu|im|auf)(?:m)? ?(?:den |dem |meinen |meinem |unseren |unserem )?|zum )kalender"
_WISH = re.compile(
    r"^(?:(?:ich|wir) (?:mochten?|will|wollen|wurden? gerne?|hatten? gerne?)|"
    r"(?:kannst|konntest|wurdest) du)\s+"
)
# "Ich muss einen Termin beim Zahnarzt machen" ist ein Vorhaben, kein Eintrag.
_TODO = re.compile(r"^(?:ich|wir) (?:muss|mussen|brauchen?|sollten?)\b(?!.*eintragen$)")
_SMALL = r"(?:(?:mir|uns|dir|bitte|mal|noch|doch|gerne?|auch|jetzt)\s+)*"
_HEAD = re.compile(rf"^{_VERB}\s+{_SMALL}(?P<rest>.*)$")
_NOUN_HEAD = re.compile(
    rf"^(?:(?:ein(?:en)? )?neue[rsn]? {_KIND}|{_KIND}(?= (?:eintragen|am|um|heute|morgen|ubermorgen|"
    rf"nachste|fur|in|vom|von|erstellen|anlegen|hinzufugen)\b|:))\b[\s:,]*(?P<rest>.*)$"
)
_BACK = re.compile(
    rf"[\s,.;:]+(?:und\s+)?(?:bitte\s+)?{_VERB}\s+(?:(?:mir|uns|dir|bitte|mal|das|den|es|ihn|sie|doch|auch)\s+)*"
    rf"(?P<into>{_INTO})?\s*(?P<ein>ein)?$"
)
_MARK = re.compile(
    rf"\bkalender\b|\b(?:neue[rsn]?|einen|ein|den|eine|das)\s+(?:neue[rsn]?\s+)?{_KIND}\b"
)
_NOT_MINE = re.compile(
    r"\b(?:\w*liste|wecker|timer|erinnerung|erinnere|notiz|aufgabe|licht|lampe|rollo\w*|rolll?aden|"
    r"musik|radio|playlist|szenario|routine|befehl)\b"
)
_NOISE = re.compile(
    rf"\b{_INTO}\b|\b(?:(?:einen|ein|eine|den|das|neue[rsn]?) )*{_KIND}\b"
    r"(?=\s*(?:fur|namens|mit dem|mit der|:|,|$|beim?|zum|zur|in|im|am|um|an|auf|der|die|den|\w))"
    r"(?: (?:namens|mit dem (?:titel|namen)|mit der bezeichnung))?|"
    r"\bmit dem (?:titel|namen)\b|\bnamens\b"
)
_TAIL = re.compile(rf"(?:^|[\s,]+)(?:ein|an|hinzu|auf|rein|dazu|{_INF})$")
_JOINT = re.compile(
    r"^(?:ein|an|auf|hinzu)\s*(?:[:,]\s*|(?=dass\b))|^(?:dass|dir|mir|was|etwas)\b\s*|^[\s,.:;-]+"
)
_ARTICLE = re.compile(
    r"^(?:(?:fur|an|beim?|zum|zur|vom|den|die|das|der|dem|einen|eine|ein|ins?)\b\s*)+(?=\w)"
)
_CLAUSE = (
    (re.compile(r"^(?:ist|sind|war|findet|gibt es|steht|habe ich|haben wir)\s+(?P<x>.+?)(?:\s+(?:statt|an))?$"), r"\g<x>"),
    (re.compile(r"^(?P<v>kommt|kommen|fahrt|geht|hat|besucht)\s+(?P<x>(?:(?:die|der|das|meine?|unsere?)\s+)?[\w-]+)(?P<y>.*)$"), r"\g<x> \g<v>\g<y>"),
    (re.compile(r"^(?:ich|wir)\s+(?:habe|haben|muss|mussen|gehen?|bin|sind)\s+(?P<x>.+)$"), r"\g<x>"),
    (re.compile(r"^(?:muss ich|mussen wir|gehe ich|gehen wir|bin ich|sind wir)\s+(?P<x>.+)$"), r"\g<x>"),
    (re.compile(r"^(?P<x>.+?)\s+(?:ist|findet statt)$"), r"\g<x>"),
)  # fmt: skip
_HOUR = rf"(?:\d{{1,2}}(?:[:.]\d\d)?|halb {NUM}|viertel (?:vor|nach) {NUM}|{NUM})"
_FROM_TO = re.compile(
    rf"\b(?:von|zwischen) (?P<a>{_HOUR})(?: uhr(?: (?P<am>[0-5]\d))?)? ?(?:bis|und|-) ?"
    rf"(?P<b>{_HOUR})(?: uhr(?: (?P<bm>[0-5]\d)\b)?)?(?! ?(?:\.|{'|'.join(tp.MONTHS)}|tage|wochen))"
)
_FOR = re.compile(r"\b(?:fur |dauer )(?=\S)")
_LONG = re.compile(r"\s+lang\b")
_DAYS_TO = re.compile(
    r"\b(?:vom|von|ab)(?: dem)? (?P<a>[\w.]+(?: [a-z]+)?) bis (?:zum |zu |einschlieslich )*(?=\S)"
)


def _title(text: str) -> str:
    """Der Rest eines Satzes als Titel: ohne Füllwörter, Artikel und Anhängsel des Verbs."""
    left = tp.cut(text, [m.span() for m in _NOISE.finditer(flat(text))])
    left = " ".join(left.split())
    for _ in range(4):
        before = left
        for pattern in (_TAIL, _JOINT):
            if found := pattern.search(flat(left)):
                left = left[: found.start()] + left[found.end() :]
        left = tidy(left)
        if left == before:
            break
    for pattern, new in _CLAUSE:
        if found := pattern.match(flat(left)):
            group = {k: left[slice(*found.span(k))] for k in found.groupdict()}
            left = re.sub(r"\\g<(\w)>", lambda m, g=group: g[m[1]], new)
            break
    if found := _ARTICLE.match(flat(left)):
        left = left[found.end() :]
    left = tidy(left)
    if re.match(r"mit\s", flat(left)):
        left = f"Termin {left}"
    return left[:1].upper() + left[1:]


def _clock(token: str, minute: str | None) -> tuple[int, int] | None:
    token = token.replace(".", ":")
    text = f"um {token}" if ":" in token else f"um {token} uhr"
    when = tp.parse_when(f"{text} {minute}" if minute else text, _ANY)
    return None if when.hour is None else (when.hour, when.minute)


_ANY = datetime(2026, 1, 1, 0, 1).astimezone()


def _days(text: str, now: datetime) -> tuple[date, date, tuple[int, int]] | None:
    """ "vom 3. bis 10. August", "von Montag bis Freitag": (erster, letzter Tag, Fundstelle)."""
    for found in _DAYS_TO.finditer(text):
        tail = tp.parse_when("am " + text[found.end() :], now)
        if tail.day is None or not tail.spans or tail.spans[0][0] > 3:
            continue
        last, start = tail.day, found["a"]
        first = tp.parse_when(f"am {start}", now).day
        if first is None:
            start = start if start.endswith(".") or not start.isdigit() else f"{start}."
            first = tp.parse_when(f"am {start} {tp.MONTHS[last.month - 1]}", now).day
        if first is None:
            continue
        if last < first:
            last += timedelta(days=7)
        if first <= last <= first + timedelta(days=120):
            return first, last, (found.start(), found.end() + tail.spans[0][1] - 3)
    return None


def _time(text: str, now: datetime) -> tuple[tp.When, timedelta | None, date | None]:
    """Zeitpunkt, Dauer und letzter Tag. Die Fundstellen stehen alle in `when.spans`."""
    spans: list[tuple[int, int]] = []
    rest = text
    length: timedelta | None = None
    begin: tuple[int, int] | None = None

    def take(span: tuple[int, int]) -> None:
        nonlocal rest
        spans.append(span)
        rest = rest[: span[0]] + "\x00" * (span[1] - span[0]) + rest[span[1] :]

    days = _days(rest, now)
    if days:
        take(days[2])
    if (found := _FROM_TO.search(rest)) and (
        "uhr" in found.group() or ":" in found.group() or not days
    ):
        begin, finish = _clock(found["a"], found["am"]), _clock(found["b"], found["bm"])
        if begin and finish:
            minutes = (finish[0] - begin[0]) * 60 + finish[1] - begin[1]
            length = timedelta(minutes=minutes % (1440 if max(begin[0], finish[0]) > 12 else 720))
            take(found.span())
    if length is None:
        for lead in _FOR.finditer(rest):
            taken = tp.find_duration(rest[lead.end() :])
            if taken and taken[1][0] == 0 and taken[0] < 86400:
                length = timedelta(seconds=taken[0])
                take((lead.start(), lead.end() + taken[1][1]))
                break
    when = tp.parse_when(rest, now)
    if begin and length:
        when.hour, when.minute = begin
        when.exact = begin[0] > 12
        if when.part:
            when.hour, when.exact = tp.with_part(begin[0], when.part), True
        elif begin[0] + length.total_seconds() / 3600 > 12 and begin[0] >= 8:
            when.exact = True  # "von 8 bis 14 Uhr" ist vormittags
    if days:
        when.day, when.repeat = days[0], ()
    when.spans += spans
    return when, length, days[1] if days and days[1] > days[0] else None


def read_event(text: str, now: datetime) -> Wanted:
    """Titel und Zeit aus einem Satzrest, auch aus der Antwort auf "Wie heißt der Termin?"."""
    if ending := _TAIL.search(flat(text)):  # sonst wäre "um 15 Uhr ein" eine Minute nach drei
        text = text[: ending.start()]
    when, length, last = _time(flat(text), now)
    if when.hour in range(1, 7) and not (when.exact or when.part or when.repeat):
        # "Friseur um drei" ist nachmittags. "Um drei Uhr früh" sagt man dazu.
        when.hour, when.exact = when.hour + 12, True
    return Wanted(_title(tp.cut(text, when.spans)), when, length, last)


def wants_event(text: str, now: datetime) -> Wanted | None:
    """ "Trag morgen um 15 Uhr Zahnarzt in den Kalender ein", "Am Samstag kommt Oma, trag das ein"."""
    text = " ".join(plain_calendar(text).split())
    plain = flat(text)
    wish = _WISH.match(plain)
    if wish:
        text, plain = text[wish.end() :], plain[wish.end() :]
        if lead := re.match(_SMALL, plain):
            text, plain = text[lead.end() :], plain[lead.end() :]
    if _NOT_MINE.search(plain) or _TODO.match(plain):
        return None
    marked = bool(_MARK.search(plain))
    dated = bool((when := tp.parse_when(plain, now)).day or when.repeat)
    dated = dated or (when.hour is not None and plain.startswith("trag"))
    if found := _BACK.search(plain):  # Aussage, dann "trag das ein"
        if (found["into"] or found["ein"]) and dated and found.start():
            return read_event(text[: found.start()], now)
    if (found := _HEAD.match(plain)) and not re.match(r"dir,? dass\b|dass\b", found["rest"]):
        filed = bool(re.search(r"\b(?:ein|hinzu)$|^\w+ ein,? dass\b", plain)) and plain[:2] in (
            "tr",
            "pl",
            "fu",
        )
        remember = re.match(r"(?:merke?|notiere?|speichere?|schreibe?)\b", plain)
        if marked or (filed and dated) or (remember and marked):
            return read_event(text[found.start("rest") :], now)
        return None
    if found := _NOUN_HEAD.match(plain):
        return read_event(text[found.start("rest") :], now)
    if ended := re.search(rf"\s{_INF}$", plain):
        filing = re.search(r"(?:eintragen|einzutragen|hinzufugen|einplanen)$", plain)
        if marked or (filing and dated):
            return read_event(text[: ended.end()], now)
        return None
    if re.search(rf"\s{_INTO}$", plain) and dated and not _OPENING.match(plain):
        return read_event(text, now)
    return None


# --- "Wann ist der Elternabend?" ---


@dataclass(frozen=True)
class Which:
    words: list[str]
    past: bool = False  # "Wann war ...?"
    count: bool = False  # "Wie viele Tage noch bis ...?"
    day: date | None = None  # "Ist der Zahnarzt morgen?"
    sure: bool = False  # es geht klar um einen eigenen Termin


_WHEN = r"(?:wann|an welchem (?:wochen)?tag|(?:um )?wie ?viel uhr|um welche uhrzeit|zu welcher uhrzeit|welchen tag)"
_WHO_HAS = r"(?:habe?|haben|hat|muss|mussen|soll|sollen|geh|gehe|gehen|fahre?n?|treffen?)"
_WHEN_IS = re.compile(
    rf"^{_WHEN} (?P<v>ist|sind|war|waren|steht|stehen|kommt|kommen|findet|finden|beginnt|beginnen|"
    rf"startet|fangt|fangen|geht|{_WHO_HAS} [a-z]+|[a-z]+en wir|[a-z]+ ich) (?P<x>.+)$"
)
_WHEN_LAST = re.compile(
    rf"^{_WHEN} (?:ich |wir )?(?P<x>.+?) (?P<v>ist|sind|war|steht|kommt|stattfindet|beginnt|anfangt|"
    r"losgeht|startet|habe|haben|hat|muss|mussen)$"
)
_WHEN_WE = re.compile(rf"^{_WHEN} (?:ich|wir) (?P<x>.+)$")  # "wann wir im Brandl essen"
_WHETHER = re.compile(
    r"^ob (?P<x>.+?) (?:im kalender )?(?:(?:drin|drinnen|eingetragen) ?)?(?:steht|ist|stehen|sind)$"
)
_COUNT = re.compile(
    r"^wie ?(?:viele?|lange?)(?: (?:tage|wochen|zeit))?(?: (?:sind|ist|dauert))?(?: es)?"
    r"(?: (?:noch|denn))*(?: hin)? bis (?:zu[mr]? )?(?P<x>.+?)(?: (?:sind|ist))?$"
)
_STANDS_IN = re.compile(r"^(?:steht|ist) (?P<x>.+?) (?:im kalender|eingetragen)(?: eingetragen)?$")
_IS_ON = re.compile(r"^(?:ist|sind|habe? ich|haben wir) (?P<x>.+)$")
_END = re.compile(
    r"\s+(?:statt|an|los|dran|wieder|zu besuch|vorbei|eigentlich|denn|genau|noch ?mal)$"
)
_ASIDE = frozenset(
    """nachste nachsten nachster nachstes nachst mal wieder genau nochmal nochmals letzte letzten
    letzter denn dann schon ich wir es gleich ubrigens besuch kommt dran da hin jetzt so gerade den
    als eingetragen findet geht tag""".split()
)
_FACT = re.compile(
    r"\b(?:geboren|gestorben|gefallen|gegrundet|erschienen|entstanden|gebaut|erfunden|gesunken|"
    r"(?:an|aus)gegangen|gekommen|gelaufen|passiert)$"
)
# Danach fragt man nur, wenn man einen eigenen Termin meint.
_OWN = re.compile(
    r"^(?:der|die|das|mein\w*|unser\w*|den|zum|zur|beim) (?:\w+ )?(?:elternabend|elternsprechtag|"
    r"zahnarzt|\w*arzt|\w*arztin|friseur|umzug|impfung|physiotherapie|zahnreinigung|chorprobe|"
    r"klassenfahrt|einschulung|tuv|besprechung|vorsorge\w*)$"
)


def asks_when(text: str, now: datetime) -> Which | None:
    """Die Wörter des Titels für "Wann ist der Zahnarzt?" und alles, was dasselbe fragt."""
    whole = _flat(text)
    plain = _LOOK.sub("", _POLITE.sub("", whole))
    plain = (
        re.sub(r" (?:laut|im|in unserem|in meinem) kalender(?= |$)", "", plain)
        if (re.match(rf"{_WHEN}\b", plain))
        else plain
    )
    past = count = False
    day: date | None = None
    if found := _WHEN_IS.match(plain) or _WHEN_LAST.match(plain):
        past = found["v"].startswith("war")
    elif found := _COUNT.match(plain):
        count = True
    elif found := (_STANDS_IN.match(plain) or _WHETHER.match(plain) or _WHEN_WE.match(plain)):
        pass
    elif found := _IS_ON.match(plain):
        day = tp.parse_when(found["x"], now).day
        if day is None:
            return None
    else:
        return None
    what = found["x"]
    if _FACT.search(what):
        return None
    for _ in range(3):
        what = _END.sub("", what)
    when = tp.parse_when(what, now)
    if when.hour is not None or when.repeat:
        return None
    words = [w for w in name_words(tp.cut(what, when.spans)) if w not in _ASIDE]
    if not words:
        return None
    own = bool(_HAS_THING.search(whole) or re.search(r"[a-z]{3}termin\b", whole))
    sure = day is None and (own or bool(_OWN.match(" ".join(what.split()))))
    return Which(words, past, count, day, sure)


def _alike(word: str, title: str) -> bool:
    """ "fussballturnier" passt zu "Turnier Fußball", "zahnarztin" zu "Zahnarzt"."""
    if word in title:
        return True
    parts = [t for t in re.findall(r"[a-z0-9]+", title) if len(t) >= 4]
    left = word
    for part in sorted(parts, key=len, reverse=True):
        left = left.replace(part, "", 1)
    if len(left) <= 2 and left != word:
        return True
    stem = re.sub(r"(?:innen|in|en|er|es|e|n|s)$", "", word)
    return len(stem) >= 4 and any(re.sub(r"(?:en|er|es|e|n|s)$", "", p) == stem for p in parts)


# Sagen, was für ein Termin es ist, aber nicht welcher. Im Kalender steht oft nur "Brandl".
_KINDS = frozenset(
    """essen abendessen mittagessen fruhstuck kaffee treffen feier fest party besuch abend ausflug
    fahrt reise reservierung verabredung veranstaltung geburtstagsfeier weihnachtsfeier""".split()
)
_SOUNDS = (
    ("ph", "f"), ("tsch", "8"), ("sch", "8"), ("ch", "4"), ("ck", "4"), ("qu", "43"), ("x", "48"),
    ("th", "2"), ("dt", "2"), ("h", ""), ("[aeiouyj]", "0"), ("[bp]", "1"), ("[dt]", "2"),
    ("[fvw]", "3"), ("[gkc]", "4"), ("l", "5"), ("[mn]", "6"), ("r", "7"), ("[sz]", "8"),
)  # fmt: skip


def _sound(word: str) -> str:
    """Ziffern für den Klang, angelehnt an die Kölner Phonetik: Brandl, Brandel und Prandtl sind
    gleich, Vokale zählen nur am Anfang."""
    for letters, code in _SOUNDS:
        word = re.sub(letters, code, word)
    word = re.sub(r"(.)\1+", r"\1", word)
    return word[:1] + word[1:].replace("0", "")


def _sounds_like(word: str, text: str) -> bool:
    """Die Spracherkennung verhört Namen: "Brannel" für "Brandl"."""
    if len(word) < 5:
        return False
    mine = _sound(word)
    for other in re.findall(r"[a-z0-9]{5,}", text):
        theirs = _sound(other)
        if mine == theirs and len(mine) >= 3:
            return True
        near = SequenceMatcher(None, word, other).ratio() >= 0.7
        if near and mine[:1] == theirs[:1] and SequenceMatcher(None, mine, theirs).ratio() >= 0.8:
            return True
    return False


def _searched(text: str) -> str:
    return re.sub(r"['’`´]", "", flat(text))


def about(events: list[Event], words: list[str]) -> list[Event]:
    """Die Termine, um die es geht. Erst wörtlich im Titel, dann ähnliche Wörter, Ort und
    Beschreibung, dann ähnlicher Klang. "Essen im Brandl" findet zuletzt auch "Brandl"."""
    names = [w for w in words if w not in _KINDS]
    for wanted in (words, names) if names and names != words else (words,):
        for fits, everywhere in (
            (str.__contains__, False),
            (lambda text, word: _alike(word, text), False),
            (lambda text, word: _alike(word, text), True),
            (lambda text, word: _alike(word, text) or _sounds_like(word, text), True),
        ):
            hits = []
            for event in events:
                text = _searched(f"{event.title} {event.note}" if everywhere else event.title)
                if all(fits(text, w) for w in wanted):
                    hits.append(event)
            if hits:
                return hits
    return []


def maybe(events: list[Event], words: list[str]) -> list[Event]:
    """Von "Essen im Brandl" passt nur "Essen": keine Antwort, aber eine Rückfrage wert."""
    kinds = [w for w in words if w in _KINDS]
    return [e for e in events if any(w in _searched(e.title) for w in kinds)]


# --- Antworten ---


def say_event(event: Event, now: datetime) -> str:
    """ "Zahnarzt am Freitag um 10 Uhr" """
    day = event.start.date()
    when = tp.say_day(day, now.date()) if event.all_day else tp.say_moment(event.start, now)
    return f"{event.title} {when}"


def _with_place(event: Event, words: list[str]) -> Event:
    """ "Essen (Gasthof Brandl)", wenn der gefragte Name nur im Ort steht."""
    title, place = _searched(event.title), _searched(event.place)
    missing = [w for w in words if not _alike(w, title)]
    if event.place and any(_alike(w, place) or _sounds_like(w, place) for w in missing):
        return replace(event, title=f"{event.title}, {event.place},")
    return event


def say_when(events: list[Event], which: Which, now: datetime) -> str:
    """Antwort auf "Wann ist ...?". `events` sind die passenden, der nächste zuerst."""
    events = [_with_place(e, which.words) for e in events]
    first = events[0]
    if which.count:
        days = (first.start.date() - now.date()).days
        if days > 0:
            left = "ist es noch ein Tag" if days == 1 else f"sind es noch {days} Tage"
            return f"Bis dahin {left}: {say_event(first, now)}."
    if which.day is not None:
        yes = any(e.start.date() == which.day for e in events)
        hit = next((e for e in events if e.start.date() == which.day), first)
        return f"{'Ja' if yes else 'Nein'}, {say_event(hit, now)}."
    rows: dict[str, Event] = {}
    for event in events:  # von jedem Titel der nächste: "Zahnarzt Mia" und "Zahnarzt Papa"
        rows.setdefault(event.title, event)
    return f"{join([say_event(e, now) for e in list(rows.values())[:3]])}."


def say_added(
    title: str, start: datetime, all_day: bool, end: datetime | None, now: datetime
) -> str:
    """ "Okay, eingetragen: Grillen morgen von 14 Uhr bis 18 Uhr." """
    today = now.date()
    if all_day and end:
        when = say_days(start.date(), end.date(), today)
    elif all_day:
        when = tp.say_day(start.date(), today)
    elif end:
        when = f"{tp.say_day(start.date(), today)} von {tp.say_time(start)} bis {tp.say_time(end)}"
    else:
        when = tp.say_moment(start, now)
    return f"Okay, eingetragen: {title} {when}."


def say_days(first: date, last: date, today: date) -> str:
    """ "von morgen bis Freitag" """

    def name(day: date) -> str:
        said = tp.say_day(day, today).removeprefix("am ")
        return said.replace(", dem ", ", den ")

    return f"von {name(first).replace(', den ', ', dem ')} bis {name(last)}"


def say_events(events: list[Event], asked: Asked, now: datetime) -> str:
    today, first, last = now.date(), asked.first, asked.last
    one_day = first == last
    if asked.nearest == 1:
        if not events:
            return "Im nächsten Jahr steht nichts im Kalender."
        event = events[0]
        day = max(event.start.date(), today)
        clock = "" if event.all_day or event.start.date() < today else _clock_of(event)
        return f"Dein nächster Termin ist {tp.say_day(day, today)}{clock}: {event.title}."
    span = tp.say_day(first, today) if one_day else asked.label
    if asked.nearest:
        span = "als Nächstes"
        more_of, events = 0, events[: asked.nearest]
    else:
        more_of, events = max(0, len(events) - SPOKEN), events[:SPOKEN]
    head = f"{span[0].upper()}{span[1:]}"
    if not events:
        still = "nichts mehr" if asked.coming and one_day else "nichts"
        return f"{head} steht {still} im Kalender."
    rows, before = [], ""
    for event in events:
        day_name = "" if one_day else tp.say_day(max(event.start.date(), first), today)
        shown = "" if day_name == before else f"{day_name} "
        before = day_name
        running = event.start.date() < first
        clock = "ganztägig" if event.all_day or running else f"um {tp.say_time(event.start)}"
        # "am Mittwoch Oma": Ganztägig sagt man nur dazu, wenn sonst gar keine Zeit genannt wäre.
        rows.append(
            " ".join(
                f"{shown}{'' if shown and clock == 'ganztägig' else clock} {event.title}".split()
            )
        )
    more = f". Danach noch {more_of} weitere" if more_of else ""
    return f"{head} steht an: {'; '.join(rows)}{more}."


def _clock_of(event: Event) -> str:
    return f" um {tp.say_time(event.start)}"
