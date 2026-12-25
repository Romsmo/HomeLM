"""Der Musik-Player in openHAB, über dessen HTTP-Binding.

openHAB fragt jeden Wert einzeln als Text ab, dafür braucht es kein eigenes Add-on und keine
weitere Transformation. Zwei Dateien gehören in den Ordner `conf` von openHAB, dazu gibt es
ein Widget und eine Seite für die Oberfläche (ui/).
"""

import json
from pathlib import Path
from typing import Any

from musicplayer.store import MusicConfig

BASE = "/openhab"
_NAMES = {
    "songs": "Titel", "albums": "Album", "playlists": "Playlist", "artists": "Künstler",
    "stations": "Station",
}  # fmt: skip
PLAYER = {"PLAY": "play", "PAUSE": "pause", "NEXT": "next", "PREVIOUS": "previous"}
UI = Path(__file__).parent / "ui"  # zum Einfügen in openHABs Oberfläche
TEXTS = ("title", "artist", "album", "artwork")


def value(field: str, status: dict[str, Any], listing: dict[str, Any]) -> str | None:
    """Der Zustand eines Kanals als Text, None wenn es den Kanal nicht gibt."""
    if field == "player":
        return "PLAY" if status["playing"] else "PAUSE"
    if field == "volume":
        return str(round(status["volume"] or 0))
    if field == "output":
        return str(status["output"])
    if field == "results":
        rows = [
            {
                "pick": f"{r['kind']}:{r['id']}",
                "title": r["title"],
                "sub": ", ".join(p for p in (_NAMES.get(r["kind"], ""), r["artist"]) if p),
            }
            for r in listing["rows"]
        ]
        return json.dumps({"text": listing["text"], "rows": rows}, ensure_ascii=False)
    if field in TEXTS:
        return str(status.get(field) or "")
    return None


def things(base_url: str) -> str:
    def text(channel: str, label: str) -> str:
        return f'    Type string : {channel} "{label}" [ stateExtension="/{channel}", mode="READONLY" ]'

    command = "?value=%2$s"

    def order(channel: str, label: str) -> str:
        return f'    Type string : {channel} "{label}" [ commandExtension="/{channel}{command}", mode="WRITEONLY" ]'

    rows = [
        "// Vom Musik-Player erzeugt.",
        f'Thing http:url:musikplayer "Musik-Player" [ baseURL="{base_url}{BASE}", refresh=5,',
        '  commandMethod="POST", contentType="text/plain" ] {',
        "  Channels:",
        f'    Type player : player "Steuerung" [ stateExtension="/player", commandExtension="/player{command}",',
        '      playValue="PLAY", pauseValue="PAUSE", nextValue="NEXT", previousValue="PREVIOUS" ]',
        f'    Type dimmer : volume "Lautstärke" [ stateExtension="/volume", commandExtension="/volume{command}",',
        '      onValue="ON", offValue="OFF", increaseValue="INCREASE", decreaseValue="DECREASE" ]',
        text("title", "Titel"),
        text("artist", "Interpret"),
        text("album", "Album"),
        text("artwork", "Cover"),
        f'    Type string : output "Ausgabe" [ stateExtension="/output", commandExtension="/output{command}" ]',
        text("results", "Trefferliste"),
        order("wish", "Musikwunsch"),
        order("search", "Suche"),
        order("pick", "Auswahl"),
        "}",
        "",
    ]
    return "\n".join(rows)


def items(config: MusicConfig) -> str:
    choices = ", ".join(["echo=Echo", *(f'{a.id}="{a.name}"' for a in config.amps)])
    link = "http:url:musikplayer"
    rows = [
        "// Vom Musik-Player erzeugt",
        'Group Musikplayer "Musik-Player" <player> ["Speaker"]',
        f'Player Musikplayer_Steuerung "Steuerung" <player> (Musikplayer) ["Control"] {{ channel="{link}:player" }}',
        f'Dimmer Musikplayer_Lautstaerke "Lautstärke [%d %%]" <soundvolume> (Musikplayer) ["Control", "SoundVolume"] {{ channel="{link}:volume" }}',
        f'String Musikplayer_Titel "Titel [%s]" (Musikplayer) ["Point"] {{ channel="{link}:title" }}',
        f'String Musikplayer_Interpret "Interpret [%s]" (Musikplayer) ["Point"] {{ channel="{link}:artist" }}',
        f'String Musikplayer_Album "Album [%s]" (Musikplayer) ["Point"] {{ channel="{link}:album" }}',
        f'String Musikplayer_Cover "Cover" (Musikplayer) ["Point"] {{ channel="{link}:artwork" }}',
        f'String Musikplayer_Ausgabe "Ausgabe [%s]" (Musikplayer) ["Control"] {{ channel="{link}:output", stateDescription=" " [ options="{choices.replace(chr(34), "")}" ] }}',
        f'String Musikplayer_Wunsch "Musikwunsch" (Musikplayer) ["Control"] {{ channel="{link}:wish" }}',
        f'String Musikplayer_Suche "Suche" (Musikplayer) ["Control"] {{ channel="{link}:search" }}',
        f'String Musikplayer_Treffer "Trefferliste" (Musikplayer) ["Point"] {{ channel="{link}:results" }}',
        f'String Musikplayer_Auswahl "Auswahl" (Musikplayer) ["Control"] {{ channel="{link}:pick" }}',
        "",
    ]
    return "\n".join(rows)
