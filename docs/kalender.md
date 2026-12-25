# Familienkalender über openHAB

Der Familienkalender ([kalender.catscastlecloud.de](https://kalender.catscastlecloud.de/)) speichert selbst keine Termine, sie liegen in der Nextcloud. openHAB bekommt dort einen eigenen Zugang, Cat fragt nur openHAB:

```
Apple Kalender  ⇄  Nextcloud (CalDAV)  ⇄  Familienkalender-Website
                        ⇅
                     openHAB  ⇄  Cat
```

Cat kennt also weder Adresse noch Passwort der Nextcloud. Was Cat einträgt, erscheint auf der Website und den Apple-Geräten und umgekehrt.

## Was geht

| Sagen | Was passiert |
|---|---|
| "Welche Termine habe ich morgen?", "Welche Termine haben wir nächste Woche?" | vorlesen |
| "Was steht noch an?", "Was haben wir noch vor?", "Gibt es noch Termine?" | die nächsten zwei Wochen, steht dort nichts, der nächste Termin danach |
| "Was steht im Januar an?", "… bis Mittwoch?", "… in den nächsten drei Wochen?", "Bin ich am Samstag frei?" | der genannte Zeitraum |
| "Wann ist der Zahnarzt?", "Wann muss ich zum Zahnarzt?", "Wann findet das Turnier statt?", "Wie lange noch bis zum Turnier?" | sucht den Titel im nächsten Jahr, "Fußballturnier" findet auch "Turnier Fußball", "Brandel" auch "Brandl", dazu Ort und Beschreibung |
| "Wann war die Impfung?" | sucht im letzten Jahr |
| "Trag am Montag um 15 Uhr Friseur ein", "Neuer Termin: Friseur am Montag um 15 Uhr", "Am Samstag kommt Oma, trag das ein" | eintragen, eine Stunde lang, ohne Uhrzeit ganztägig |
| "Trag am Samstag von 14 bis 18 Uhr Grillen ein", "… für zwei Stunden", "… vom 3. bis 10. August" | eintragen mit Dauer oder über mehrere Tage |
| "Füge einen Termin hinzu" | fragt nach Name und Zeit |
| "Verschieb den Zahnarzt auf Dienstag", "Verschieb den Friseurtermin auf 17 Uhr" | verschieben, Ort und Erinnerungen bleiben |
| "Lösch den Termin Zahnarzt", "Sag den Zahnarzttermin ab" | fragt nach und löscht erst nach "ja" |

"Um drei" ohne Zusatz meint beim Eintragen 15 Uhr, für die Nacht "um drei Uhr früh" sagen. Alle Sätze laufen ohne Sprachmodell. Fragt jemand nach etwas, das nicht im Kalender steht ("Wann ist Goethe geboren?"), gehen Modell und Internet weiter wie bisher.

Serientermine liest Cat, ändert sie aber nicht. Hat jemand den Termin inzwischen geändert, überschreibt Cat nichts.

In openHAB stehen dazu die Items `Familienkalender_Heute`, `_Morgen`, `_Naechster`, `_Naechster_Beginn` und `_Status` für Anzeigen und Regeln. Sie werden alle 10 Minuten und nach jeder Änderung durch Cat aufgefrischt.

## Einrichten

Braucht kein Add-on in openHAB, keinen Neustart von openHAB und keine Änderung an der Nextcloud. Auf dem Server, im Ordner `/srv/homelm`:

1. Zugang holen. Das Skript zeigt einen Link, "Zugriff gewähren" bestätigen, fertig. Das App-Passwort bekommt niemand zu sehen, es liegt nur in `userdata/familienkalender/zugang.properties` (Rechte 600).
   ```bash
   docker exec -i -u openhab docker-openhab-1 bash -s -- https://catscastlecloud.de Familie < openhab/kalender-zugang.sh
   ```
   "Familie" ist der Name des Kalenders. Bestätigen muss ein Konto, das dort schreiben darf.
2. Items und Regel einspielen, openHAB lädt sie sofort:
   ```bash
   docker exec -i -u openhab docker-openhab-1 sh -c 'cat > /openhab/conf/items/familienkalender.items' < openhab/familienkalender.items
   docker exec -i -u openhab docker-openhab-1 sh -c 'cat > /openhab/conf/rules/familienkalender.rules' < openhab/familienkalender.rules
   ```
   `Familienkalender_Status` muss danach "ok" zeigen.
3. In der `.env` von Cat `CAT_CALENDAR_OPENHAB=true` setzen und Cat neu starten.

**Rückweg:** `CAT_CALENDAR_OPENHAB=false`, die beiden Dateien aus `conf` löschen, in Nextcloud unter "Einstellungen", "Sicherheit" den Zugang "Familienkalender (openHAB)" widerrufen.

## Gut zu wissen

- **Wer im Heimnetz ist, kann mitlesen.** openHAB gibt Items auf diesem Server ohne Anmeldung heraus und nimmt Befehle an. Damit kann jedes Gerät im Heimnetz die Termine lesen und über das Anfrage-Item auch ändern, so wie es heute schon Licht und Rollläden schalten kann. Schließen lässt sich das in openHAB mit abgeschalteter "Implicit User Role" und einem Token für Cat (`CAT_OPENHAB_TOKEN`), das betrifft dann aber alle Geräte und Apps.
- Erreichbar ist nur der eine Kalender. Die Regel lässt keine anderen Adressen zu, und den Kalender selbst kann sie nicht löschen.
- openHAB schreibt Item-Änderungen in `events.log`, Termine stehen dort also auch, die Antworten an Cat verpackt.
- Das App-Passwort gilt für das ganze Nextcloud-Konto. Wer es enger will, nimmt ein eigenes Konto in der Gruppe "Familie".
- Zusammenarbeit mit Claude wie bei allen Werkzeugen: Bearbeitet Claude eine Kalenderfrage, sieht es auch die Antwort des Kalenders. Die Sätze oben erledigt Cat selbst.

## Aufbau

| Datei | Aufgabe |
|---|---|
| `openhab/familienkalender.rules` | Zugang, Anzeige-Items, Briefkasten für Cat |
| `openhab/familienkalender.items` | die Items |
| `openhab/kalender-zugang.sh` | App-Passwort über Nextclouds Login Flow v2 holen |
| `assistant/calendar_openhab.py` | HTTP-Transport über die Items `Familienkalender_Anfrage` und `_Antwort` |
| `assistant/calendar_talk.py` | Sätze verstehen: Fragen, Eintragen, "Wann ist …?", und die Antworten |
| `assistant/calendar_edit.py` | verschieben und löschen |
| `assistant/caldav.py` | lesen und eintragen, unverändert auch direkt per CalDAV nutzbar (`docs/assistant.md`) |
