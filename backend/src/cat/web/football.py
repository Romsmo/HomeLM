"""Bundesliga (1. und 2.): Ergebnisse, nächste Spiele, Tabelle. Von OpenLigaDB, ohne Schlüssel.

Pokal, Europacup und Nationalmannschaft stehen dort nicht verlässlich. Dafür ist die Websuche da.
"""

import re
from datetime import datetime
from typing import Any

from cat.assistant import timeparse as tp
from cat.assistant.words import flat, join
from cat.web.fetch import Fetcher

URL = "https://api.openligadb.de"
LEAGUES = (("bl1", "Bundesliga"), ("bl2", "2. Bundesliga"))
KEEP_S = 120.0

_T = r"(?:der |die |den |das )?(?P<team>[a-z0-9][\w .-]{1,30}?)"
_WHEN = r"(?: (?:gestern|heute|zuletzt|gerade|eben|am \w+|letztes wochenende|das letzte mal))*"
_RESULT = re.compile(
    rf"^wie (?:hat|haben|spielt|spielen){_WHEN} {_T}{_WHEN}(?: gespielt)?$|"
    rf"^(?:wie (?:ging|ist|war|steht|lief)|was war) das (?:letzte )?spiel (?:von |bei |gegen )?(?:der |den |dem )?(?P<team2>[\w .-]{{2,30}}?){_WHEN}(?: aus(?:gegangen)?)?$|"
    rf"^(?:hat|haben){_WHEN} {_T.replace('team', 'team3')}{_WHEN} (?:gewonnen|verloren|gespielt)$"
)
_NEXT = re.compile(
    rf"^wann (?:spielt|spielen|ist das nachste spiel (?:von|der|des)) {_T}"
    r"(?: (?:als nachstes|wieder|das nachste mal|das nachste spiel|ein spiel|heute|morgen|am wochenende))*$|"
    rf"^gegen wen (?:spielt|spielen) {_T.replace('team', 'team2')}(?: (?:als nachstes|heute|am wochenende))*$"
)
_RANK = re.compile(
    rf"^(?:auf )?(?:welche[mnr]|den wievielten) (?:tabellen)?(?:platz|rang) (?:steht|ist|belegt|hat) {_T}(?: gerade)?$|"
    rf"^wo steht {_T.replace('team', 'team2')} in der tabelle$|"
    rf"^wie (?:steht|stehen) {_T.replace('team', 'team3')} in der (?:tabelle|bundesliga)$"
)
_LEAGUE = r"(?P<second>zweiten |2\. ?)?(?:fusball)?-?(?:bundesliga|liga)"
_TABLE = re.compile(
    rf"^(?:wie (?:ist|sieht)|zeig mir|sag mir|was ist) (?:die )?(?:aktuelle )?(?:tabelle|bundesligatabelle)(?: (?:in )?der {_LEAGUE})?(?: aus)?$|"
    r"^(?:bundesliga)?tabelle$|^wer (?:ist|steht)(?: (?:gerade|aktuell))? (?:tabellenfuhrer|(?:auf )?(?:tabellen)?platz (?:eins|1)|an der tabellenspitze)"
    r"(?: in der (?:zweiten )?bundesliga)?$|^wer fuhrt die (?:bundesliga|tabelle) an$"
)
_ROUND = re.compile(
    rf"^(?:wie (?:hat|haben|lief|ist|steht es|sieht es)(?: (?:sie|es))?(?: heute| gestern)? (?:in )?(?:der|die) {_LEAGUE}(?: (?:heute|gestern|gespielt|aus|gerade))*|"
    r"(?:die )?bundesliga ?-?(?:ergebnisse|spiele)|(?:wie sind|was sind) die (?:bundesliga|fusball) ?-?ergebnisse)$"
)
_NICK = {
    "bayern": "bayern munchen", "fcb": "bayern munchen", "die bayern": "bayern munchen",
    "bvb": "dortmund", "gladbach": "monchengladbach", "hsv": "hamburger sv",
    "effzeh": "koln", "vfb": "stuttgart", "s04": "schalke", "fck": "kaiserslautern",
    "frankfurt": "eintracht frankfurt", "werder": "bremen", "hertha": "hertha bsc",
    "leverkusen": "bayer leverkusen", "union": "union berlin", "berlin": "berlin",
}  # fmt: skip
_CLUB_WORDS = frozenset("fc sv sc vfl tsg 1 04 05 09 96 98 1846 1899 der die das borussia".split())


def wants(plain: str) -> tuple[str, str] | None:
    """(Was, Mannschaft): "result", "next", "rank" mit Mannschaft, "table", "round" ohne."""
    for pattern, kind in ((_TABLE, "table"), (_ROUND, "round")):
        if pattern.match(plain):
            return kind, "2" if re.search(r"\bzweiten\b|\b2\.", plain) else ""
    for pattern, kind in ((_RANK, "rank"), (_NEXT, "next"), (_RESULT, "result")):
        if found := pattern.match(plain):
            return kind, next(v for k, v in found.groupdict().items() if k.startswith("team") and v)
    return None


