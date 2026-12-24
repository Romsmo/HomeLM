"""Cats Musik als Player in openHAB, über dessen HTTP-Binding.

openHAB fragt jeden Wert einzeln als Text ab, dafür braucht es kein eigenes Add-on und keine
weitere Transformation. Die beiden Dateien unten legt der Nutzer (oder Cat nach Freigabe) in den
Ordner `conf` von openHAB.
"""

from typing import Any

from cat.music.store import MusicConfig

BASE = "/api/music/openhab"
PLAYER = {"PLAY": "play", "PAUSE": "pause", "NEXT": "next", "PREVIOUS": "previous"}
TEXTS = ("title", "artist", "album", "artwork")


def value(field: str, status: dict[str, Any], playing: bool, volume: float | None, place: str) -> str | None:  # fmt: skip
    """Der Zustand eines Kanals als Text, None wenn es den Kanal nicht gibt."""
    if field == "player":
        return "PLAY" if playing else "PAUSE"
    if field == "volume":
        return str(round(volume or 0))
    if field == "output":
        return place
    if field in TEXTS:
        return str(status.get(field) or "")
    return None


def things(base_url: str, token: str) -> str:
    def text(channel: str, label: str) -> str:
        return f'    Type string : {channel} "{label}" [ stateExtension="/{channel}", mode="READONLY" ]'

    command = "?value=%2$s"
    rows = [
        "// Von Cat erzeugt (docs/music.md). Das Token gilt nur für die Musiksteuerung.",
        f'Thing http:url:catmusic "Cat Musik" [ baseURL="{base_url}{BASE}", refresh=5,',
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
    link = "http:url:catmusic"
    rows = [
        "// Von Cat erzeugt (docs/music.md)",
        'Group CatMusik "Cat Musik" <player> ["Speaker"]',
        f'Player CatMusik_Steuerung "Steuerung" <player> (CatMusik) ["Control"] {{ channel="{link}:player" }}',
        f'Dimmer CatMusik_Lautstaerke "Lautstärke [%d %%]" <soundvolume> (CatMusik) ["Control", "SoundVolume"] {{ channel="{link}:volume" }}',
        f'String CatMusik_Titel "Titel [%s]" (CatMusik) ["Point"] {{ channel="{link}:title" }}',
        f'String CatMusik_Interpret "Interpret [%s]" (CatMusik) ["Point"] {{ channel="{link}:artist" }}',
        f'String CatMusik_Album "Album [%s]" (CatMusik) ["Point"] {{ channel="{link}:album" }}',
        f'String CatMusik_Cover "Cover" (CatMusik) ["Point"] {{ channel="{link}:artwork" }}',
        f'String CatMusik_Ausgabe "Ausgabe [%s]" (CatMusik) ["Control"] {{ channel="{link}:output", commandDescription=" " [ options="{choices.replace(chr(34), "")}" ] }}',
        f'String CatMusik_Wunsch "Musikwunsch" (CatMusik) ["Control"] {{ channel="{link}:wish" }}',
        "",
    ]
    return "\n".join(rows)
