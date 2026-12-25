# Drei Stufen: Aufbau von Cat

Auftrag des Nutzers (2026-12-24): Die erste Stufe soll ohne KI mindestens so viel können und so schnell sein wie Alexa. Kommt sie nicht weiter, antwortet das lokale Modell, danach Claude. Alles in einem Chat, die späteren Stufen kennen den Verlauf.

## Überblick

```
Satz (Chat, Browser-Mikrofon, Echo, Satellit)
  │  Selbstkorrektur ("an, äh nein, aus"), klingelnde Wecker, Lautstärke
  ▼
Stufe 1  reflex/service.py     Millisekunden, ohne Modell, ohne Internet
  │  1. Antwort auf eine offene Rückfrage
  │  2. Skills
  │  3. mehrere Befehle im Satz trennen
  │  4. eigene Quick-Responses, Alltag (Timer, Listen ...), Lernen, Szenarien, Geräte,
  │     Auskünfte, Spiele, Hilfe, feste Antworten
  │  5. Umgangssprache umschreiben und 4. noch einmal
  │  6. Angebot ("Wir brauchen Milch": Soll ich ...?)
  ▼  niemand versteht den Satz vollständig
Stufe 2  lokales Modell        Sekunden, mit Werkzeugen und Notizen
  ▼  Absage, Ausfall, zu schwer, "frag Claude"
Stufe 3  Claude                über das Abo, mit Tageslimit (docs/claude.md)
```

Der Grundsatz der ersten Stufe: **Im Zweifel gibt sie ab.** Sie handelt nur, wenn jedes Wort des Satzes erklärt ist. Türen, Schlösser und Garagen schaltet sie nie.

## Wie Alexa funktioniert

Die Vermutung "Wort-Baustein-System" stimmt für einen Teil. Amazon beschreibt zwei Wege nebeneinander:

1. **Bausteine:** Entwickler geben Beispielsätze mit Lücken an ("schalte {Gerät} ein"). Daraus entstehen Automaten, die genau diese Sätze sicher erkennen.
2. **Statistik:** Modelle raten für alle anderen Sätze Bereich, Absicht und Lücken, und eine weitere Stufe wählt den besten Vorschlag. Dazu kommt ein Umschreiben missverständlicher Sätze und das Übernehmen von Angaben aus dem vorigen Satz.

Alexa ist also keine reine Befehlsliste. Der zweite Weg braucht Trainingsdaten von Millionen Nutzern, die es hier nicht gibt. Home Assistant nutzt für Deutsch nur den ersten Weg.

## Was Cat stattdessen macht

Statt ganzer Sätze liest Cat bei Geräten die **einzelnen Bausteine** in beliebiger Reihenfolge: Richtung, Wert, Gerät, Raum, Menge. So gehen "Mach mal in der Küche das Licht an", "Küche Licht an" und "Das Licht in der Küche kann an", ohne dass jemand jede Fassung aufschreibt. Übrig bleiben darf nichts. "Mach das Licht an, wenn es dunkel wird" geht deshalb weiter.

| Von Alexa übernommen | In Cat |
|---|---|
| Umschreiben | `quick/wording.py` für Geräte, `reflex/rephrase.py` für alles andere. Feste, geprüfte Regeln |
| Angaben übernehmen | "Heller", "Auf 40 Prozent", "Und das Flurlicht auch" gelten dem letzten Gerät (2 Minuten) |
| Nachfragen | "Welches Licht meinst du: Flur, Küche oder alle?" Passt der nächste Satz nicht dazu, ist die Frage vergessen |
| Mehrere Befehle | `reflex/split.py`. Getrennt wird nur, wenn **jeder** Teil sicher verstanden ist, sonst passiert nichts und das Modell bekommt den ganzen Satz |
| Raum des Geräts | "Licht aus" am Echo in der Küche meint die Küche |

Die vollständige Liste der Befehle steht in `docs/befehle.md`. Sie ist zugleich Prüfliste der Tests und Quelle für "Was kannst du?".

**Markisen** (Entscheidung des Nutzers): schließen heißt ausfahren (runter), öffnen heißt einfahren (hoch). "Ausfahren" und "einfahren" werden vor Stufe 1 übersetzt (`intents/text.py`), deshalb verstehen alle drei Stufen dasselbe.

## Ein Chat für alle Stufen

- Alle Antworten stehen im selben Verlauf. Cat merkt sich intern, welche Stufe geantwortet hat.
- **Das lokale Modell** bekommt die letzten Antworten der ersten Stufe als Zusammenfassung ("Eben im Gespräch"), bei Rückfragen ("Erklär mir den Witz") bis zu vier Runden und die letzte ausführlich. Als normale Nachrichten würde das kleine Modell sie nachahmen und "Licht ist aus" behaupten, ohne zu schalten.
- **Claude** bekommt die letzten 12 Nachrichten des laufenden Gesprächs mit dem Vermerk, wer geantwortet hat, und woran das lokale Modell gescheitert ist. Nach 15 Minuten Pause beginnt ein neues Gespräch, Älteres geht nur mit, wenn danach gefragt wird.
- Umgekehrt weiß die erste Stufe, welches Gerät das Modell zuletzt geschaltet hat.

