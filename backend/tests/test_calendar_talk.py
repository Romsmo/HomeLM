"""Kalendersätze: Was wird verstanden, was geht den Kalender nichts an?"""

from datetime import date, datetime, timedelta

import pytest

from cat.assistant import calendar_talk as talk
from cat.assistant.caldav import Event
from tests.test_assistant import NOW, House, house, settings  # noqa: F401
from tests.test_calendar_openhab import OpenHab, ics, oh  # noqa: F401

TODAY = NOW.date()  # Mittwoch, 23.12.2026, 14 Uhr


@pytest.mark.parametrize(
    "text",
    """Was steht noch an?|Was steht an?|Was steht denn so an|Was steht bei uns noch an|Was liegt an?
    |Was haben wir noch vor?|Haben wir noch was vor?|Steht noch was an?|Was kommt auf uns zu?
    |Gibt es noch Termine?|Welche Termine stehen an?|Was steht im Kalender?|Was gibt es im Kalender?
    |Schau mal in den Kalender|sagen, was noch ansteht|Sag mir, was ansteht|Weißt du, was ansteht?
    |Was ist noch geplant?|Welche Ereignisse stehen an?|Was steht im Familienkalender?""".split(
        "|"
    ),
)
def test_open_question_looks_two_weeks_ahead(text: str) -> None:
    asked = talk.asks_calendar(text, NOW)
    assert asked and asked.open and asked.coming
    assert (asked.first, asked.last) == (TODAY, TODAY + timedelta(days=14))


@pytest.mark.parametrize(
    ("text", "first", "last"),
    [
        ("Was steht diese Woche noch an?", TODAY, date(2026, 12, 27)),
        ("Was steht nächste Woche an?", date(2026, 12, 28), date(2027, 1, 3)),
        ("Was steht übernächste Woche an?", date(2027, 1, 4), date(2027, 1, 10)),
        ("Was steht am Wochenende an?", date(2026, 12, 26), date(2026, 12, 27)),
        ("Was steht nächsten Monat an?", date(2027, 1, 1), date(2027, 1, 31)),
        ("Was haben wir im Februar vor?", date(2027, 2, 1), date(2027, 2, 28)),
        ("Was steht dieses Jahr noch an?", TODAY, date(2026, 12, 31)),
        ("Was steht in den nächsten drei Wochen an?", TODAY, date(2027, 1, 13)),
        ("Was steht am 12. Januar an?", date(2027, 1, 12), date(2027, 1, 12)),
        ("Was steht bis Mittwoch an?", TODAY, date(2026, 12, 30)),
        ("Bin ich morgen frei?", date(2026, 12, 24), date(2026, 12, 24)),
        ("Haben wir am Samstag was vor?", date(2026, 12, 26), date(2026, 12, 26)),
    ],
)
def test_period(text: str, first: date, last: date) -> None:
    asked = talk.asks_calendar(text, NOW)
    assert asked and (asked.first, asked.last) == (first, last)


@pytest.mark.parametrize(
    "text",
    """Was ist noch an?|Was ist im Wohnzimmer an?|Ist die Heizung morgen an?|Was ist ein Kalender?
    |Haben wir noch Milch?|Was steht auf der Einkaufsliste?|Was liegt auf dem Tisch?|Habe ich Zeit?
    |Was ist los mit dir?|Wann ist der Zahnarzttermin?|Wie viele Tage hat ein Jahr?
    |Was hat Ronaldo gewonnen?|Haben wir heute Regen?""".split("|"),
)
def test_not_a_calendar_question(text: str) -> None:
    assert talk.asks_calendar(text.strip(), NOW) is None


