# Alltagsfunktionen (Timer, Wecker, Listen, Durchsagen ...)

Alles hier läuft ohne Sprachmodell: sofort und exakt. Cat erkennt die Sätze an festen Mustern (Paket `backend/src/cat/assistant/`). Passt ein Satz nicht sicher, geht er wie bisher an das Modell. Das Modell kann umständliche Sätze über das Werkzeug `assistant` in einen klaren Befehl umschreiben.

`CAT_ASSISTANT=false` schaltet alles ab.

## Was du sagen kannst

| Bereich | Beispiele |
|---|---|
| Timer | "Stell einen Pizza-Timer auf 12 Minuten", "Wie lange läuft der Pizza-Timer noch?", "Verlängere den Timer um 2 Minuten", "Pausiere den Timer", "Lösch alle Timer" |
| Wecker | "Weck mich morgen um halb sieben", "Stell den Wecker auf 6:30 jeden Werktag", "Verschieb den Wecker um 7 auf 8 Uhr", "Welche Wecker sind gestellt?" |
| Klingeln | "Stopp", "Schlummern" (9 Minuten), "Noch 5 Minuten" |
| Erinnerungen | "Erinnere mich um 18 Uhr daran, dass ich den Müll rausbringen muss", "Welche Erinnerungen habe ich?" |
| Listen | "Setz Milch und Brot auf die Einkaufsliste", "Streich Brot von der Einkaufsliste", "Was steht auf der Aufgabenliste?", eigene Listen wie "Urlaubsliste" |
| Später schalten | "Mach das Licht im Flur in 10 Minuten aus", "Fahr die Markise um 20 Uhr ein", "Was ist geplant?" |
| Durchsagen | "Sag in der Küche, dass das Essen fertig ist", "Durchsage: Wir fahren los" (alle Räume außer deinem) |
| Nicht stören | "Nicht stören bis 16 Uhr", "Nicht stören aus". Gilt für Durchsagen und Ansagen von Skills. Wecker, Timer und Erinnerungen kommen trotzdem. |
| Lautstärke (Echo) | "Lauter", "Viel leiser", "Das ist zu laut", "Lautstärke 5", "Volle Lautstärke", "Stumm", "Ton an", "Leiser in der Küche", "Überall leiser" |
| Stopp und Pause (Echo) | "Stopp", "Aus", "Sei still", "Pause", "Weiter" (nach einer Pause), "Nächstes Lied" |
| Klang und Mikrofon (Echo) | "Mehr Bass", "Höhen auf 3", "Sprich deutlicher", "Mikrofon aus" |
| Radio (Echo) | "Spiel Radio Bremen", "Radio aus", "Mach das Radio in 30 Minuten aus" |
| Geräusche (Echo) | "Spiel Regengeräusche", "Meeresrauschen", "Kaminknistern", "Geräusche aus" |
| Auskunft | Uhrzeit (auch "in New York"), Datum, Kalenderwoche, Tage bis zu einem Datum, Feiertage, Rechnen, Prozent, Umrechnen, Würfeln, Münze |
| Wetter | "Regnet es morgen?", "Brauche ich einen Schirm?", "Wann geht die Sonne unter?", bis 7 Tage |
| Nachrichten | "Lies die Nachrichten vor" |
| Kalender | "Welche Termine habe ich morgen?", "Trag am Montag um 9 Uhr Zahnarzt in den Kalender ein", "Verschieb den Zahnarzt auf Dienstag", "Lösch den Termin Zahnarzt" |
| Überblick | "Was steht heute an?", "Tagesüberblick" |
| Wiederholen | "Was hast du gesagt?" |

Timer, Wecker, geplante Schaltungen und Listen erscheinen als Karten im Arbeitsraum und lassen sich dort löschen und ergänzen. Klingelt etwas, zeigt jeder offene Browser (auch das Handy) einen Stopp-Knopf.

## Befehle an den Echo selbst

Sie gelten für den Echo, an dem du sprichst, und kommen nie beim Sprachmodell an.

- **"Stopp" und Rollläden:** Ist in den letzten 75 Sekunden ein Rollladen losgefahren, hält "Stopp" ihn an. Sonst beendet es den Ton am Echo.
- **"Aus" allein** meint den Ton. "Mach das aus" oder "Licht aus" meint weiter ein Gerät.
- **Freie Formulierungen** ("Das dröhnt ja in den Ohren") versteht das lokale Modell, notfalls Claude. Es gibt einen der Befehle oben an den Echo zurück (Werkzeug `echo`). Das dauert so lange wie jede andere Frage an das Modell.
- **"Mikrofon aus"** lässt sich nicht per Sprache zurücknehmen, nur mit der Taste am Echo oder in der Verwaltung.
- Neustart, Updates und Fernzugriff des Echos sind absichtlich nicht per Sprache erreichbar.

## Wo es klingelt

- **Echo Dot im selben Raum:** Er klingelt selbst. "Stopp", das Aktivierungswort oder die Taste beenden es. Laufende Timer zeigt er am Lichtring.
- **Pi-Satellit:** Cat wiederholt die Ansage, bis jemand "Stopp" sagt (höchstens 20 Mal).
- **Im Browser gestellt:** Es klingelt auf allen verbundenen Lautsprechern.
- **Kein Lautsprecher verbunden:** Der offene Browser gibt den Ton, höchstens 2 Minuten. Ist keiner offen, bleibt es still.

**Verlass dich nicht allein auf Cat, wenn du pünktlich raus musst:** Ist der Server aus oder das WLAN weg, klingelt kein Wecker. War Cat bei Fälligkeit länger als 5 Minuten aus, steht nur noch ein Hinweis im Chat, und geplante Schaltungen werden nicht nachgeholt.

