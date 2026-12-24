"""Der Musik-Player in openHAB, über dessen HTTP-Binding.

openHAB fragt jeden Wert einzeln als Text ab, dafür braucht es kein eigenes Add-on und keine
weitere Transformation. Die beiden Dateien unten legt der Nutzer in den
Ordner `conf` von openHAB.
"""

from typing import Any

from musicplayer.store import MusicConfig

BASE = "/openhab"
PLAYER = {"PLAY": "play", "PAUSE": "pause", "NEXT": "next", "PREVIOUS": "previous"}
TEXTS = ("title", "artist", "album", "artwork")


def value(field: str, status: dict[str, Any]) -> str | None:
    """Der Zustand eines Kanals als Text, None wenn es den Kanal nicht gibt."""
    if field == "player":
        return "PLAY" if status["playing"] else "PAUSE"
    if field == "volume":
        return str(round(status["volume"] or 0))
    if field == "output":
        return str(status["output"])
    if field in TEXTS:
        return str(status.get(field) or "")
    return None


def things(base_url: str, token: str) -> str:
    def text(channel: str, label: str) -> str:
        return f'    Type string : {channel} "{label}" [ stateExtension="/{channel}", mode="READONLY" ]'

    command = "?value=%2$s"
    rows = [
        "// Vom Musik-Player erzeugt. Das Token gilt nur für openHAB.",
        f'Thing http:url:musikplayer "Musik-Player" [ baseURL="{base_url}{BASE}", refresh=5,',
        f'  headers="Authorization=Bearer {token}", commandMethod="POST", contentType="text/plain" ] {{',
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
        f'    Type string : wish "Musikwunsch" [ commandExtension="/wish{command}", mode="WRITEONLY" ]',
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
        f'String Musikplayer_Ausgabe "Ausgabe [%s]" (Musikplayer) ["Control"] {{ channel="{link}:output", commandDescription=" " [ options="{choices.replace(chr(34), "")}" ] }}',
        f'String Musikplayer_Wunsch "Musikwunsch" (Musikplayer) ["Control"] {{ channel="{link}:wish" }}',
        "",
    ]
    return "\n".join(rows)
