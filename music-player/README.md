# Musik-Player

Apple Music auf dem eigenen Server: abspielen über eine Anlage mit AirPlay (zum Beispiel einen Yamaha) oder über einen Echo Dot, steuern über die Webseite, openHAB oder Cat. Eigene Anwendung mit eigenem Passwort und eigenen Daten.

## So funktioniert es

Apple bietet für Linux keine Anbindung an. Im Container läuft darum Google Chrome mit Apples eigener Webseite (`music.apple.com`), ohne Bildschirm. Der Player bedient sie, nimmt den Ton ab und schickt ihn weiter:

- **an die Anlage** per AirPlay (`pyatv`, Ton als ALAC). Lautstärke und Zustand eines Yamaha kommen über MusicCast.
- **an den Echo** als MP3-Stream. Eingeschaltet wird er dort von Cat, ohne Cat bleibt der Echo still.

Der Kopierschutz bleibt, wie er ist: Chrome spielt die Musik so ab wie an jedem PC.

**Grenzen:** Apple sagt nicht zu, dass die Webseite so genutzt werden kann. Ändert Apple sie, kann die Musik ausfallen, bis der Player angepasst ist. Es läuft immer nur eine Musik zur selben Zeit.

## Einrichten auf dem Server

Der Player ist ein Compose-Modul in `/srv/docker`, hinter Caddy im Netz `docker_proxy`:

| Datei | Ort auf dem Server |
|---|---|
| dieser Ordner | `/srv/docker/musik` |
| `compose.musik.yaml` | `/srv/docker/compose.musik.yaml`, angehängt an `COMPOSE_FILE` in `/srv/docker/.env` |
| `Caddyfile.musik` | an das Caddyfile angehängt (mit `>>`, nicht mit `sed -i`) |

Alles in einem Schritt, mit Anlage und openHAB: `bash install.sh alles <Adresse der Anlage> <Name>`.

Danach auf der Webseite:

1. **Passwort festlegen.** Dafür braucht es einmal den Einrichtungscode aus `docker compose logs musik-player`.
2. **Anlage hinzufügen:** Name, Adresse im Heimnetz (im Router fest vergeben), Startlautstärke und höchste Lautstärke.
3. **Wo Musik läuft:** Echo oder Anlage. Mit der Anlage ist der Echo nur zum Sprechen da.
4. **Bei Apple anmelden:** Die Seite zeigt Apples Anmeldung im Browser auf dem Server. Passwort und Code werden nicht gespeichert oder protokolliert.
5. **Fernsteuern:** zeigt die Angaben für openHAB und Cat.

Die Anmeldung bei Apple liegt als Browserprofil im Volume `musik-data`. Wer es lesen kann, kann das Apple-Music-Konto benutzen.

## openHAB

Nötig ist nur das HTTP-Binding. Zwei Dateien von der Webseite anlegen:

- `conf/things/musikplayer.things` (enthält ein Token, das nur für openHAB gilt)
- `conf/items/musikplayer.items`

Danach gibt es die Gruppe `Musikplayer` mit Player, Lautstärke, Titel, Interpret, Album, Cover, Ausgabe und Musikwunsch. openHAB fragt alle 5 Sekunden nach.

## Netz

| Port | Wer |
|---|---|
| 8098, nur im Docker-Netz und an `127.0.0.1` | Caddy, Cat, openHAB (läuft im Netz des Servers) |
| UDP 6001 und 6002 | Rückkanal von AirPlay: Die Anlage fragt nach der Uhrzeit und nach verlorenen Paketen. Nur offen, solange Musik auf einer Anlage läuft |

Nach draußen spricht der Player mit Apple. Die Webseite verlangt https und ein Passwort, nach fünf falschen Versuchen ist eine Minute Pause.

Speicher: höchstens 700 MB, gemessen rund 345 MB mit Apples Seite ohne Musik. Chrome startet erst mit der Musik und schließt nach 15 Minuten ohne Musik.

## Wenn etwas nicht geht

- **Nicht angemeldet:** Anmeldung bei Apple noch einmal öffnen.
- **Anlage bleibt stumm:** Adresse prüfen, dann bei der Anlage eine andere "Verbindung" wählen.
- **Passwort vergessen:** `docker compose exec musik-player rm /data/password.json`, dann `docker compose restart musik-player`. Ein neuer Einrichtungscode steht im Log.
- **Wieder entfernen:** `docker compose rm -sf musik-player`, das Modul aus `COMPOSE_FILE` und den Block aus dem Caddyfile nehmen, in openHAB die zwei Dateien löschen. Das Volume bleibt, bis man es selbst löscht.

## Entwickeln

`uv run pytest`, `uv run ruff check .`. Der Test mit echtem Chrome entfällt, wenn Chrome oder PulseAudio fehlen.