## Einschalten, was Daten aus dem Internet holt

Diese Teile sind ab Werk aus. Du trägst die Zeilen selbst in die `.env` auf dem Server ein und erstellst das Backend neu.

- **Nachrichten:** `CAT_NEWS=true`. Cat holt den RSS-Feed von tagesschau.de, anderer Feed über `CAT_NEWS_URL`. Der Anbieter sieht deine Internet-Adresse.
- **Radio:** `CAT_RADIO=true`. Die Sendersuche fragt radio-browser.info nach dem genannten Namen, der Echo verbindet sich dann direkt mit dem Sender. Eigene Sender gehen vor und brauchen keine Suche: `data/config/radio.yaml`, eine Zeile je Sender (`Name: https://.../stream.mp3`, MP3 oder Ogg).

## Kalender

Der Familienkalender läuft über openHAB: `docs/kalender.md`. Der direkte Weg hier ist die Alternative ohne openHAB.

Cat spricht CalDAV, also auch mit deiner Nextcloud. Am Server der Nextcloud wird nichts geändert.

1. In Nextcloud unter "Einstellungen", "Sicherheit" ein App-Passwort für Cat erzeugen.
2. In der `.env` eintragen: `CAT_CALDAV_URL` (`https://<nextcloud>/remote.php/dav/calendars/<benutzer>/`), `CAT_CALDAV_USER`, `CAT_CALDAV_PASSWORD`.
3. Soll Cat auch eintragen dürfen: `CAT_CALDAV_WRITE=true`, bei mehreren Kalendern dazu `CAT_CALDAV_CALENDAR` (Teil der Adresse, z. B. `personal`).

Serientermine liest Cat, trägt sie aber nicht ein und ändert sie nicht.

## Abgleich mit Alexa

Stand der Recherche: Dezember 2026.

| Alexa kann | Cat |
|---|---|
| Smart Home, Szenen, Gruppen | schon vorhanden (`docs/devices.md`) |
| Timer, Wecker, Erinnerungen, Schlummern | neu |
| Einkaufs-, Aufgaben- und eigene Listen | neu |
| Durchsagen, Nicht stören, Lautstärke, Wiederholen | neu |
| Geräte zeitversetzt schalten | neu |
| Uhrzeit, Datum, Rechnen, Umrechnen, Würfeln | neu (vorher über das Modell, langsam und ungenau) |
| Wetter | erweitert auf 7 Tage und gezielte Fragen |
| Nachrichten, Radio, Sleeptimer, Einschlafgeräusche | neu (Nachrichten und Radio erst einschalten) |
| Kalender | neu (CalDAV) |
| Routinen, eigene Skills | Skills (`docs/skills.md`), mündlich beschrieben |
| Wissen, Unterhaltung, Witze, Geschichten | schon vorhanden (lokales Modell, sonst Claude) |
| Rückfragen ohne Aktivierungswort, Stimmen erkennen, Gedächtnis | schon vorhanden |
| Musik | Apple Music über den Musik-Player (`docs/music.md`), vom Handy per AirPlay oder Bluetooth direkt auf den Echo Dot |

**Bewusst nicht gebaut**

| Alexa kann | Warum nicht |
|---|---|
| Einkaufen und Pakete bei Amazon, Fahrten, Lieferdienste, Tische reservieren | braucht Verträge und Schnittstellen dieser Anbieter |
| Spotify, Amazon Music, Hörbücher | braucht ein kostenpflichtiges Konto und eine eigene Anbindung |
| Telefonieren, Nachrichten, Reinrufen in andere Räume | braucht Telefonanschluss oder mehrere Echos |
| Alarm bei Glasbruch, Fernsehen steuern, Kameras zeigen | dafür fehlen Geräte oder ihre Anbindung |
| Flüstermodus | die Stimme von Cat kann nicht flüstern |
| Währungen, Verkehr, Sportergebnisse | bräuchten weitere Dienste im Internet. Claude kann dazu nur ohne aktuelle Zahlen antworten. |

Quellen: [303 Alexa-Befehle bei home&smart](https://www.homeandsmart.de/alle-wichtigen-alexa-befehle-im-ueberblick-443227), [Funktionen von Alexa+ bei Amazon](https://www.aboutamazon.com/news/devices/new-alexa-top-features), [techo5](https://github.com/HuskerMinion/techo5)

## Aufbau

| Datei | Aufgabe |
|---|---|
| `service.py` | Reihenfolge, Rückfragen (60 Sekunden je Gerät), Werkzeug, Karten, Tagesüberblick |
| `clock.py`, `time_talk.py`, `later_talk.py` | Zeitgeber und Klingeln, Sprache dazu, geplante Schaltungen |
| `lists.py`, `quick.py`, `weather_talk.py`, `news.py`, `radio.py`, `caldav.py` | je ein Bereich |
| `house_talk.py`, `speakers.py` | Durchsagen, Radio, verbundene Lautsprecher |
| `echo_words.py`, `echo_talk.py` | Befehle an den Echo selbst: verstehen und ausführen |
| `timeparse.py`, `words.py` | deutsche Zeitangaben und Zahlen |

Gespeichert wird in `data/clock.json`, `data/lists.json` und `data/do-not-disturb.json`. Jede Aktion steht im Audit-Log (`assistant.*`).

**Aus anderem Code etwas sagen:** `await state.announce(text, raum)` spricht im Raum (ohne Raum überall), schreibt es in den Chat und kehrt sofort zurück.
