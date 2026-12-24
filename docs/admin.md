# Verwaltung: Cat im Browser einrichten

Die Verwaltung ist Teil der Weboberfläche von Cat, mit derselben Anmeldung. Am PC führt der Knopf "Verwaltung" in der Kopfzeile dorthin, am Handy der Eintrag im Menü. Direkt geht es über `#/verwaltung/uebersicht`. Der Aufbau folgt Home Assistant: links die Bereiche, rechts der Inhalt.

Solange die Verwaltung offen ist, hört das Mikrofon im Browser nicht zu. Satelliten sind davon nicht betroffen.

## Seiten

| Seite | Was sie kann |
|---|---|
| Übersicht | Geräte nach Räumen sehen und schalten, dazu eingeschaltete Lichter, unerreichbare Geräte, Satelliten und Claude |
| Geräte | suchen, filtern, umbenennen, Raum zuweisen, weitere Namen, ausblenden, sperren, Nachfrage verlangen, auch für mehrere auf einmal |
| Räume | umbenennen und zusammenlegen (auf einen vorhandenen Namen umbenennen) |
| Szenarien | Szenarien aus openHAB starten |
| Automationen | Regeln aus openHAB ansehen |
| Quick-Response | feste Sätze mit Antwort und Aktion anlegen, eingebaute Antworten einstellen, mit Claude bauen (`docs/quick.md`) |
| Skills | Abläufe anlegen, ändern, starten, abschalten, löschen (`docs/skills.md`) |
| Python-Skripte | kleine Programme für Quick-Responses und Skills schreiben und ausprobieren (`docs/scripts.md`) |

| Musik | Apple Music anmelden, Anlagen und Standardausgabe festlegen, abspielen, Dateien für openHAB (`docs/music.md`) |
| Satelliten | Raspberry Pis und Echo Dots anlegen, umziehen, Durchsage sprechen, Zugang erneuern, entfernen |
| Gelerntes | Kurzbefehle, die Cat gelernt hat |
| Einstellungen | Gerätesteuerung, Sprache, Antworten, Claude, Lernen und Gedächtnis |
| Protokoll | was Cat ausgeführt hat und was hier geändert wurde |
| System | Zustand der Dienste, gesetzte Geheimnisse (nur ja oder nein), Neustart |

Szenarien und Automationen legst du weiter in openHAB an, Cat liest sie nur. Eigene Abläufe in Cat beschreibst du im Gespräch oder baust sie auf der Seite Skills.

## Wo die Änderungen liegen

| Datei in `data/config/` | Inhalt |
|---|---|
| `overrides.json` | Name, Raum und Sperren je Gerät |
| `settings.json` | geänderte Einstellungen |
| `satellites.yaml` | Raspberry-Pi-Satelliten, Token nur als Hash (`docs/satellite.md`) |
| `music.json` | Anlagen und Ausgabe der Musik (`docs/music.md`) |
| `esphome.yaml`, `esphome-keys/` | Echo Dots und ihre Geräteschlüssel (`docs/echo-dot.md`) |

- **openHAB bleibt unverändert.** Namen und Räume gelten nur in Cat.
- **`devices.yaml` bleibt von Hand gepflegt** und wird nie überschrieben. Die Verwaltung legt ihre Änderungen darüber. Ein Gerät hört nach dem Umbenennen auch auf den alten Namen.
- **`settings.json` gilt vor der `.env`.** Wer später einen Wert in der `.env` ändert und keine Wirkung sieht, setzt ihn in der Verwaltung mit dem Pfeil auf den Wert der `.env` zurück.

## Sicherungen

- Änderungen an Geräten machen Cat nur vorsichtiger: Eine Risikostufe lässt sich anheben, aber nicht unter die der Allowlist senken. Türen, Schlösser und Garagen fragen immer nach.
- Die Gerätesteuerung zu lockern (zum Beispiel von "Nur lesen" auf "Alle freigegebenen Geräte") verlangt noch einmal das Passwort.
- Geheimnisse, Netzwerk und Zugriffsregeln stehen nur in der `.env`. Die Verwaltung zeigt höchstens, ob ein Geheimnis gesetzt ist.
- Das Token eines Satelliten ist einmal zu sehen. Ein neues Token trennt den alten Zugang sofort.
- Ist `overrides.json` unlesbar, sind alle Geräte gesperrt. Ist `settings.json` unlesbar, gilt "Nur lesen". Die kaputte Datei wird nicht überschrieben. Reparieren oder löschen, dann Cat neu starten.
- Jede Änderung steht im Protokoll.

## Neustart

Einige Einstellungen gelten erst nach einem Neustart, die Verwaltung zeigt das an. Der Knopf beendet nur den Cat-Prozess, Docker startet ihn neu (`restart: unless-stopped`). Andere Container sind nicht betroffen. Außerhalb eines Containers fehlt der Knopf.

## Schnittstelle

Alles unter `/api/admin/...` und `/api/satellites` verlangt die Anmeldung, Änderungen zusätzlich den passenden Origin (`backend/src/cat/api_admin.py`). Die Einstellungen stehen als Liste `FIELDS` in `backend/src/cat/settings_store.py`. Ein neuer Eintrag dort erscheint von selbst in der Oberfläche.

Echo Dots laufen über `/api/esphome` (`docs/echo-dot.md`).