def _key(name: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", flat(name)))


def is_team(spoken: str, name: str) -> bool:
    spoken = flat(spoken).strip()
    words = _key(_NICK.get(spoken, spoken))
    words = words - _CLUB_WORDS or words
    return bool(words) and words <= _key(name)


def _short(team: dict[str, Any]) -> str:
    name = str(team.get("shortName") or team.get("teamName") or "")
    return {"S04": "Schalke"}.get(name, name)


def _all_names(team: dict[str, Any]) -> str:
    return f"{team.get('teamName') or ''} {team.get('shortName') or ''}"


def _score(match: dict[str, Any]) -> tuple[int, int] | None:
    rows = match.get("matchResults") or []
    final = next((r for r in rows if r.get("resultTypeID") == 2), None)
    if final is None and (goals := match.get("goals")):  # läuft noch
        return int(goals[-1]["scoreTeam1"]), int(goals[-1]["scoreTeam2"])
    return (int(final["pointsTeam1"]), int(final["pointsTeam2"])) if final else None


class Football:
    def __init__(self, fetch: Fetcher) -> None:
        self._fetch = fetch

    async def _season(self, league: str, now: datetime) -> list[dict[str, Any]]:
        year = now.year if now.month >= 7 else now.year - 1
        rows = await self._fetch.json(f"{URL}/getmatchdata/{league}/{year}", ttl_s=KEEP_S)
        return rows if isinstance(rows, list) else []

    async def _table(self, league: str, now: datetime) -> list[dict[str, Any]]:
        year = now.year if now.month >= 7 else now.year - 1
        rows = await self._fetch.json(f"{URL}/getbltable/{league}/{year}", ttl_s=KEEP_S)
        return rows if isinstance(rows, list) else []

    async def answer(self, kind: str, team: str, now: datetime) -> str | None:
        """None: Diese Mannschaft spielt hier nicht mit. Wirft WebError."""
        try:
            if kind in ("table", "round"):
                league, title = LEAGUES[1 if team else 0]
                if kind == "table":
                    return self._say_table(await self._table(league, now), title)
                return self._say_round(
                    await self._fetch.json(f"{URL}/getmatchdata/{league}", ttl_s=KEEP_S), title
                )
            for league, title in LEAGUES:
                table = await self._table(league, now)
                place = next((i for i, r in enumerate(table) if is_team(team, _all_names(r))), None)
                if place is None:
                    continue
                if kind == "rank":
                    row = table[place]
                    return (
                        f"{_short(row)} steht in der {title} auf Platz {place + 1}, "
                        f"mit {row['points']} Punkten nach {row['matches']} Spielen."
                    )
                games = [
                    m
                    for m in await self._season(league, now)
                    if any(is_team(team, _all_names(m[t])) for t in ("team1", "team2"))
                ]
                return self._say_game(kind, _short(table[place]), title, games, now)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            return None
        return None

    def _say_game(
        self, kind: str, team: str, title: str, games: list[dict[str, Any]], now: datetime
    ) -> str:
        rows = [(_moment(m, now), m) for m in games]
        rows.sort(key=lambda r: r[0])
        if kind == "next":
            coming = next((r for r in rows if r[0] > now), None)
            if coming is None:
                return f"In der {title} steht für {team} gerade kein Spiel mehr an."
            moment, match = coming
            return (
                f"{team} spielt in der {title} {tp.say_moment(moment, now)}: "
                f"{_short(match['team1'])} gegen {_short(match['team2'])}."
            )
        done = [r for r in rows if r[0] <= now and _score(r[1]) is not None]
        if not done:
            return f"Von {team} kenne ich in dieser Saison noch kein Ergebnis."
        moment, match = done[-1]
        score = _score(match)
        assert score is not None
        state = "steht es gerade" if not match.get("matchIsFinished") else "ging es"
        end = "" if not match.get("matchIsFinished") else " aus"
        when = "" if end == "" else f" {tp.say_day(moment.date(), now.date())}"
        return (
            f"In der {title} {state}{when} zwischen {_short(match['team1'])} und "
            f"{_short(match['team2'])} {score[0]} zu {score[1]}{end}."
        )

    def _say_table(self, table: list[dict[str, Any]], title: str) -> str | None:
        if len(table) < 3:
            return None
        a, b, c = table[:3]
        return (
            f"In der {title} führt {_short(a)} mit {a['points']} Punkten vor {_short(b)} mit "
            f"{b['points']} und {_short(c)} mit {c['points']}."
        )

    def _say_round(self, games: Any, title: str) -> str | None:
        rows = [
            f"{_short(m['team1'])} gegen {_short(m['team2'])} {s[0]} zu {s[1]}"
            for m in games
            if (s := _score(m)) is not None
        ]
        if not rows:
            return f"An diesem Spieltag der {title} ist noch nicht gespielt worden."
        return f"{title}: {join(rows)}."


def _moment(match: dict[str, Any], now: datetime) -> datetime:
    """Anstoß in Ortszeit."""
    stamp = str(match.get("matchDateTimeUTC") or "").replace("Z", "+00:00")
    if stamp:
        return datetime.fromisoformat(stamp).astimezone(now.tzinfo)
    return datetime.fromisoformat(str(match["matchDateTime"])).replace(tzinfo=now.tzinfo)