## Geschwindigkeit

Stufe 1 selbst braucht 1 bis 11 ms (Bauumgebung, 190 Geräte). Bei Sprache zählt etwas anderes: die Pause, an der Cat das Satzende erkennt, und die Texterkennung. Die Texterkennung beginnt deshalb schon nach 0,45 s Pause statt nach der vollen Zeit (`docs/voice.md`). Beim Schalten wartet Cat außerdem nicht mehr auf die Rückmeldung des Geräts, sondern prüft sie danach.

Amazon rechnet mit großen Rechenzentren. **Gesprochen wird Cat auf diesem Server langsamer antworten als Alexa**, solange die Texterkennung auf der CPU ein bis zweieinhalb Sekunden braucht.

## Messung

| Satzsammlung | vorher | jetzt |
|---|---|---|
| Befehlskatalog, 360 Sätze (ohne die später ergänzten Markisen) | 200 | 348 |
| 81 frei formulierte Alltagssätze (10 davon gehören zum Modell) | 25 | 64 |
| 620 zufällige Sätze aus den Mustern von Home Assistant | 209 | 325 |

- Gezählt ist, was auf der erwarteten Stufe landet (Katalog) beziehungsweise ohne Modell beantwortet wird. Dem Katalog fehlen in der Testumgebung Musikanlage und gelernte Stimmen, daher nicht 360.
- Die Muster von Home Assistant ergeben viele falsche Sätze ("Öffne des Rolläden") und nennen Geräte in Räumen, in denen es sie nicht gibt. Die Zahl taugt nur zum Vergleich.
- Die Alltagssätze habe ich beim Verbessern gesehen. Echte Gespräche werden schlechter abschneiden.

## Was fehlt

- Anrufe, Einkäufe und Fernsehen kann Cat nicht und sagt das sofort.
- Fernseher, Staubsauger und Mähroboter kennt die erste Stufe nur als Ein-Aus-Schalter.
- "Heizung aus" bleibt beim Modell, weil offen ist, welche Temperatur das sein soll.

## Dateien

| Datei in `backend/src/cat/reflex/` | Aufgabe |
|---|---|
| `service.py` | Reihenfolge, Rückfragen, Angebote |
| `split.py` | mehrere Befehle trennen |
| `rephrase.py` | Umgangssprache umschreiben: mehrere Fassungen, die erste verstandene gilt |
| `facts.py`, `games.py`, `chatter.py` | Datum und Zufall, Spiele, feste Antworten (`chatter.yaml`) |
| `help.py`, `catalogue.yaml` | Befehlskatalog und "Was kannst du?" |

**Neuen Befehl ergänzen:** Satz in `catalogue.yaml` eintragen, `uv run pytest tests/test_reflex.py` laufen lassen, Regel oder Baustein ergänzen, bis er besteht, dann `scripts/command_docs.py` ausführen.

Ausschalten: Bereiche in der Verwaltung unter Quick-Response, alles mit `CAT_QUICK=false`.

## Quellen

- Alexa: [Just ASK, Aufbau des Skills Kit](https://arxiv.org/abs/1711.00549), [Auswahl der besten Deutung](https://arxiv.org/abs/1804.08064), [Umschreiben im Zusammenhang](https://www.amazon.science/publications/unified-contextual-query-rewriting)
- Befehlslisten: [homeandsmart.de](https://www.homeandsmart.de/alle-wichtigen-alexa-befehle-im-ueberblick-443227), [Home Assistant: eingebaute Sätze](https://www.home-assistant.io/voice_control/builtin_sentences/)
- Satzmuster von Home Assistant (nur zum Messen, nicht übernommen): [OHF-Voice/intents](https://github.com/OHF-Voice/intents)

## Stufe 2 schneller: vorlesen, bevor gefragt wird (Phase 43)

Das lokale Modell liest auf dem Server rund 40 neue Token je Sekunde. Was schon gelesen ist, kostet fast nichts, aber nur, solange der Anfang der Anfrage gleich bleibt. Deshalb:

- Alles, was nicht von der Frage abhängt (Anweisungen, Verlauf, Hinweis zum Vorlesen, Raum, die letzten Runden), steht vorn. Uhrzeit, Notizen und die Frage kommen danach.
- Vier Sekunden nach einer gesprochenen Antwort und beim Aktivierungswort liest Cat diesen Anfang schon einmal vor (`RoutedResponder.prepare`). Hat sich nichts geändert, geschieht nichts.
- Nebenaufgaben beginnen mit denselben Anweisungen (`llm/shared.py`).
- Cat spricht, sobald der erste Satz feststeht.
