# Fehlerhilfe: mit Claude Fehler von Cat beheben

In der Verwaltung unter **Diagnose, Fehlerhilfe** (`#/verwaltung/fehlerhilfe`). Du beschreibst, was nicht geht. Claude sieht sich Cat an, nennt die Ursache und schlägt vor, was zu ändern ist. Geändert wird erst etwas, wenn du "Übernehmen" drückst.

## Ablauf

1. Cat schickt deine Beschreibung und seinen Zustand an Claude.
2. Claude bittet um weitere Einblicke, Cat liefert sie. Bis zu sieben Runden und acht Minuten, danach muss Claude antworten.
3. Die Antwort zeigt, was Claude sich angesehen hat, und wenn es passt eine Reparatur oder einen Bericht.
4. Nach "Übernehmen" führt Cat die Schritte der Reihe nach aus. Beim ersten Fehler ist Schluss, und er steht dabei.

Eine Nachricht zählt als **eine** Frage im Tageslimit. Der Verlauf liegt in `data/doctor-chat.json` und überlebt einen Neustart. "Neues Gespräch" löscht ihn.

## Was Claude sehen kann (nur lesen)

Zustand der Dienste, Cats Log, Protokoll, die letzten Nachrichten mit Cat, Geräte, Einstellungen, Satelliten, Gelerntes, Quick-Responses, Skills, Cats eigener Programmcode und welche Stufe einen Satz beantworten würde.

Das Log schreibt Cat dafür zusätzlich nach `data/cat.log` (zweimal höchstens 1 MB).

## Was Claude vorschlagen kann

- eine Einstellung ändern oder zurücksetzen
- Name, Raum, weitere Namen und Sichtbarkeit eines Geräts ändern oder es sperren
- einen gelernten Kurzbefehl oder erklärten Begriff vergessen
- eine Quick-Response oder einen Skill ein- oder ausschalten
- die Geräteliste neu aus openHAB lesen
- Cat neu starten

Mehr gibt es im Backend nicht (`doctor/fixes.py`), egal was Claude antwortet. **Nicht möglich:** Geräte schalten, eine Sperre aufheben, mehr Gerätesteuerung freigeben, openHAB, die `.env`, andere Container oder den Programmcode ändern.

Liegt der Fehler im Programm, schreibt Claude einen **Bericht** mit Ursache und Stelle zum Weitergeben an die Entwicklung.

## Datenschutz

Was Claude liest, geht an Anthropic, wie bei allen Fragen über das Abo (`docs/claude.md`). Neu im Umfang sind Log, Protokoll und die letzten 30 Nachrichten mit Cat. Vorher entfernt Cat die Geheimnisse aus der `.env` und alles, was wie ein Passwort oder Token aussieht. Notizen aus dem Gedächtnis und Stimmabdrücke bekommt Claude hier nicht.

## Schnittstelle

`GET`, `POST` (`{"text": …}`) und `DELETE` auf `/api/doctor`, dazu `POST /api/doctor/<Nachricht>/accept` und `/reject`. Alles nur angemeldet und vom eigenen Ursprung. Im Protokoll stehen `doctor_chat` und `doctor_fix`.