@pytest.mark.parametrize(
    ("text", "title", "day", "hour"),
    [
        ("Trag Friseur morgen um 15 Uhr ein", "Friseur", 24, 15),  # nicht 15:01
        ("Füge am Montag um 18 Uhr Chorprobe hinzu", "Chorprobe", 28, 18),
        ("Füge ein Ereignis hinzu: Konzert am 30.12. um 20 Uhr", "Konzert", 30, 20),
        ("Neuer Termin: Zahnreinigung am 29. Dezember um 10 Uhr", "Zahnreinigung", 29, 10),
        ("Neuer Termin morgen um drei Friseur", "Friseur", 24, 15),  # nachmittags
        ("Neuer Termin morgen um drei Uhr früh Taxi", "Taxi", 24, 3),
        ("Erstelle einen Termin für morgen um 14 Uhr mit dem Namen Reifen", "Reifen", 24, 14),
        ("Leg einen Termin für Montag um 8 Uhr an: Handwerker", "Handwerker", 28, 8),
        ("Ich habe morgen um 9 Uhr Physiotherapie, trag das ein", "Physiotherapie", 24, 9),
        ("Am Samstag kommt Oma, trag das bitte in den Kalender ein", "Oma kommt", 26, None),
        ("Trag ein, dass am Samstag Oma kommt", "Oma kommt", 26, None),
        ("Schwimmen am Montag um 17 Uhr in den Kalender eintragen", "Schwimmen", 28, 17),
        ("Merk dir den Termin Freitag 15 Uhr Friseur", "Friseur", 25, 15),
        ("Plane am Samstag um 14 Uhr Grillen ein", "Grillen", 26, 14),
        ("Trag am 30. Dezember den Geburtstag von Mia ein", "Geburtstag von Mia", 30, None),
        ("Mach am Sonntag einen Termin mit Oma", "Termin mit Oma", 27, None),
        ("Trag heute Kuchen backen ein", "Kuchen backen", 23, None),
    ],
)
def test_wanted(text: str, title: str, day: int, hour: int | None) -> None:
    event = talk.wants_event(text, NOW)
    assert event and event.when.day
    assert (event.title, event.when.day.day, event.when.hour) == (title, day, hour)


@pytest.mark.parametrize(
    "text",
    """Setz Milch auf die Einkaufsliste|Füge Milch hinzu|Trag Butter ein|Plane eine Reise nach Rom
    |Merk dir, dass Mia am 24. März Geburtstag hat|Ich muss einen Termin beim Zahnarzt machen
    |Mach am Freitag um 10 Uhr das Licht an|Erinnere mich morgen um 10 an den Zahnarzt
    |Schreib dir auf, dass ich Pizza mag|Mach am Montag um 7 die Rollos hoch|Mach das Radio an
    |Füge morgen Butter zur Einkaufsliste hinzu|Stell einen Wecker für morgen um 7""".split("|"),
)
def test_not_an_entry(text: str) -> None:
    assert talk.wants_event(text.strip(), NOW) is None


@pytest.mark.parametrize(
    ("text", "answer", "stored"),
    [
        (
            "Trag am Samstag von 14 bis 18 Uhr Grillen in den Kalender ein",
            "Okay, eingetragen: Grillen am Samstag von 14 Uhr bis 18 Uhr.",
            ("DTSTART:20261226T130000Z", "DTEND:20261226T170000Z"),
        ),
        (
            "Trag am Samstag von drei bis fünf Turnen ein",
            "Okay, eingetragen: Turnen am Samstag von 15 Uhr bis 17 Uhr.",
            ("DTSTART:20261226T140000Z", "DTEND:20261226T160000Z"),
        ),
        (
            "Trag am Montag um 9 Uhr für zwei Stunden Werkstatt ein",
            "Okay, eingetragen: Werkstatt am Montag von 9 Uhr bis 11 Uhr.",
            ("DTSTART:20261228T080000Z", "DTEND:20261228T100000Z"),
        ),
        (
            "Trag vom 3. bis 10. August Urlaub in den Kalender ein",
            "Okay, eingetragen: Urlaub von Dienstag, dem 3. August bis Dienstag, den 10. August.",
            ("DTSTART;VALUE=DATE:20270803", "DTEND;VALUE=DATE:20270811"),
        ),
        (
            "Trag heute Oma in den Kalender ein",
            "Okay, eingetragen: Oma heute.",
            ("DTSTART;VALUE=DATE:20261223", "DTEND;VALUE=DATE:20261224"),
        ),
    ],
)
async def test_length_and_days(
    house: House,  # noqa: F811
    oh: OpenHab,  # noqa: F811
    text: str,
    answer: str,
    stored: tuple[str, str],
) -> None:
    assert await house.say(text) == answer
    assert oh.asked[-1][0] == "PUT" and all(part in oh.asked[-1][3] for part in stored)


