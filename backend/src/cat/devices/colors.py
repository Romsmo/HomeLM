"""Lichtfarben: deutsche Namen und ihre Werte (Farbton 0 bis 360, Sättigung 0 bis 100).

Kanonisch heißt der Befehl `color:blau`. Erst das Backend macht daraus Zahlen, denn die Helligkeit
gehört in openHAB zum selben Wert und soll beim Umfärben bleiben.
"""

PREFIX = "color:"

COLORS: dict[str, tuple[int, int]] = {
    "rot": (0, 100),
    "orange": (30, 100),
    "gelb": (55, 100),
    "gruen": (120, 100),
    "tuerkis": (170, 90),
    "cyan": (185, 100),
    "hellblau": (200, 60),
    "blau": (240, 100),
    "lila": (275, 90),
    "violett": (275, 100),
    "pink": (320, 90),
    "rosa": (340, 45),
    "warmweiss": (30, 45),
    "weiss": (40, 12),
    "kaltweiss": (215, 8),
}
_SHOWN = {
    "gruen": "Grün", "tuerkis": "Türkis", "weiss": "Weiß", "warmweiss": "Warmweiß",
    "kaltweiss": "Kaltweiß",
}  # fmt: skip
_ALIASES = {
    "hellgruen": "gruen", "dunkelgruen": "gruen", "dunkelblau": "blau", "dunkelrot": "rot",
    "magenta": "pink", "purpur": "lila", "gold": "gelb", "tageslicht": "kaltweiss",
    "neutralweiss": "weiss", "tageslichtweiss": "kaltweiss", "warmes weiss": "warmweiss",
    "kaltes weiss": "kaltweiss", "warmweis": "warmweiss", "kerzenlicht": "warmweiss",
    "red": "rot", "green": "gruen", "blue": "blau", "yellow": "gelb", "white": "weiss",
    "purple": "lila",
}  # fmt: skip


def color_name(folded: str) -> str | None:
    """Der kanonische Farbname zu einem gefalteten Wort ("tageslicht" -> "kaltweiss")."""
    name = _ALIASES.get(folded, folded)
    return name if name in COLORS else None


def shown(command: str) -> str:
    """Wie die Farbe in einer Antwort heißt."""
    name = command.removeprefix(PREFIX)
    return _SHOWN.get(name, name.capitalize())
