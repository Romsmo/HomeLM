"""Geschriebenes in Gesprochenes (voice/spoken.py), auch wenn der Text in Stücken ankommt."""

import pytest

from cat.voice.sentences import SentenceChunker
from cat.voice.tts import speakable

DATES = {
    "Der Termin ist am 2. Oktober um 14:30 Uhr.": "Der Termin ist am zweiten Oktober um vierzehn Uhr dreißig.",
    "Heute ist Freitag, der 25. Dezember 2026.": "Heute ist Freitag, der fünfundzwanzigste Dezember zweitausendsechsundzwanzig.",
    "Es war am Montag, dem 2. Oktober 1989.": "Es war am Montag, dem zweiten Oktober neunzehnhundertneunundachtzig.",
    "Freitag, 2. Oktober": "Freitag, zweiter Oktober",
    "Heute ist 3. Oktober.": "Heute ist der dritte Oktober.",
    "Vom 2. bis 5. Oktober.": "Vom zweiten bis fünften Oktober.",
    "Am 24./25. Dezember.": "Am vierundzwanzigsten und fünfundzwanzigsten Dezember.",
    "Vom 24.12. bis 6.1.2027 zu.": "Vom vierundzwanzigsten Dezember bis sechsten Januar zweitausendsiebenundzwanzig zu.",
    "Er spielt in der 2. Liga.": "Er spielt in der zweiten Liga.",
    "Das ist der 3. Platz.": "Das ist der dritte Platz.",
    "Es bleibt bis zum 5. kalt.": "Es bleibt bis zum fünften kalt.",
    "Ludwig XIV. war König.": "Ludwig der Vierzehnte war König.",
}
OTHERS = {
    "Von 1933 bis 1945.": "Von neunzehnhundertdreiunddreißig bis neunzehnhundertfünfundvierzig.",
    "Er ist 1233 km lang.": "Er ist eintausendzweihundertdreiunddreißig Kilometer lang.",
    "Bei 26.305,62 Punkten.": "Bei sechsundzwanzigtausenddreihundertfünf Komma sechs zwei Punkten.",
    "Morgen -3 bis 5 °C.": "Morgen minus drei bis fünf Grad.",
    "Es werden 10–12 Grad.": "Es werden zehn bis zwölf Grad.",
    "Endstand 2:1.": "Endstand zwei zu eins.",
    "Es kostet 3,99 € oder 0,50 €.": "Es kostet drei Euro neunundneunzig oder fünfzig Cent.",
    "Rund 5 Mio. Euro.": "Rund fünf Millionen Euro.",
    "Noch 1 Minute und 1 kWh.": "Noch eine Minute und eine Kilowattstunde.",
    "Du hast 1 Termin in 1 Stunde.": "Du hast einen Termin in einer Stunde.",
    "Dr. Maier, z. B. im 3. Stock.": "Doktor Maier, zum Beispiel im dritten Stock.",
    "Ruf 0221 1234.": "Ruf null zwei zwei eins eins zwei drei vier.",
    "Version 3.5.": "Version drei Punkt fünf.",
    "Das ist 3 * 4 = 12.": "Das ist drei mal vier ist gleich zwölf.",
    "Die 1990er, 5-mal, 16-jährig.": "Die neunzehnhundertneunziger, fünfmal, sechzehnjährig.",
    "Quelle: kicker.de.": "Quelle: kicker Punkt de.",
    "Mo-Fr 8-18 Uhr.": "Montag bis Freitag acht bis achtzehn Uhr.",
}


@pytest.mark.parametrize(("written", "spoken"), [*DATES.items(), *OTHERS.items()])
def test_reads_like_a_person(written: str, spoken: str) -> None:
    assert speakable(written) == spoken
    assert speakable(spoken) == spoken  # der Ersatz Piper bekommt den Text ein zweites Mal


@pytest.mark.parametrize("size", [1, 4, 1000])
@pytest.mark.parametrize(("written", "spoken"), DATES.items())
def test_a_date_is_never_torn_apart(written: str, spoken: str, size: int) -> None:
    """So kommt der Text vom Modell: in kleinen Stücken."""
    chunker = SentenceChunker()
    out: list[str] = []
    for i in range(0, len(written), size):
        out += chunker.feed(written[i : i + size])
    out += [chunker.flush() or ""]
    assert " ".join(speakable(s) for s in out if s) == spoken
    assert not any(s.rstrip().endswith((" 2.", " 25.", " 24.")) for s in out)


def test_real_sentence_ends_still_split() -> None:
    chunker = SentenceChunker()
    out = chunker.feed("Es sind 21. Morgen wird es kälter. Er ist am 5. Oktober da. Bis dann")
    assert out == ["Es sind 21. Morgen wird es kälter.", "Er ist am 5. Oktober da."] or out == [
        "Morgen wird es kälter.",
        "Er ist am 5. Oktober da.",
    ]


def test_opening_keeps_weekday_and_date_together() -> None:
    chunker = SentenceChunker()
    assert chunker.feed("Das nächste Spiel ist am Freitag, dem 2. ") == []