async def test_asks_for_what_is_missing(house: House, oh: OpenHab) -> None:  # noqa: F811
    assert await house.say("Füge einen Termin hinzu") == "Wie heißt der Termin?"
    assert await house.say("Elternabend") == "Wann ist der Termin?"
    assert await house.say("am Montag um 19 Uhr") == (
        "Okay, eingetragen: Elternabend am Montag um 19 Uhr."
    )
    assert await house.say("Trag einen Termin ein") == "Wie heißt der Termin?"
    assert await house.say("Friseur morgen um drei") == (
        "Okay, eingetragen: Friseur morgen um 15 Uhr."
    )
    assert len([a for a in oh.asked if a[0] == "PUT"]) == 2


async def test_what_is_coming(house: House, oh: OpenHab) -> None:  # noqa: F811
    assert await house.say("Was steht noch an?") == (
        "In den nächsten zwei Wochen steht an: morgen um 10 Uhr Zahnarzt; am Montag um 18 Uhr "
        "Sport; am Mittwoch, dem 30. Dezember Oma."
    )
    assert await house.say("Was steht als nächstes an?") == (
        "Dein nächster Termin ist morgen um 10 Uhr: Zahnarzt."
    )
    oh.files = {
        "x.ics": ics("Umzug", ";VALUE=DATE:20270301", ";VALUE=DATE:20270302"),
        "y.ics": ics("Frühstück", ":20261223T070000Z", ":20261223T080000Z"),  # schon vorbei
    }
    assert await house.say("Was steht noch an?") == (
        "In den nächsten zwei Wochen steht nichts an. Danach kommt Umzug am Montag, dem 1. März."
    )
    oh.files = {}
    assert "steht nichts im Kalender" in str(await house.say("Was steht noch an?"))


async def test_when_is_one_event(house: House, oh: OpenHab) -> None:  # noqa: F811
    oh.files["t.ics"] = ics("Turnier Fußball", ":20270112T170000Z", ":20270112T180000Z")
    oh.files["alt.ics"] = ics("Impfung", ":20261110T090000Z", ":20261110T093000Z")
    dentist = "Zahnarzt morgen um 10 Uhr."
    for text in (
        "Wann ist der Zahnarzt?",
        "Wann ist nochmal der Zahnarzttermin?",
        "Wann haben wir den Termin beim Zahnarzt?",
        "Wann muss ich zum Zahnarzt?",
        "Um wie viel Uhr ist der Zahnarzt?",
        "Kannst du mir sagen, wann der Zahnarzt ist?",
        "Weißt du, wann der Zahnarzt ist?",
        "Steht der Zahnarzt im Kalender?",
    ):
        assert await house.say(text) == dentist, text
    game = "Turnier Fußball am Dienstag, dem 12. Januar um 18 Uhr."
    assert await house.say("Wann findet das Fußballturnier statt?") == game
    assert await house.say("Wann kommt Oma zu Besuch?") == "Oma am Mittwoch, dem 30. Dezember."
    assert await house.say("Ist der Zahnarzt morgen?") == f"Ja, {dentist}"
    assert (
        await house.say("Wann war die Impfung?")
        == "Impfung am Dienstag, dem 10. November um 10 Uhr."
    )
    assert await house.say("Wie lange ist es noch bis zum Fußballturnier?") == (
        f"Bis dahin sind es noch 20 Tage: {game}"
    )
    assert await house.say("Wann ist der Termin bei Schmidt?") == "Dazu steht nichts im Kalender."
    assert await house.say("Wann ist der Elternabend?") == "Dazu steht nichts im Kalender."


