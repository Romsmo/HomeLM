# Skills: Abläufe, die du Cat beschreibst

Du sagst Cat, was es können soll. Cat baut daraus einen Ablauf, liest ihn dir vor und speichert ihn erst nach deinem Ja. Danach startest du ihn mit einem Satz, oder er startet von selbst.

```
Du:  Wenn ich Filmabend sage, mach das Flurlicht aus und die Stehlampe auf 20 Prozent.
Cat: „Filmabend“. Wenn du „Filmabend“ sagst: Flurlicht ausschalten, dann Stehlampe auf 20 % stellen.
     Soll ich das so speichern?
Du:  Nein, die Stehlampe auf 30 Prozent.
Cat: ... Stehlampe auf 30 % stellen. Soll ich das so speichern?
Du:  Ja.
Du:  Filmabend.
```

Das geht im Chat, im Browser und an jedem Satelliten. Die Antwort auf eine Rückfrage zählt nur dort, wo Cat gefragt hat, und höchstens zehn Minuten lang.

## Was du sagen kannst

| Zweck | Beispiel |
|---|---|
| Anlegen | "Bau mir einen Skill, der ...", "Neue Routine: ...", "Wenn ich X sage, mach ...", "Bring dir bei, ..." |
| Starten | der Startsatz, "Starte Filmabend", "Führe den Skill Filmabend aus" |
| Mit Angabe | "Trinkgeld für 45 Euro" (der Skill hat den Platzhalter `{zahl}` oder `{text}`) |
| Ansehen | "Welche Skills hast du?", "Was macht der Skill Filmabend?" |
| Ändern | "Ändere den Skill Filmabend, die Lampe ganz aus" |
| Anhalten | "Stopp den Skill Filmabend", "Pausiere den Skill Filmabend", "Aktiviere ..." |
| Löschen | "Lösche den Skill Filmabend" (Cat fragt nach) |

In der Verwaltung zeigt die Seite **Skills** jeden Ablauf mit Schritten und Programm. Dort lässt er sich starten, stoppen, abschalten, löschen, bearbeiten und auch neu zusammenklicken. Cat prüft ihn beim Speichern wie im Gespräch.

"Schreib mir ein Python-Skript ..." bleibt eine normale Frage nach Code und legt keinen Skill an.

## Was ein Skill kann

Geräte schalten und ablesen, Szenarien starten, etwas sagen, warten (bis zwei Stunden am Stück), Wetter nachsehen, Bedingungen, Wiederholungen, einen kurzen Text vom lokalen Modell schreiben lassen und mit Python rechnen, auch mit einem gespeicherten Skript samt Übergabewerten (`docs/scripts.md`). Er startet mit einem Satz, zu einer Uhrzeit (mit Wochentagen) oder wenn ein Gerät einen Zustand annimmt.

**Nicht möglich:** alles aus dem Internet außer dem Wetter, Musik, Einkaufen, Anrufe. Das sagt Cat dann.

## Wer baut

1. **Das lokale Modell** übernimmt einfache Wünsche: schalten, sagen, warten, feste Uhrzeit. Fehlt im Ergebnis etwas aus dem Wunsch (eine Zahl, die Uhrzeit, die Wartezeit), zählt es nicht.
2. **Claude** übernimmt Bedingungen, Berechnungen, Wetter, Zufall und alles, woran das lokale Modell scheitert. Ein Bau zählt als **eine** Frage im Tageslimit, auch wenn Claude nachbessern muss (höchstens drei Runden). Claude bekommt den Wunsch und den Gerätekatalog wie im Aufseher-Modus (`docs/claude.md`), aber weder Chatverlauf noch Notizen im Prompt.
3. Ist kein Modell verfügbar, merkt sich Cat den Wunsch. "Bau den Skill X fertig" holt es nach.

Zum Ausführen braucht Cat kein Claude und kein Internet. Nur Skills, die sich einen Text ausdenken, brauchen das lokale Modell.

## Sicherungen

- **Nichts Neues läuft ohne dein Ja.** Im Gespräch liest Cat die Schritte vor, wie sie wirklich gespeichert werden, nicht wie das Modell sie beschreibt. In der Verwaltung siehst du die Schritte und speicherst selbst.
- **Ein Skill ist kein freies Programm.** Die Schritte sind fest vorgegeben (`skills/model.py`). Geräte schaltet nur Cat selbst, mit Allowlist, Steuerungsmodus und Sperren wie sonst.
- **Türen, Schlösser und Garagen** verlangen bei jedem Lauf die Bestätigung. Ohne sie endet der Skill. Von selbst startende Skills dürfen sie gar nicht schalten.
- **Python läuft nur in der Sandbox** (`docs/sandbox.md`): kein Netzwerk, keine Geräte, 15 Sekunden.
- **Probelauf vor dem Vorlesen:** Cat rechnet und liest dabei wirklich, schaltet, wartet und spricht aber nicht. Beide Zweige einer Bedingung werden durchgespielt.
- **Startsätze** müssen ganz passen. Sätze wie "ja" oder "Flurlicht an" lehnt Cat ab, damit kein normaler Befehl verdeckt wird.
- **Grenzen:** 30 Schritte, 200 ausgeführte Schritte je Lauf, 100 Skills. Startet ein Skill mehr als 20 Mal in einer Stunde von selbst, pausiert Cat ihn.
- **Protokoll:** Bau, Speichern, jeder Lauf und jede Schaltung stehen im Audit-Log (`source: skill`).

## Gut zu wissen

- Pausen über fünf Sekunden laufen im Hintergrund weiter. Startet Cat in der Zeit neu, bricht der Skill ab, und Cat schreibt das in den Chat. Für "Heizung in einer Stunde aus" ist das nicht verlässlich genug.
- War Cat zur Startzeit aus, holt es den Start nicht nach.
- Automatische Skills sprechen in dem Raum, in dem du sie beschrieben hast.

## Aufbau

| Datei in `backend/src/cat/skills/` | Aufgabe |
|---|---|
| `model.py`, `values.py` | Schritte, Auslöser, Platzhalter, Vergleiche |
| `speech.py` | versteht Wunsch, Start, Verwaltung, Ja und Nein |
| `builder.py`, `prompts.py` | lokales Modell und Claude, Vollständigkeit, Nachbessern |
| `check.py` | prüft den Plan gegen die echten Geräte |
| `runner.py` | Ausführung und Probelauf |
| `describe.py` | Vorlesen |
| `service.py`, `store.py` | Gespräch, Auslöser, `data/skills.json` |

Schnittstelle: `/api/skills` (`api_skills.py`). Ausschalten: `CAT_SKILLS=false`.
