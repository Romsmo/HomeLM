# Internet: Standort, Lexikon, Websuche

Paket `backend/src/cat/web/`. Ab Werk aus (`CAT_WEB=false`), auf dem Server auf Wunsch des Nutzers an (2026-12-25: "es soll meinen Standort wissen, googeln können und den Zusammenfassungsbeitrag nennen können").

## Was Cat kann

| Frage | Quelle | Was das Haus verlässt |
|---|---|---|
| "Wo wohne ich?" | lokal | nichts |
| "Ich wohne in Hamburg" (gespeichert erst nach dem Ja) | Open-Meteo Geocoding | der genannte Ort |
| "Wie weit ist es nach Berlin?" (Luftlinie, Fahrstrecke geschätzt) | Open-Meteo Geocoding | der genannte Ort, nicht der Wohnort |
| "Wie wird das Wetter in Hamburg?" | Open-Meteo | der genannte Ort |
| "Wie ist der Pollenflug?" (nur Europa und Saison) | Open-Meteo Air Quality | die Koordinaten des Hauses, wie beim Wetter |
| "Wer war Albert Einstein?", "Was ist Photosynthese?" | Wikipedia | der Suchbegriff |
| "Wie alt ist ...", "Wie hoch ist ...", "Wie viele Einwohner hat ..." | Wikidata | der Suchbegriff |
| "Wie hat Bayern gespielt?", "Wie ist die Tabelle?" | OpenLigaDB | nur die Liga |
| "Google mal ...", Börse, Verkehr, Kino, Öffnungszeiten, "Wer ist Bundeskanzler?" | Websuche über Claude | die Frage; der Wohnort nur, wenn sie davon abhängt ("in der Nähe") |

Keiner dieser Dienste braucht ein Konto oder einen Schlüssel. Das Claude-Abo war schon da.

## Wann Cat googelt

1. **Auf Wunsch**, egal wo er im Satz steht (`web/wish.py`): "Wann ist Ostern, google das mal", "Kannst du im Internet nachschauen, wann ...", "Such mir im Netz ...". "Dann google das" meint die Frage davor (bis 10 Minuten alt). Das geht allen anderen Befehlen vor. "Was ist Google?" oder "Das Internet geht nicht" sind kein Suchwunsch.
2. **Von selbst, ohne Modell** (`web/curious.py`): klare Faktenfragen nach Personen, Zahlen, Jahren, Orten, Preisen, für die das Lexikon nichts hat, und alles Tagesaktuelle.
3. **Wenn das Modell aufgibt** oder die Frage abgeben will und sie eine Wissensfrage ist. Aufgaben (Texte, Code, Planen) gehen weiter an Claude ohne Suche.

Nicht gesucht wird bei Gesprächen, Fragen nach dem Warum oder dem Geschmack, bei Geräten, Terminen und Namen aus dem Haushalt und bei abgeschnittenen Sätzen ("Wer hat den"). Dasselbe Ergebnis gilt 20 Minuten und kostet solange keine zweite Suche.

## Reihenfolge und Grenzen

- Das Internet kommt in Stufe 1 **zuletzt**, außer auf ausdrücklichen Wunsch: Geräte, Listen, Rechnen, Musik und alles andere im Haus gehen vor. Persönliche Fragen ("Wer ist Mama?") werden nie nachgeschlagen.
- Findet das Lexikon nichts Passendes oder ist das Internet weg, antwortet wie bisher das lokale Modell.
- Eine Websuche zählt als eine Frage im Tageslimit von Claude (`CAT_CLAUDE_DAILY_LIMIT`). Ist es verbraucht, versucht Cat das Lexikon und sagt sonst, dass die Suche gerade nicht geht.
- Verkehr und Wege: Cat hat keinen Routenplaner. Entfernungen sind Luftlinie, Fahrzeiten grob geschätzt, und das sagt Cat auch.

## Sicherheit

- **Suche und Gedächtnis nie zusammen.** Die Brücke startet Claude bei `web: true` nur mit `WebSearch`, ohne Dateizugriff, ohne Notizen, ohne Chatverlauf und ohne Cats Werkzeuge. Eine präparierte Webseite kann so nichts Privates auslesen und nichts schalten.
- Das Ergebnis wird nur vorgelesen. Es löst keine Befehle aus.
- Jede Websuche und jede Ortsänderung steht im Audit-Log.
- Der Wohnort steht in `data/config/home.json` (gilt vor `CAT_WEATHER_LAT/LON/NAME`), nie im Repo.

## Konfiguration

| Variable | Standard | Bedeutung |
|---|---|---|
| `CAT_WEB` | false | alles auf dieser Seite, außer "Wo wohne ich?" |
| `CAT_CLAUDE_WEB_MODEL` | `haiku` | Modell für die Websuche (schnell reicht, es fasst nur zusammen) |

Einzeln abschalten lässt sich das Gebiet "internet" in der Verwaltung unter den Schnellbefehlen (`docs/quick.md`).
