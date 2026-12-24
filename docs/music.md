# Musik: Apple Music auf dem Echo oder über die Anlage

Cat spielt Apple Music mit dem Abo des Nutzers. Ausgegeben wird entweder auf dem Echo Dot, mit dem gesprochen wird, oder per AirPlay auf einer Anlage wie dem Yamaha. Radiosender laufen über denselben Weg.

## So funktioniert es

Apple bietet für Linux keine Anbindung an. Im Container `music` läuft darum Google Chrome mit Apples eigener Webseite (`music.apple.com`), ohne Bildschirm. Cat bedient die Seite, nimmt den Ton ab und schickt ihn weiter:

- **an die Anlage** per AirPlay (`pyatv`, Ton als ALAC). Lautstärke und Zustand eines Yamaha kommen über MusicCast.
- **an den Echo** als MP3-Stream, den er bei Cat abholt.

Der Kopierschutz bleibt, wie er ist: Chrome spielt die Musik so ab wie an jedem PC.

**Grenzen:** Apple sagt nicht zu, dass die Webseite so genutzt werden kann. Ändert Apple die Seite, kann die Musik ausfallen, bis Cat angepasst ist. Es läuft immer nur eine Musik zur selben Zeit. Hörst du gleichzeitig am Handy, kann Apple einen der beiden anhalten (je nach Abo).

## Bedienen

| Satz | Wirkung |
|---|---|
| "Spiel Bohemian Rhapsody von Queen" | Titel |
| "Spiel Queen", "Spiel was von Queen" | Musik des Künstlers |
| "Spiel das Album Thriller", "Spiel meine Playlist Sport" | Album, Playlist (auch gemischt: "... zufällig") |
| "Spiel Musik", "Spiel ruhige Musik" | persönliches Radio, Stimmung |
| "Spiel Queen auf dem Echo", "... auf der Anlage", "... auf dem Yamaha" | für dieses eine Mal woanders |
| "Pause", "Weiter", "Nächstes Lied", "Lauter", "Stopp" | gilt der Musik, wenn welche läuft |
| "Was läuft gerade?" | Titel und Künstler |

Spricht jemand mit dem Echo, wird die Musik so lange leiser, auch auf der Anlage.

## Einrichten

Verwaltung, Seite "Musik":

1. **Anlage hinzufügen:** Name, Adresse im Heimnetz (im Router fest vergeben), Startlautstärke und höchste Lautstärke. Darüber geht Cat nie.
2. **Wo Musik läuft:** Echo oder Anlage. Mit der Anlage als Standard ist der Echo nur zum Sprechen da. Einzelne Echos können abweichen.
3. **Anmeldung öffnen:** zeigt Apples Seite im Browser auf dem Server. Dort Apple-ID, Passwort und den Code eingeben. Das geht nur über die https-Adresse von Cat (`docs/https.md`).

Die Anmeldung liegt danach als Browserprofil in `data/music` auf dem Server. Wer diesen Ordner lesen kann, kann das Apple-Music-Konto benutzen. Passwort und Code speichert oder protokolliert Cat nicht. "Abmelden" beendet die Anmeldung.

## Server

```
CAT_MUSIC_URL=http://music:8098
```

in die `.env`, dann:

```
mkdir -p data/music                 # gehört CAT_UID, wie die anderen Ordner in data/
docker compose --profile music up -d --build music
docker compose up -d cat
```

- **Speicher:** Grenze 1200 MB, 2 Kerne. Chrome startet erst mit der Musik und schließt nach 15 Minuten ohne Musik. Der echte Verbrauch ist auf dem Server zu messen.
- **Netz:** UDP 6001 und 6002 sind der Rückkanal von AirPlay (Uhrzeit, verlorene Pakete). `CAT_MUSIC_UDP_ADDR` bindet sie an eine einzelne Adresse. Sie muss die sein, über die der Server die Anlage erreicht.
- **Neues Ziel im Internet:** `music.apple.com` und Apples Server für Anmeldung und Ton. Der Musikwunsch geht als Suche an Apple.

## openHAB

Ein eigenes Add-on ist nicht nötig, das HTTP-Binding reicht. Die Verwaltung zeigt zwei fertige Dateien:

- `conf/things/catmusic.things` (enthält ein Token, das nur für Musik gilt)
- `conf/items/catmusic.items`

Danach gibt es dort die Gruppe `CatMusik` mit Player (Start, Pause, Vor, Zurück), Lautstärke, Titel, Interpret, Album, Cover, Ausgabe und Musikwunsch. Sie lässt sich in Seiten und Regeln benutzen. openHAB fragt alle 5 Sekunden nach.

## Aufbau

| Teil | Aufgabe |
|---|---|
| `music-player/catmusic/browser.py`, `page.js` | Chrome und Apples Seite bedienen |
| `music-player/catmusic/audio.py` | Ton abnehmen, MP3 für den Echo |
| `music-player/catmusic/airplay.py` | AirPlay senden |
| `music-player/catmusic/musiccast.py` | Yamaha: Lautstärke, Eingang, Zustand |
| `backend/src/cat/music/` | Sätze verstehen, Treffer wählen, Ausgabe bestimmen, openHAB |
| `backend/src/cat/api_music.py` | Schnittstelle für Oberfläche, Echo und openHAB |

Der Player ist nur im Netz der Cat-Container erreichbar und verlangt ein gemeinsames Token (`data/music/api.token`).

## Wenn etwas nicht geht

- **"nicht angemeldet":** Anmeldung in der Verwaltung noch einmal öffnen.
- **Anlage bleibt stumm:** Adresse prüfen, dann unter "Verbindung" einen anderen Weg wählen. "Automatisch" probiert alle nacheinander.
- **Player antwortet nicht:** `docker compose --profile music logs music`.
