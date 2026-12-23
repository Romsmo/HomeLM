# Echo Dot (5. Generation) als Satellit

Ein Echo Dot der 5. Generation (Codename `cannoli`, ohne Uhr) wird mit [techo5-dot](https://github.com/HuskerMinion/techo5-dot) von Alexa befreit und spricht danach nur noch mit Cat. Fire OS bleibt im zweiten Bereich des Geräts erhalten.

```
Echo Dot: Mikrofone, Wake-Word, Lautsprecher (techo5, ESPHome-Schnittstelle, Port 6053, verschlüsselt)
   ^ Cat verbindet sich zum Gerät und empfängt Sprache
   v das Gerät holt Cats Antwort als WAV unter http://192.168.0.10:8090/api/esphome/audio/<Zufallszahl>.wav
Cat: Whisper, Dialog, Piper (wie bei jedem anderen Satelliten)
```

Cat übernimmt die Rolle, die sonst Home Assistant hat. **Home Assistant wird nicht gebraucht und darf nicht gleichzeitig mit dem Gerät verbunden sein:** Es bedient immer nur einen Sprachassistenten.

## Was geprüft ist, und was nicht

- **Geprüft:** Gespräch, Rückfrage, Abbrechen, Durchsage, Einstellungen, Wake-Word-Wechsel, Wiederverbindung und falscher Schlüssel gegen eine simulierte Gegenstelle, die techo5s eigenen Protokoll- und Abspielcode benutzt. Dazu Tests im Repo (`backend/tests/test_esphome.py`) mit einem nachgebauten Gerät.
- **Am echten Gerät (2026-12-23, techo5 1.0.113):** Verbindung, Aktivierungswort "Alexa", Frage und Antwort. Das Gerät holt den Ton über die Audio-Adresse ab, der Ersatzweg war nicht nötig.
- **Noch nicht geprüft am echten Gerät:** Rückfragen, Abbrechen, Durchsagen, Dauerbetrieb.

## 1. Umbau

**Bis der Umbau fertig ist: das Gerät nicht mit dem WLAN verbinden und nicht in der Alexa-App einrichten.** Sonst holt es sich ein Update, das den Umbau verhindern kann.

Maßgeblich ist die [Installationsanleitung von techo5](https://github.com/HuskerMinion/techo5-dot/blob/main/docs/install-cannoli.md), sie ändert sich oft. Der folgende Überblick (Stand 2026-12-22) ersetzt sie nicht.

**Sie brauchen**

- **USB-Kontakt zur Platine.** Unter dem Gummifuß liegen 3x3 Testpunkte; gebraucht werden D+, D- und GND. Die 5-V-Ader bleibt ab, Strom kommt vom eigenen Netzteil des Dot. Entweder löten oder ohne Löten eine gedruckte Halterung mit Federstiften ([MakerWorld](https://makerworld.com/en/models/3842885-echo-dot-5th-gen-pogo-pin-pin-depth-spacer), [Printables](https://www.printables.com/model/1964766)). Direkt am Computer anschließen, kein USB-Hub.
- **Einen PC mit x86_64.** Zwei Bausteine werden unter Linux oder WSL gebaut. Auf Windows läuft das Installationsprogramm selbst mit dem Python von Windows, nicht in WSL. Das ist nicht der Heimserver: Dort wird für den Umbau nichts gebraucht.
- [firebreak](https://github.com/Gamer92000/firebreak), `uv`, `adb` und `fastboot`, dazu die Ordner `techo5` und `techo5-dot` nebeneinander.

**Ablauf**

1. Vorbereitung nach "Before the first run": `fetch-inputs.py`, das angepasste `wpa_supplicant`, das Root-Dateisystem `techo5-cannoli-rootfs-<Version>.tar.gz` aus dem Release.
2. Probelauf, schreibt nichts: `python3 tools/install-cannoli.py --serial <Seriennummer> --dry-run`
3. Echter Lauf mit `--name "Cat Kueche"` und `--rootfs <Datei>`. Beim ersten Mal entsperrt er das Gerät, legt eine Sicherung an und hält an, damit Sie `cannoli_hwfixup.ko` bauen. Ohne dieses Modul gibt es weder Ton noch Mikrofon. Danach denselben Befehl noch einmal.
4. Zum Starten von techo5 beim Einstecken etwa 10 Sekunden "Lauter" halten. Damit es auch nach einem Stromausfall von selbst startet: `tools/cannoli-boot-default.py --serial <Seriennummer> probe`, dann mit `techo5`.

**Nicht rückgängig zu machen** sind Entsperrung und Update: Ein älteres Fire OS wird auf Build 8349 gehoben, die Version davor ist dann verloren. Unterstützt sind die Builds 8349 und 8888. Ein Gerät mit 8888 muss vorher nach firebreaks Anleitung gerootet werden, wenn es 8888 behalten soll. Bei neueren Builds bricht das Programm ab, ohne zu schreiben. Ein Fehler beim Umbau kann das Gerät unbrauchbar machen.

**Den Ordner `backups/<Seriennummer>/` gut aufheben.** Er ist der Weg zurück, und darin liegt mit `home-assistant.key` der Geräteschlüssel. Dieser Schlüssel gehört nicht in Chats und nicht ins Repo.

## 2. In Cat eintragen

1. Dem Dot im Router eine **feste IP-Adresse** geben.
2. Auf dem Server eintragen. Der Schlüssel wird verdeckt abgefragt:

```bash
cd /srv/homelm
docker compose exec backend python -m cat.esphome.setup kueche-dot Küche 192.168.0.60 --name "Echo Dot Küche"
```

Der Raum muss so heißen wie bei den Geräten, "Licht an" meint dann diesen Raum. Cat verbindet sich nach einigen Sekunden ohne Neustart. Die Sprachfunktion muss an sein (`CAT_VOICE=true`).

Ändern und Entfernen geht in der Verwaltung unter "Satelliten" (`docs/admin.md`) oder über die API (unten). Anlegen geht dort ebenfalls.

**Einstellungen in der `.env`** (normalerweise nichts zu tun)

| Variable | Bedeutung |
|---|---|
| `CAT_ESPHOME` | `false` schaltet die Anbindung ganz ab. |
| `CAT_AUDIO_BASE_URL` | Adresse, unter der das Gerät Cat erreicht. Leer = `http://CAT_BIND_ADDR:CAT_HOST_PORT`. |

## 3. Benutzen

- **Aktivierungswort:** erkennt das Gerät selbst, zur Wahl stehen die mitgelieferten Wörter wie "Okay Nabu", "Hey Jarvis" oder "Computer". **"Hey Cat" gibt es dafür noch nicht**: Es müsste eigens trainiert werden ([Anleitung von techo5](https://github.com/HuskerMinion/techo5/blob/main/docs/training-wake-word.md)), das vorhandene Modell der Pi-Satelliten passt nicht.
- **Rückfragen:** Endet Cats Antwort mit einer Frage, hört das Gerät ohne neues Aktivierungswort weiter zu.
- **Sprachende:** Das Gerät wartet ab Werk 0,6 s Pause ab. Werden Sätze abgeschnitten, diese Einstellung erhöhen (bis 2,0 s).
- **Aktualisieren:** Das Gerät meldet neue techo5-Versionen als Einstellung vom Typ `update`. Installiert wird nur auf Befehl.

## 4. Fehlersuche

| Zeichen | Ursache und Abhilfe |
|---|---|
| "Das Gerät ist nicht erreichbar." | IP-Adresse prüfen. Läuft gerade Fire OS statt techo5? Dann neu einstecken und "Lauter" halten. |
| "Der Geräteschlüssel passt nicht." | Inhalt von `home-assistant.key` neu eintragen. |
| Hört zu, antwortet aber stumm | Das Gerät erreicht die Audio-Adresse nicht. Es fordert dann den Ton über die bestehende Verbindung an; bleibt es stumm, `CAT_AUDIO_BASE_URL` prüfen. |
| Uhrzeit falsch | `CAT_TIMEZONE` in der `.env` prüfen (Standard `Europe/Berlin`), Backend neu erstellen. |
| Reagiert auf das Aktivierungswort mit Fehler | Sprachmodelle noch nicht geladen, oder `CAT_VOICE` ist aus. |

Protokoll: `docker compose logs backend | grep Satellit`

## 5. Sicherheit

- Sprache und Befehle laufen verschlüsselt (Noise, 32-Byte-Schlüssel). Die Schlüssel liegen in `data/config/esphome-keys/`, nur für Cat lesbar (Rechte 600). API, Protokoll und Audit-Log geben sie nie aus.
- Eingetragen werden können nur private IP-Adressen, Audio verlässt das Haus also nicht.
- **Audio-Adresse ohne Login:** Das Gerät kann sich nicht anmelden. Darum hat jede Antwort eine eigene Adresse mit einer 256-Bit-Zufallszahl, die nur über die verschlüsselte Verbindung mitgeteilt wird, einmal funktioniert und nach 60 s verfällt. Alles andere unter `/api/esphome` verlangt die Anmeldung.
- **Cats Antworten selbst gehen im Heimnetz unverschlüsselt (HTTP) zum Gerät.** Wer im selben Netz mitschneidet, kann sie hören.
- Risikostufen und Bestätigungen gelten wie bei jedem Satelliten.

## 6. API (angemeldet)

| Aufruf | Zweck |
|---|---|
| `GET /api/esphome` | alle Geräte mit Zustand |
| `POST /api/esphome` | anlegen: `id`, `name`, `room`, `host`, `port`, `key` |
| `PATCH`, `DELETE /api/esphome/{id}` | ändern (auch `key`), entfernen |
| `PUT /api/esphome/{id}/wake-words` | `{"active": ["okay_nabu"]}` |
| `GET /api/esphome/{id}/entities` | Einstellungen und Messwerte des Geräts |
| `POST /api/esphome/{id}/entities/{key}` | `{"value": ...}`; `key` ist eine undurchsichtige Zeichenkette |
| `POST /api/esphome/{id}/announce` | `{"text": "..."}` als Durchsage |

Werte je Typ: `switch` wahr/falsch, `number` Zahl, `select` Text aus `options`, `button` leer, `media_player` z. B. `{"volume": 0.4}`, `update` `"install"` oder `"check"`.

## 7. Zurück

- **Nur Cat:** Gerät entfernen oder `CAT_ESPHOME=false` setzen und das Backend neu erstellen.
- **Gerät:** Beim Einstecken startet ohne Taste Fire OS (nach `cannoli-boot-default.py` umgekehrt mit "Lauter"). Das ist ein gerootetes Fire OS, nicht der Auslieferungszustand; den Weg dorthin beschreibt firebreak.
