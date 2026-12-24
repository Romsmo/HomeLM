# Musik: Cat als Fernbedienung für den Musik-Player

Apple Music spielt der **Musik-Player**, eine eigene Anwendung in `music-player/`. Er läuft ohne Cat, hat eine eigene Webseite und erscheint in openHAB als Player. Anmeldung bei Apple, Anlagen und Standardausgabe stehen nur dort: `music-player/README.md`.

Cat steuert ihn von außen. Fällt Cat aus, spielt die Musik weiter. Fällt der Player aus, sagt Cat das, alles andere läuft normal.

## Sätze

| Satz | Wirkung |
|---|---|
| "Spiel Bohemian Rhapsody von Queen" | Titel |
| "Spiel Queen", "Spiel was von Queen" | Musik des Künstlers |
| "Spiel das Album Thriller", "Spiel meine Playlist Sport" | Album, Playlist (auch gemischt: "... zufällig") |
| "Spiel Musik", "Spiel ruhige Musik" | persönliches Radio, Stimmung |
| "Spiel Queen auf dem Echo", "... auf der Anlage", "... auf dem Yamaha" | für dieses eine Mal woanders |
| "Pause", "Weiter", "Nächstes Lied", "Lauter", "Stopp" | gilt der Musik, wenn welche läuft |
| "Was läuft gerade?" | Titel und Künstler |
| "Such Lieder von Queen", "Such Queen bei Apple Music" | liest vier Treffer vor, danach "Spiel Nummer zwei" (3 Minuten lang) |
| "Welche Playlists habe ich?" | eigene Playlists |

Die Musikkarte hat eine Suche mit allen Treffern und eine Liste aller eigenen Playlists. Ein Klick spielt.

Die Sätze laufen fest vor dem Modell. Spricht jemand mit dem Echo, wird die Musik auf der Anlage so lange leiser. Radiosender laufen über dieselbe Ausgabe wie die Musik.

## Musik auf dem Echo

Ist im Player "Auf dem Echo" gewählt, schaltet Cat den Ton dort ein: auf dem Echo, mit dem gesprochen wird. Startet jemand die Musik auf der Seite des Players oder in openHAB, nimmt Cat den Echo vom letzten Mal, sonst den ersten verbundenen.

## Verbinden

Der Player zeigt unter "Fernsteuern" die Zeile für die `.env` von Cat:

```
CAT_MUSIC_URL=http://musik-player:8098
```

Danach Cat neu starten. Beide Container sind im Netz `docker_proxy`.
