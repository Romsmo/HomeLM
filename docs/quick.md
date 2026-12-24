# Quick-Response: sofort reagieren, ohne KI

Cat antwortet in drei Stufen (Aufbau: `docs/reflex.md`, alle Befehle: `docs/befehle.md`):

1. **Quick-Response:** feste Sätze und klar erkannte Befehle. Die Aktion läuft sofort, ohne Modell und ohne Internet.
2. **Lokales Modell**, wenn Stufe 1 den Satz nicht vollständig versteht.
3. **Claude**, wenn das lokale Modell nicht weiterkommt (`docs/claude.md`).

Eingestellt wird alles in der Verwaltung unter **Quick-Response**. Das Feld "Satz ausprobieren" zeigt, welche Stufe einen Satz beantworten würde, ohne etwas zu schalten.

## Eigene Sätze

Ein Eintrag besteht aus Sätzen, Antworten und, wenn du willst, Aktionen (dieselben Schritte wie bei Skills, `docs/skills.md`).

| Schreibweise | Bedeutung |
|---|---|
| `Filmabend` | genau dieser Satz, "Cat", "bitte" und Ähnliches darf dabeistehen |
| `(starte\|spiel) das Quiz` | eins von beiden |
| `Wirf [einen] Würfel` | "einen" darf fehlen |
| `{zahl}`, `{text}`, `{geraet}`, `{raum}` | Angabe, in Antworten und Schritten wieder einsetzbar, bei mehreren `{zahl2}` |

- Ein Satz muss ganz passen. Kleine Hörfehler sind erlaubt, aber nie bei Zahlen und Wörtern wie "an" und "aus".
- Mehrere Antworten wechseln sich ab. Klappt eine Aktion nicht, sagt Cat das statt der Antwort.
- Jeder Satz gehört nur einem Eintrag oder Skill. "Ja", "Stopp" und Ähnliches sind für Rückfragen reserviert.
- Eigene Sätze gehen vor den eingebauten.

## Eingebaut

Alle Befehle mit Beispielen: `docs/befehle.md`. Geräte schalten ("Mach das Licht in der Küche aus", "Rollo Büro auf 50 Prozent", "Alle Lichter aus"), Zustände abfragen, Uhrzeit, Rechnen, Wetter, Timer, Listen, Durchsagen, Szenarien, Rückgängig. Manche Bereiche lassen sich abschalten, dann übernimmt die KI. Zeiten, Listen und Rückgängig bleiben fest, weil sie stimmen müssen.

Bei Geräten gilt: Jedes Wort muss verstanden sein. Bleibt etwas übrig ("wenn es regnet"), entscheidet das Modell. Kommen mehrere Lampen, Rollläden oder Heizungen infrage, fragt Cat, welche gemeint ist. Türen, Schlösser und Garagen schaltet dieser Weg nie.

## Natürlich klingende Antworten

Mit "KI schreibt weitere Antworten dazu" formuliert das lokale Modell deine Antworten um, wenn es gerade nichts zu tun hat (höchstens sechsmal am Tag). Niemand wartet darauf. Eine Formulierung zählt nur, wenn sie dieselben Platzhalter enthält und nichts anderes behauptet. In der Verwaltung kannst du jede wieder löschen, sie kommt dann nicht zurück.

## Mit Claude bauen

Im Chat beschreibst du, was passieren soll. Claude schlägt Einträge und Python-Skripte vor, Cat prüft sie und spielt sie ohne echtes Schalten durch. Fehler gehen zurück an Claude, höchstens drei Runden. **Gespeichert wird erst, wenn du auf "Übernehmen" klickst.**

Jede Nachricht zählt als eine Frage im Tageslimit. Claude bekommt dieses Gespräch, die Gerätenamen, die vorhandenen Einträge und Skripte, aber keinen anderen Chat und keine Notizen.

## Aufbau

| Datei in `backend/src/cat/quick/` | Aufgabe |
|---|---|
| `patterns.py` | Satzmuster lesen und vergleichen |
| `house.py`, `wording.py` | Geräte schalten und abfragen, Umschreibungen vereinfachen |
| `replies.py` | Antworten abwechseln, neue prüfen und dazuschreiben |
| `check.py` | prüft einen Eintrag vor dem Speichern |
| `coach.py`, `prompts.py` | Chat mit Claude |
| `service.py`, `store.py` | Zusammenspiel, `data/quick.json` |

Schnittstelle: `/api/quick`, `/api/quick-chat` (`api_quick.py`). Ausschalten: `CAT_QUICK=false` oder in den Einstellungen.
