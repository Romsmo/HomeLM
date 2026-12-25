"""Auskünfte aus dem Internet (cat/web, docs/web.md), mit gestellten Diensten."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from cat.claude.bridge import ClaudeResult
from cat.config import Settings
from cat.plugins.weather import WeatherPlugin
from cat.web import football, knowledge, search
from cat.web.places import Home, distance_km
from cat.web.wish import wish
from tests.test_quick import Env
from tests.test_reflex import FakeBridge, make


@pytest.fixture
async def env(tmp_path: Path) -> Env:
    return await make(tmp_path)


def bridge(env: Env) -> FakeBridge:
    assert env.state.web.search.claude
    return env.state.web.search.claude[0]  # type: ignore[return-value]


# --- Ab Werk aus ---


async def test_off_by_default_and_then_nothing_leaves_the_house(env: Env) -> None:
    assert Settings(_env_file=None).web is False  # type: ignore[call-arg]
    env.state.web.enabled = False
    for text in ("Wer war Albert Einstein?", "Google mal Katzen", "Wie weit ist es nach Berlin?"):
        env.provider.calls.clear()
        await env.say(text)
        assert env.asked_model
    assert env.web.asked == [] and bridge(env).calls == []  # type: ignore[attr-defined]
    assert await env.say("Wo wohne ich?") == "Ihr seid zu Hause in Köln."


@pytest.mark.parametrize(
    "text",
    [
        "Was ist los?",
        "Was ist das?",
        "Wer ist da?",
        "Wer ist Mama?",
        "Was ist mein Lieblingsessen?",
        "Was ist der Unterschied zwischen Wetter und Klima?",
        "Wer ist der Chef von Papa?",
        "Was heißt danke auf Spanisch?",
        "Wie alt ist meine Schwester?",
        "Wer hat angerufen?",
        "Wo liegt die Fernbedienung?",
        "Wer hat das Licht angelassen?",
        "Wer hat den",
        "Was ist passiert?",
        "Das Internet geht nicht",
        "Ich habe das im Internet gesucht",
        "Warum ist das Internet so langsam?",
        "Heute war ein langer Tag im Büro",
        "Wie weit bist du?",
        "Wie geht es Oma?",
    ],
)
async def test_personal_questions_stay_at_home(env: Env, text: str) -> None:
    await env.say(text)
    assert env.web.asked == [] and bridge(env).calls == []  # type: ignore[attr-defined]


async def test_devices_are_never_looked_up(env: Env) -> None:
    for text in (
        "Wie hoch ist das Rollo Roman?",
        "Was ist die Stehlampe?",
        "Wann geht das Flurlicht auf?",
    ):
        await env.say(text)
    assert env.web.asked == [] and bridge(env).calls == []  # type: ignore[attr-defined]


# --- Ort ---


async def test_place_is_asked_before_it_is_saved(env: Env) -> None:
    assert await env.say("Ich wohne in Hamburg") == "Soll ich Hamburg als euren Ort speichern?"
    assert env.state.web.home.name == "Köln"
    assert "Hamburg" in await env.say("Ja")
    again = Settings(_env_file=None, data_dir=env.state.settings.data_dir)  # type: ignore[call-arg]
    assert Home(again).name == "Hamburg" and again.weather_lat == 53.55
    assert not any("Köln" in url or "50.9" in url for url in env.web.asked)  # type: ignore[attr-defined]


async def test_wrong_coordinates_are_repaired(env: Env) -> None:
    assert "gespeichert" in await env.say("Ich wohne in Köln")
    env.state.settings.weather_lat, env.state.settings.weather_lon = 48.14, 11.58
    assert (await env.say("Ich wohne in Köln")).startswith("Soll ich Köln")
    await env.say("Ja")
    assert env.state.web.home.spot == (50.93, 6.95)
    assert (await env.say("Ich wohne in Sankt Augustin")).startswith("Soll ich St. Augustin")


async def test_unknown_place(env: Env) -> None:
    env.state.settings.weather_name = ""
    assert "Koordinaten" in await env.say("Wo bin ich?")


async def test_distance_and_time(env: Env) -> None:
    assert await env.say("Wie weit ist es nach Berlin?") == (
        "Nach Berlin sind es rund 480 Kilometer Luftlinie, mit dem Auto geschätzt 620."
    )
    assert (await env.say("Wie lange fahre ich nach Leipzig?")).startswith("Grob geschätzt")
    assert distance_km((52.52, 13.41), (48.14, 11.58)) == pytest.approx(504, abs=5)


async def test_weather_somewhere_else(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = WeatherPlugin()

    async def at(lat: float, lon: float, name: str) -> dict[str, Any]:
        assert (lat, lon) == (51.34, 12.37)
        return {**(await env.state.assistant._weather() or {}), "name": name}

    monkeypatch.setattr(plugin, "at", at)

    class Manager:
        def running(self, name: str) -> WeatherPlugin:
            return plugin

    env.state.plugins = Manager()  # type: ignore[assignment]
    out = await env.say("Wie wird das Wetter am Wochenende in Leipzig?")
    assert out.startswith("In Leipzig: Am ") and "kenne ich nicht" not in out
    assert "nur das bei euch" in await env.say("Wie wird das Wetter in Kleinkleckersdorf?")


# --- Lexikon ---


def test_shorten_reads_like_speech() -> None:
    text = (
        "Der Rhein (lat. Rhenus (Fluss)) ist ein 1230 km langer Strom. Er entspringt am 3. Mai z. B. "
        "in der Schweiz. Mehr steht hier.\n\nZweiter Absatz."
    )
    assert knowledge.shorten(text) == (
        "Der Rhein ist ein 1230 km langer Strom. Er entspringt am 3. Mai z. B. in der Schweiz."
    )


async def test_lexicon_answers_only_what_was_asked(env: Env) -> None:
    out = await env.say("Wer war Albert Einstein?")
    assert out.startswith("Albert Einstein war ein theoretischer Physiker.") and "1879" not in out
    await env.say("Wer war Albert Schweitzer?")  # das Lexikon findet nur Einstein
    assert "Albert Schweitzer" in bridge(env).calls[0][0]


async def test_facts(env: Env) -> None:
    facts = env.state.web.facts
    today = date(2026, 12, 25)
    assert await facts.answer("age", "Angela Merkel", today) == (
        "Angela Merkel ist 72 Jahre alt, geboren am 17. Juli 1954."
    )
    assert await env.say("Wie hoch ist der Eiffelturm?") == "Der Eiffelturm ist 330 Meter hoch."
    assert "8849 Meter" in await env.say("Wie hoch ist der Mount Everest?")
    assert "Rhein ist rund 1233 Kilometer lang" in await env.say("Wie lang ist der Rhein?")
    assert "rund 83,6 Millionen" in await env.say("Wie viele Einwohner hat Deutschland?")


async def test_without_internet_the_model_answers(env: Env) -> None:
    env.web.down = True  # type: ignore[attr-defined]
    await env.say("Wer war Albert Einstein?")
    assert env.asked_model
    assert "nicht erreichbar" in await env.say("Wie weit ist es nach Berlin?")


async def test_a_braking_service_gets_a_second_chance(env: Env) -> None:
    env.web.brake = 1  # type: ignore[attr-defined]
    assert (await env.say("Wer war Albert Einstein?")).startswith("Albert Einstein war")


# --- Bundesliga ---


async def test_football(env: Env) -> None:
    assert "zwischen Dortmund und Bayern 1 zu 3 aus" in await env.say("Wie hat Bayern gespielt?")
    assert "Bremen gegen Dortmund" in await env.say("Wann spielt der BVB wieder?")
    out = await env.say("Auf welchem Platz steht Borussia Dortmund?")
    assert out == "Dortmund steht in der Bundesliga auf Platz 2, mit 33 Punkten nach 15 Spielen."
    assert "führt Bayern mit 40 Punkten" in await env.say("Wie ist die Tabelle?")


def test_team_names() -> None:
    assert football.is_team("Gladbach", "Borussia Mönchengladbach Gladbach")
    assert not football.is_team("Borussia Dortmund", "Borussia Mönchengladbach")
    assert football.wants("wann hat der baumarkt geoffnet") is None
    assert football.wants("wie ist das wetter") is None


# --- Websuche ---


async def test_search_is_spoken_and_names_its_source(env: Env) -> None:
    assert await env.say("Google mal, wann es schneit") == "Es schneit am Montag. Quelle: x.de."
    prompt, options = bridge(env).calls[0]
    assert "wann es schneit" in prompt and "Köln" not in prompt
    assert options["web"] is True and options["memory"] is False
    assert env.budget.used_today == 1
    assert '"tool": "web_search"' in env.state.settings.audit_file.read_text(encoding="utf-8")


async def test_place_only_goes_along_when_it_matters(env: Env) -> None:
    await env.say("Wie steht der DAX?")
    await env.say("Welches Restaurant ist in der Nähe?")
    assert ["Köln" in prompt for prompt, _ in bridge(env).calls] == [False, True]


@pytest.mark.parametrize(
    ("text", "query"),
    [
        (
            "Wann ist die nächste Sonnenfinsternis, google das mal",
            "Wann ist die nächste Sonnenfinsternis",
        ),
        (
            "Wann ist die nächste Sonnenfinsternis google das mal",
            "Wann ist die nächste Sonnenfinsternis",
        ),
        (
            "Kannst du im Internet nachschauen, wann der Baumarkt öffnet?",
            "wann der Baumarkt öffnet",
        ),
        ("Such mir im Netz ein Rezept für Pfannkuchen", "ein Rezept für Pfannkuchen"),
        ("Kannst du das Wetter in Rom googeln?", "Wetter in Rom"),
        ("Ich will wissen, wie alt Merkel ist, schau mal im Internet", "wie alt Merkel ist"),
    ],
)
async def test_the_wish_may_stand_anywhere(env: Env, text: str, query: str) -> None:
    await env.say(text)
    assert bridge(env).calls[0][0].endswith(f"Anfrage: {query}") and not env.asked_model


def test_talking_about_google_is_no_wish() -> None:
    for text in ("Was ist Google?", "Wem gehört Google?", "Google ist doof", "Google das nicht"):
        assert wish(text) is None


async def test_then_google_that(env: Env) -> None:
    await env.say("Wie koche ich Nudeln?")
    assert env.asked_model
    await env.say("Dann google das")
    assert bridge(env).calls[0][0].endswith("Anfrage: Wie koche ich Nudeln?")


async def test_facts_are_looked_up_without_asking(env: Env) -> None:
    for text in ("Wer hat die WM 2022 gewonnen?", "Wie viele Zähne hat ein Hai?"):
        assert "Quelle: x.de" in (await env.say(text) or "") and not env.asked_model
    await env.say("Wie viele Zähne hat ein Hai?")  # steht noch da, kostet keine zweite Suche
    assert len(bridge(env).calls) == 2 == env.budget.used_today


async def test_names_from_the_house_never_leave_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(env.state.people.store, "all", lambda: [SimpleNamespace(name="Lena")])
    await env.say("Wie alt wird Lena im Sommer?")
    assert await env.state.web.find("Wann ist Lenas Geburtstag?") is None
    assert bridge(env).calls == []


async def test_when_the_model_gives_up(env: Env) -> None:
    assert "Es schneit" in (await env.state.web.find("Wie entsteht Wind?") or "")
    for text in ("Ich bin traurig", "Was soll ich kochen?", "Mach das Flurlicht an"):
        assert await env.state.web.find(text) is None


async def test_search_asks_what_for(env: Env) -> None:
    assert await env.say("Google mal") == "Ja. Wonach soll ich suchen?"
    await env.say("nach Zugspitze Wetter")
    assert "Zugspitze" in bridge(env).calls[0][0]


async def test_daily_limit_is_honest(env: Env) -> None:
    env.budget.limit = 0
    assert "geht gerade nicht" in await env.say("Wie steht der DAX?")
    assert await env.say("Google Apfelkuchen") == "Apfelkuchen ist ein Kuchen mit Äpfeln."
    assert bridge(env).calls == []


async def test_a_failed_search_says_so(env: Env) -> None:
    bridge(env).result = ClaudeResult(
        False, kind="timeout", message="Claude hat zu lange gebraucht."
    )
    assert "hat nicht geklappt" in await env.say("Wie steht der DAX?")


async def test_an_answer_without_a_search_is_thrown_away(env: Env) -> None:
    bridge(env).result = ClaudeResult(True, "Der DAX steht bei 1. Quelle: x.de", turns=1)
    out = await env.say("Wie steht der DAX?")
    assert "hat nicht geklappt" in out and "bei 1" not in out


def test_clean() -> None:
    assert search.clean(
        "**Ja**, [heute](https://a.de/x) [2].\n\nQuellen: [a.de](https://a.de)"
    ) == (
        "Ja, heute.",
        "a.de",
    )


async def test_pollen(env: Env) -> None:
    assert await env.say("Wie ist der Pollenflug heute?") == "Heute fliegen: Birke stark."


# --- Was sonst neu ist ---


async def test_forget_today(env: Env) -> None:
    await env.say("Wer war Albert Einstein?")
    assert "Soll ich" in await env.say("Lösche alles, was ich heute gesagt habe")
    assert await env.say("Ja") == "Okay, gelöscht."
    assert not any("Einstein" in m.text for m in env.state.chat)
    files = env.state.settings.sessions_dir.glob("*.jsonl")
    assert not any("Einstein" in f.read_text(encoding="utf-8") for f in files)


async def test_forget_the_last_sentence_only(env: Env) -> None:
    await env.say("Wirf eine Münze")
    await env.say("Wer war Albert Einstein?")
    await env.say("Lösche, was ich gerade gesagt habe")
    await env.say("Ja")
    said = [m.text for m in env.state.chat]
    assert "Wirf eine Münze" in said and not any("Einstein" in t for t in said)


async def test_nothing_is_deleted_without_a_yes(env: Env) -> None:
    await env.say("Wirf eine Münze")
    await env.say("Lösche alles, was ich heute gesagt habe")
    assert await env.say("Nein") == "Okay, es bleibt alles."
    assert env.state.chat[0].text == "Wirf eine Münze"


async def test_quiz_counts(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from cat.reflex import games

    monkeypatch.setattr(games._rng, "sample", lambda *_: [0, 1, 2, 3, 4])
    assert "Australien" in await env.say("Spiel ein Quiz")
    assert "Richtig" in await env.say("Canberra")
    assert "Jupiter" in await env.say("Saturn")
    await env.say("sechzehn")
    await env.say("Der Blauwal")
    assert "4 von 5 richtig" in await env.say("Leonardo da Vinci")


async def test_city_country_river(env: Env) -> None:
    assert "Euer Buchstabe ist" in await env.say("Lass uns Stadt, Land, Fluss spielen")
    assert "1 Minute" in await env.say("Ja")


async def test_waking_with_music_is_not_promised(env: Env) -> None:
    assert "ich klingele" in await env.say("Weck mich morgen um 7 mit Mark Forster")
    assert "klingele" not in await env.say("Weck mich morgen um 8")
