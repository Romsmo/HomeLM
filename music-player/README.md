# Musik-Player

Apple Music auf dem eigenen Server: abspielen über eine Anlage mit AirPlay (zum Beispiel einen Yamaha) oder über einen Echo Dot, steuern über die Webseite, openHAB oder Cat. Eigene Anwendung mit eigenen Daten, nur im Heimnetz.

## So funktioniert es

Apple bietet für Linux keine Anbindung an. Im Container läuft darum Google Chrome mit Apples eigener Webseite (`music.apple.com`), ohne Bildschirm. Der Player bedient sie, nimmt den Ton ab und schickt ihn weiter:

- **an die Anlage** per AirPlay (`pyatv`, Ton als ALAC). Lautstärke und Zustand eines Yamaha kommen über MusicCast.
- **an den Echo** als MP3-Stream. Eingeschaltet wird er dort von Cat, ohne Cat bleibt der Echo still.

Der Kopierschutz bleibt, wie er ist: Chrome spielt die Musik so ab wie an jedem PC.

**Grenzen:** Apple sagt nicht zu, dass die Webseite so genutzt werden kann. Ändert Apple sie, kann die Musik ausfallen, bis der Player angepasst ist. Es läuft immer nur eine Musik zur selben Zeit.

## Einrichten auf dem Server

Der Player ist ein Compose-Modul in `/srv/docker` im Netz `docker_proxy`:

| Datei | Ort auf dem Server |
|---|---|
| dieser Ordner | `/srv/docker/musik` |
| `compose.musik.yaml` | `/srv/docker/compose.musik.yaml`, angehängt an `COMPOSE_FILE` in `/srv/docker/.env` |

Alles in einem Schritt, mit Anlage und openHAB: `bash install.sh alles <Adresse der Anlage> <Name>`.

Danach auf der Webseite `http://192.168.0.10:8098`:

1. **Anlage hinzufügen:** Name, Adresse im Heimnetz (im Router fest vergeben), Startlautstärke und höchste Lautstärke.
2. **Wo Musik läuft:** Echo oder Anlage. Mit der Anlage ist der Echo nur zum Sprechen da.
3. **Bei Apple anmelden:** Die Seite zeigt Apples Anmeldung im Browser auf dem Server. Passwort und Code werden nicht gespeichert oder protokolliert.
4. **Fernsteuern:** zeigt die Angaben für openHAB und Cat.

Die Anmeldung bei Apple liegt als Browserprofil im Volume `musik-data`. Wer es lesen kann, kann das Apple-Music-Konto benutzen.

## openHAB

Nötig ist nur das HTTP-Binding. Zwei Dateien von der Webseite anlegen:

- `conf/things/musikplayer.things`
- `conf/items/musikplayer.items`

Danach gibt es die Gruppe `Musikplayer` mit Player, Lautstärke, Titel, Interpret, Album, Cover, Ausgabe, Musikwunsch, Suche, Trefferliste und Auswahl. openHAB fragt alle 5 Sekunden nach.

Für die Oberfläche liegen in `musicplayer/ui/` ein Widget und eine Seite. Die Texte zeigt auch die Webseite des Players unter "Fernsteuern":

1. Entwicklerwerkzeuge, Widgets, Plus: alles durch `widget.yaml` ersetzen, speichern.
2. Einstellungen, Seiten, Plus, Layout: Page ID `Apple_Player` eintragen, im Reiter "Code" alles durch `page.yaml` ersetzen, speichern.

Das Widget `Apple_Music_Player` passt auch auf jede andere Seite. Seiten und Widgets kann openHAB 4 nicht aus dem Ordner `conf` laden, darum dieser Weg.

## Netz

| Port | Wer |
|---|---|
| 8098 an `192.168.0.10` | Webseite im Heimnetz |
| 8098 im Docker-Netz und an `127.0.0.1` | Cat und openHAB (läuft im Netz des Servers) |
| UDP 6001 und 6002 | Rückkanal von AirPlay: Die Anlage fragt nach der Uhrzeit und nach verlorenen Paketen. Nur offen, solange Musik auf einer Anlage läuft |

Nach draußen spricht der Player mit Apple. **Kein Passwort:** Wer im Heimnetz ist, kann alles bedienen, auch die Anmeldung bei Apple öffnen und abmelden. Das Bild des Browsers gibt es nur, solange niemand angemeldet ist. Von außen ist nichts erreichbar, solange der Router Port 8098 nicht weiterleitet und im Caddyfile kein Block dafür steht. Anfragen von öffentlichen Adressen und von fremden Webseiten lehnt der Player zusätzlich ab.

**Kein https:** Was bei der Apple-Anmeldung getippt wird, geht im Heimnetz unverschlüsselt vom Browser zum Server, von dort verschlüsselt zu Apple.

Speicher: höchstens 700 MB, gemessen rund 345 MB mit Apples Seite ohne Musik. Chrome startet erst mit der Musik und schließt nach 15 Minuten ohne Musik.

## Wenn etwas nicht geht

- **Nicht angemeldet:** Anmeldung bei Apple noch einmal öffnen.
- **Anlage bleibt stumm:** Adresse prüfen, dann bei der Anlage eine andere "Verbindung" wählen.
- **"Von hier aus geht das nicht":** Die Seite nur über die Adresse aus `MUSIK_ADRESSE` in `compose.musik.yaml` öffnen.
- **Wieder entfernen:** `docker compose rm -sf musik-player`, das Modul aus `COMPOSE_FILE` nehmen, in openHAB die zwei Dateien löschen. Das Volume bleibt, bis man es selbst löscht.

## Entwickeln

`uv run pytest`, `uv run ruff check .`. Der Test mit echtem Chrome entfällt, wenn Chrome oder PulseAudio fehlen.