@pytest.mark.parametrize(
    "text",
    ["Wann ist Goethe geboren?", "Wann kommt der Bus?", "Ist das Licht an?", "Wann ist es soweit?"],
)
async def test_unknown_things_are_not_for_the_calendar(
    house: House,  # noqa: F811
    oh: OpenHab,  # noqa: F811
    text: str,
) -> None:
    assert await house.say(text) is None


def test_similar_titles() -> None:
    events = [
        Event(datetime(2027, 1, 1, 9, tzinfo=NOW.tzinfo), t, False) for t in ("Zahnarzt", "Oma")
    ]
    assert [e.title for e in talk.about(events, ["zahnarztin"])] == ["Zahnarzt"]
    assert not talk.about(events, ["zahnrad"]) and not talk.about(events, ["omar", "sharif"])


async def test_filler_names_only_real_devices(house: House) -> None:  # noqa: F811
    devices = house.state.devices
    stem = "weich"
    devices._stems = {*devices._stems, stem}
    assert devices.topic_words("Wie koche ich ein weiches Ei?") is None
    assert devices.topic_words("Ist die Weiche an?") == "Weiche"


@pytest.mark.parametrize(
    ("title", "more"),
    [
        ("Essen im Brandl", ()),
        ("Brandl", ()),
        ("Abendessen Brand'l", ()),
        ("Essen", ("LOCATION:Gasthof Brandl\\, Hauptstr. 1",)),
        ("Essen mit Müllers", ("DESCRIPTION:Tisch im Brandl ist bestellt",)),
    ],
)
async def test_restaurant_is_found(
    house: House,  # noqa: F811
    oh: OpenHab,  # noqa: F811
    title: str,
    more: tuple[str, ...],
) -> None:
    oh.files["e.ics"] = ics(title, ":20270115T180000Z", ":20270115T200000Z", *more)
    for text in (
        "Wann ist das Essen im Brandl?",
        "Wann ist das Essen im Brandel?",
        "Wann ist das Essen im Brannel?",
        "Weißt du, wann das Essen im Prandtl ist?",
        "Wann essen wir im Brandl?",
        "Wann gehen wir ins Brandl essen?",
        "Wann sind wir im Brandl?",
        "Schaue im Familienkalender, wann das Essen im Brandel ist.",
        "Guck mal bitte im Kalender nach, wann wir im Brandl essen",
        "Kannst du im Kalender schauen, wann das Essen im Brandl ist?",
        "Wann ist laut Kalender das Essen im Brandel?",
        "Schau im Kalender, ob das Essen im Brandel drin steht",
    ):
        answer = str(await house.say(text))
        assert answer.startswith(title) and "15. Januar um 19 Uhr" in answer, (text, answer)


async def test_half_a_match_is_offered(house: House, oh: OpenHab) -> None:  # noqa: F811
    oh.files["e.ics"] = ics("Essen bei Toni", ":20270115T180000Z", ":20270115T200000Z")
    assert await house.say("Wann ist das Essen im Brandl?") == (
        "Genau das finde ich nicht im Kalender. Dort steht: Essen bei Toni am Freitag, dem "
        "15. Januar um 19 Uhr."
    )


def test_different_names_do_not_sound_alike() -> None:
    for word, title in (("hamburg", "hannover"), ("berlin", "berta"), ("wahlen", "waldlauf")):
        assert not talk._sounds_like(word, title), word


async def test_look_into_the_calendar(house: House, oh: OpenHab) -> None:  # noqa: F811
    coming = await house.say("Was steht noch an?")
    assert await house.say("Schau im Kalender, was noch ansteht") == coming
    assert await house.say("Schau im Kalender, wann das Konzert ist") == (
        "Dazu steht nichts im Kalender."
    )
