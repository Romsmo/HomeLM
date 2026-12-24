"""Verbindet Wunsch, Einstellungen und Player: was läuft und wo."""

import asyncio
import contextlib
import secrets
from collections.abc import Coroutine
from dataclasses import asdict
from pathlib import Path
from typing import Any

from musicplayer.pick import Row, pick
from musicplayer.player import Output, Player, PlayerError
from musicplayer.store import ECHO, MusicConfig, MusicStore
from musicplayer.wish import Wish, flat

LISTED = 12  # Treffer je Art in einer Liste zum Auswählen
MINE = "Meine Playlists"  # als Suchwort: alle eigenen Playlists


class Jukebox:
    def __init__(self, player: Player, config: Path) -> None:
        self.player = player
        self.store = MusicStore(config)
        # Neu bei jedem Start der Wiedergabe: Daran erkennt Cat, dass der Echo neu holen soll.
        self._stream = ""
        # Für openHAB, das Trefferliste und Fehler nur abfragen kann.
        self.listing: dict[str, Any] = {"text": "", "rows": []}
        self._asked = object()
        self._jobs: set[asyncio.Task[None]] = set()

    # --- Zustand ---

    @property
    def output_id(self) -> str:
        output = self.player.output
        if output.kind == "stream":
            return ECHO
        return next((a.id for a in self.store.config.amps if a.host == output.host), "")

    @property
    def place(self) -> str:
        amp = self.store.config.amp(self.output_id)
        return amp.name if amp else "Echo" if self.output_id == ECHO else ""

    def status(self) -> dict[str, Any]:
        config, row = self.store.config, self.player.status()
        # Läuft nichts, zeigt openHAB, wo die nächste Musik spielen wird.
        row["output"] = self.output_id if row["title"] else config.default
        waits = row["playing"] and self.output_id == ECHO and self._stream
        return row | {
            "place": self.place if row["title"] else "",
            "stream": f"/stream/{self._stream}.mp3" if waits else "",
            "default": config.default,
            "outputs": [{"id": a.id, "name": a.name, "room": a.room} for a in config.amps],
        }

    def may_hear(self, token: str) -> bool:
        return bool(self._stream) and secrets.compare_digest(token.encode(), self._stream.encode())

    # --- Ausgabe ---

    def _output(self, choice: str | None) -> Output:
        choice = choice or self.store.config.default
        if choice == ECHO:
            return Output()
        amp = self.store.config.amp(choice)
        if amp is None:
            raise PlayerError("Diesen Lautsprecher kenne ich nicht.")
        return amp.output()

    def _started(self) -> dict[str, Any]:
        self._stream = secrets.token_urlsafe(24) if self.output_id == ECHO else ""
        return self.status()

    async def move(self, choice: str) -> dict[str, Any]:
        output = self._output(choice)
        if output.kind == self.player.output.kind and output.host == self.player.output.host:
            return self.status()
        await self.player.set_output(output)
        return self._started()

    async def save(self, config: MusicConfig) -> None:
        await asyncio.to_thread(self.store.save, config)

    # --- Abspielen ---

    async def wish(self, wish: Wish, choice: str | None = None) -> dict[str, Any]:
        """Sucht den besten Treffer und spielt ihn. `label` ist, was gefunden wurde."""
        output = self._output(choice)
        if not wish.term:
            kind, item, label = ("library" if wish.mine else "personal"), "", ""
        else:
            term = " ".join(p for p in (wish.term, wish.artist) if p)
            found = await self.player.search(term)
            library = found.get("library") or []
            if wish.kind == "playlists":
                # Apples Suche findet eigene Playlists nur bei gleicher Schreibweise.
                with contextlib.suppress(PlayerError):
                    library = (await self.player.playlists()).get("results") or library
            row = pick(wish, found.get("results") or [], library)
            if row is None:
                what = "deiner Mediathek" if wish.mine else "Apple Music"
                raise PlayerError(f"„{term}“ finde ich in {what} nicht.")
            kind, item = row["kind"], row["id"]
            by = f" von {row['artist']}" if row["artist"] and kind in ("songs", "albums") else ""
            label = f"{row['title']}{by}"
        await self.player.play(kind, item, wish.shuffle, output)
        return self._started() | {"label": label}

    async def search(self, term: str) -> list[Row]:
        """Alles zum Auswählen: Apples beste Treffer, dann Eigenes, dann der Rest."""
        if term == MINE:
            rows = (await self.player.playlists()).get("results") or []
            return sorted(rows, key=lambda r: flat(r["title"]))
        found = await self.player.search(term, LISTED)
        rows = found.get("results") or []
        top = [r for r in rows if r.get("top")]
        return [*top, *(found.get("library") or []), *(r for r in rows if not r.get("top"))]

    def search_later(self, term: str) -> None:
        async def look() -> None:
            rows = await self.search(term)
            if self._asked is not mark:
                return  # inzwischen wurde etwas anderes gesucht
            what = "eigene Playlists" if term == MINE else f"Treffer für „{term}“"
            self.listing = {"text": f"{len(rows) or 'Keine'} {what}", "rows": rows}

        mark = self._asked = object()
        self.listing = {"text": "Sucht …", "rows": []}
        self.later(look())

    def later(self, work: Coroutine[Any, Any, Any]) -> None:
        """openHAB wartet nur 3 Sekunden, beim ersten Mal startet aber erst der Browser."""

        async def run() -> None:
            try:
                await work
            except PlayerError as exc:
                self.listing = {**self.listing, "text": str(exc)}

        job = asyncio.create_task(run())
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    async def item(self, kind: str, item: str, choice: str | None = None) -> dict[str, Any]:
        """Ein Treffer aus der Suche."""
        await self.player.play(kind, item, False, self._output(choice))
        return self._started()

    async def url(self, url: str, title: str, choice: str | None = None) -> dict[str, Any]:
        """Ein Radiosender."""
        await self.player.play_url(url, title, self._output(choice))
        return self._started()

    async def control(self, action: str) -> dict[str, Any]:
        was = self.player.playing
        await self.player.control(action)
        return self._started() if action == "play" and not was else self.status()

    def config(self) -> dict[str, Any]:
        return asdict(self.store.config) | {"error": self.store.error}
