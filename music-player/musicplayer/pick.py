"""Wählt aus Apples Suchtreffern den, der gemeint war."""

from typing import Any

from rapidfuzz import fuzz

from musicplayer.wish import Wish, flat

GOOD = 72.0  # ab hier passt ein Name
Row = dict[str, Any]


def _like(a: str, b: str) -> float:
    return fuzz.token_set_ratio(flat(a), flat(b)) * 0.6 + fuzz.ratio(flat(a), flat(b)) * 0.4


def pick(wish: Wish, results: list[Row], library: list[Row]) -> Row | None:
    """Eigenes zuerst, wenn es ausdrücklich oder genau so heißt, sonst Apples beste Treffer."""
    own = [r for r in library if wish.kind in (None, r["kind"])]
    own.sort(key=lambda r: _like(wish.term, r["title"]), reverse=True)
    if own and (wish.mine or own[0]["kind"] == "playlists"):
        needed = 55.0 if wish.mine else GOOD if wish.kind == "playlists" else 90.0
        if _like(wish.term, own[0]["title"]) >= needed:
            return own[0]
    if wish.mine:
        return None

    rows = [r for r in results if wish.kind in (None, r["kind"])]
    if wish.artist:
        rows = [r for r in rows if r["kind"] in ("songs", "albums")]
        fitting = [r for r in rows if fuzz.partial_ratio(flat(wish.artist), flat(r["artist"])) > 75]
        rows = fitting or rows
    if not rows:
        # "Spiel das Album X", aber es gibt nur ein Lied: lieber das als nichts
        rows = [r for r in results if r["kind"] in ("songs", "albums", "playlists", "artists")]
        return rows[0] if rows and wish.kind != "artists" else None

    def score(row: Row) -> float:
        points = _like(wish.term, row["title"])
        if row.get("top"):
            points += 15
        if wish.kind is None and row["kind"] == "artists" and points >= GOOD:
            points += 20  # "Spiel Queen" meint die Band, nicht ein Lied dieses Namens
        return points

    return max(rows, key=score)
