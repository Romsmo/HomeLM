"""Ein kleines Internet für die Tests: so antworten die Dienste, die `cat/web` fragt."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

PLACES = {
    "berlin": ("Berlin", 52.52, 13.41, "Berlin", "Deutschland", 3_400_000),
    "hamburg": ("Hamburg", 53.55, 9.99, "Hamburg", "Deutschland", 1_800_000),
    "munchen": ("München", 48.14, 11.58, "Bayern", "Deutschland", 1_500_000),
    "paris": ("Paris", 48.85, 2.35, "Île-de-France", "Frankreich", 2_100_000),
    "koln": ("Köln", 50.93, 6.95, "Nordrhein-Westfalen", "Deutschland", 1_000_000),
    "sankt augustin": ("St. Augustin", 50.77, 7.19, "Nordrhein-Westfalen", "Deutschland", 55_000),
    "leipzig": ("Leipzig", 51.34, 12.37, "Sachsen", "Deutschland", 600_000),
}
ARTICLES = {
    "Albert Einstein": "Albert Einstein (* 14. März 1879 in Ulm; † 18. April 1955 in Princeton, "
    "New Jersey) war ein theoretischer Physiker. Er gilt als einer der bedeutendsten Physiker der "
    "Wissenschaftsgeschichte. Seine Forschungen veränderten das Weltbild.",
    "Empathie": "Empathie bezeichnet die Fähigkeit, Empfindungen einer anderen Person zu erkennen.",
    "Paradoxon": "Ein Paradoxon (auch Paradox) ist ein Befund, der dem Erwarteten widerspricht.",
    "Apfelkuchen": "Apfelkuchen ist ein Kuchen mit Äpfeln.",
}
ENTITIES = {
    "angela merkel": ("Q567", "Angela Merkel"),
    "eiffelturm": ("Q243", "Eiffelturm"),
    "mount everest": ("Q513", "Mount Everest"),
    "deutschland": ("Q183", "Deutschland"),
    "kolumbien": ("Q739", "Kolumbien"),
}


def _time(stamp: str, precision: int = 11) -> dict[str, Any]:
    return {"time": f"+{stamp}T00:00:00Z", "precision": precision}


def _metres(amount: str) -> dict[str, Any]:
    return {"amount": amount, "unit": "http://www.wikidata.org/entity/Q11573"}


def _claim(value: Any, rank: str = "normal", year: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {"rank": rank, "mainsnak": {"datavalue": {"value": value}}}
    if year:
        row["qualifiers"] = {"P585": [{"datavalue": {"value": _time(f"{year}-01-01")}}]}
    return row


CLAIMS: dict[tuple[str, str], list[dict[str, Any]]] = {
    ("Q567", "P569"): [_claim(_time("1954-07-17"))],
    ("Q243", "P2048"): [_claim(_metres("+300"), year="1889"), _claim(_metres("+330"), year="2022")],
    ("Q513", "P2044"): [_claim(_metres("+8848.86"))],
    ("Q584", "P2043"): [_claim({"amount": "+1232.7", "unit": "http://x/Q828224"})],
    ("Q183", "P1082"): [_claim({"amount": "+83577140", "unit": "1"}, "preferred")],
    ("Q739", "P36"): [_claim({"id": "Q2841"})],
}
TEAMS = {
    "FCB": {"teamName": "FC Bayern München", "shortName": "Bayern"},
    "BVB": {"teamName": "Borussia Dortmund", "shortName": "Dortmund"},
    "SVW": {"teamName": "SV Werder Bremen", "shortName": "Bremen"},
    "BMG": {"teamName": "Borussia Mönchengladbach", "shortName": "Gladbach"},
}


def _match(home: str, away: str, days: float, score: tuple[int, int] | None) -> dict[str, Any]:
    start = datetime.now(UTC) + timedelta(days=days)
    results = [{"resultTypeID": 1, "pointsTeam1": 0, "pointsTeam2": 0}]
    if score:
        results.append({"resultTypeID": 2, "pointsTeam1": score[0], "pointsTeam2": score[1]})
    return {
        "matchDateTimeUTC": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "matchIsFinished": score is not None,
        "team1": TEAMS[home],
        "team2": TEAMS[away],
        "matchResults": results if score else [],
        "goals": [],
    }


class FakeWeb:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.down = False
        self.brake = 0  # so viele Anfragen lehnt der Dienst noch mit 429 ab

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        if self.down:
            return httpx.Response(503)
        if self.brake:
            self.brake -= 1
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, json=self._answer(request))

    def _answer(self, request: httpx.Request) -> Any:
        host, params = request.url.host, request.url.params
        if host.startswith("geocoding"):
            from cat.assistant.words import flat

            row = PLACES.get(flat(params["name"]))
            keys = ("name", "latitude", "longitude", "admin1", "country", "population")
            return {"results": [dict(zip(keys, row, strict=True))]} if row else {}
        if host.startswith("air-quality"):
            day = datetime.now().date().isoformat()
            return {
                "hourly": {"time": [f"{day}T12:00"], "birch_pollen": [60.0], "grass_pollen": [0.0]}
            }
        if "wikipedia" in host:
            term = params["gsrsearch"].lower()
            hits = [t for t in ARTICLES if t.lower().startswith(term[:6])]
            return {"query": {"pages": [
                {"title": t, "index": i, "extract": ARTICLES[t]} for i, t in enumerate(hits)
            ]}}  # fmt: skip
        if "wikidata" in host:
            if params["action"] == "wbsearchentities":
                found = ENTITIES.get(params["search"].lower())
                rows = [{"id": found[0], "label": found[1]}] if found else []
                if params["search"].lower() == "rhein":  # wie in echt: zuerst der Familienname
                    rows = [{"id": i, "label": "Rhein"} for i in ("Q37555640", "Q1", "Q584")]
                return {"search": rows}
            if params["action"] == "wbgetclaims":
                key = (params["entity"], params["property"])
                return {"claims": {key[1]: CLAIMS[key]} if key in CLAIMS else {}}
            return {"entities": {params["ids"]: {"labels": {"de": {"value": "Bogotá"}}}}}
        if "openligadb" in host:
            if "/bl2" in request.url.path:
                return []
            if "getbltable" in request.url.path:
                points = (
                    (TEAMS["FCB"], 40),
                    (TEAMS["BVB"], 33),
                    (TEAMS["SVW"], 20),
                    (TEAMS["BMG"], 9),
                )
                return [{**t, "points": p, "matches": 15} for t, p in points]
            return [
                _match("FCB", "SVW", -9, (1, 1)),
                _match("BVB", "FCB", -2, (1, 3)),
                _match("SVW", "BVB", 3.1, None),
            ]
        raise AssertionError(f"unerwartete Anfrage an {host}")
