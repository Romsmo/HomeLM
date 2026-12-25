# Alle Sprachbefehle

Diese Datei schreibt `scripts/command_docs.py` aus `backend/src/cat/reflex/catalogue.yaml`. Bitte nicht von Hand ändern.

106 Funktionen mit 472 Beispielsätzen. Verstanden werden viel mehr Formulierungen als die gezeigten, die Tests (`backend/tests/test_reflex.py`) sprechen aber genau diese Sätze durch.

**Woher:** Amazon veröffentlicht keine vollständige Liste. Die Funktionen sind aus öffentlichen Übersichten der deutschen Alexa-Befehle und aus der Satzsammlung von Home Assistant zusammengetragen, die Sätze selbst formuliert (Quellen: `docs/reflex.md`).

**Stufe:** "sofort" heißt ohne KI, "Modell oder Claude" heißt, dass Cat dafür nachdenken muss.

## Licht

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Licht an- und ausschalten | Schalte das Flurlicht ein<br>Mach das Flurlicht aus<br>Das Flurlicht an<br>Kannst du bitte das Flurlicht ausschalten?<br>Mach mal das Licht in der Küche an<br>Licht in der Küche aus<br>Knips das Licht in der Küche aus<br>Ich möchte, dass du das Flurlicht einschaltest<br>Würdest du das Flurlicht bitte anmachen<br>In der Küche Licht an | sofort | Alexa, Home Assistant |
| Mehrere Lichter auf einmal | Alle Lichter aus<br>Mach überall das Licht aus<br>Schalte alle Lampen im Haus aus<br>Mach alle Lichter in der Küche aus<br>Alle Lichter außer das Flurlicht aus<br>Mach das Flurlicht und die Stehlampe an | sofort | Alexa, Home Assistant |
| Nachfragen, welches Licht gemeint ist | Mach das Licht an<br>Licht aus | sofort | Alexa |
| Dimmen auf einen Wert | Stell die Stehlampe auf 30 Prozent<br>Dimme die Stehlampe auf die Hälfte<br>Die Stehlampe auf 20<br>Stelle die Helligkeit von der Stehlampe auf 50 Prozent<br>Die Stehlampe auf volle Helligkeit<br>Mach die Stehlampe ganz hell<br>Dimme die Stehlampe | sofort | Alexa, Home Assistant |
| Heller und dunkler | Mach die Stehlampe heller<br>Die Stehlampe etwas dunkler<br>Mach die Stehlampe um 20 Prozent heller<br>Dimme die Stehlampe um 10 Prozent runter<br>Erhöhe die Helligkeit von der Stehlampe | sofort | Alexa, Home Assistant |
| Lichtfarbe | Mach die Leselampe rot<br>Stell die Leselampe auf Blau<br>Die Leselampe grün<br>Ändere die Farbe von der Leselampe auf Lila<br>Färbe die Leselampe orange | sofort | Alexa, Home Assistant |
| Warmes und kaltes Weiß | Stell die Leselampe auf Warmweiß<br>Mach die Leselampe kaltweiß<br>Die Leselampe auf Tageslicht | sofort | Alexa, Home Assistant |
| Folgesätze ohne Gerätenamen | Mach es wieder aus<br>Heller<br>Etwas dunkler bitte<br>Auf 40 Prozent<br>Und das Flurlicht auch<br>Wieder aus<br>*nach „Mach die Stehlampe an“* | sofort | Alexa |

## Rollläden und Markisen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Hoch, runter, öffnen, schließen | Fahr das Rollo Büro runter<br>Das Rollo Büro hoch<br>Öffne das Rollo Büro<br>Schließ bitte das Rollo Büro<br>Mach das Rollo Büro zu<br>Lass das Rollo Büro herunter<br>Zieh das Rollo Büro hoch<br>Alle Rollos runter<br>Mach alle Rollläden zu | sofort | Alexa, Home Assistant |
| Markisen (schließen heißt ausfahren, öffnen heißt einfahren) | Markisen schließen<br>Markisen öffnen<br>Fahr die Markisen aus<br>Markisen einfahren<br>Sind die Markisen ausgefahren? | sofort | Home Assistant, Cat |
| Auf eine Stellung fahren | Das Rollo Büro auf 50 Prozent<br>Fahr das Rollo Büro auf 30 Prozent<br>Mach das Rollo Büro halb zu<br>Das Rollo Büro zur Hälfte runter<br>Stell das Rollo Büro auf 80 Prozent | sofort | Alexa, Home Assistant |
| Anhalten | Stopp das Rollo Büro<br>Halt das Rollo Büro an<br>Das Rollo Büro stopp | sofort | Alexa, Home Assistant |
| Türen, Schlösser, Garage (nur mit Bestätigung) | Öffne die Haustür<br>Schließ die Haustür auf | Modell oder Claude. Stufe 1 schaltet sie nie, das Modell fragt vorher nach einem Ja. | Alexa, Home Assistant |

## Heizung

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Temperatur einstellen | Stell die Heizung im Bad auf 21 Grad<br>Die Heizung im Bad auf 19,5 Grad<br>Stelle die Temperatur im Bad auf 22 Grad<br>Heize im Bad auf 20 Grad | sofort | Alexa, Home Assistant |
| Wärmer und kälter | Mach es im Bad wärmer<br>Die Heizung im Bad zwei Grad wärmer<br>Dreh die Heizung im Bad etwas runter<br>Erhöhe die Temperatur im Bad um 1 Grad<br>Mach die Heizung im Bad kälter<br>Senke die Heizung im Bad um 2 Grad | sofort | Alexa, Home Assistant |

## Schalter, Steckdosen und mehr

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Steckdosen, Ventilatoren und andere Schalter | Schalte die Kaffeemaschine ein<br>Die Kaffeemaschine aus<br>Starte die Kaffeemaschine | sofort | Alexa, Home Assistant |
| Später schalten | Mach das Flurlicht in 10 Minuten aus<br>Schalte das Flurlicht um 22 Uhr aus<br>In einer halben Stunde das Rollo Büro runter<br>Welche Schaltungen sind geplant | sofort | Alexa, Home Assistant |
| Szenarien, Routinen und eigene Sätze |  | sofort. Eigene Sätze legt man unter Quick-Response oder als Skill an. | Alexa, Home Assistant |
| Mehrere Befehle in einem Satz | Mach das Flurlicht aus und stell einen Timer auf 5 Minuten<br>Das Flurlicht aus und das Rollo Büro runter<br>Mach das Flurlicht an und dann das Rollo Büro hoch<br>Setz Milch auf die Einkaufsliste und sag mir, wie spät es ist | sofort | Alexa |
| Zurücknehmen | Mach das rückgängig<br>Was hast du gerade gemacht<br>*nach „Mach das Flurlicht an“* | sofort | Cat |

## Zustände abfragen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Ein Gerät abfragen | Ist das Flurlicht an?<br>Ist das Rollo Büro zu?<br>Ist die Haustür geschlossen?<br>Brennt das Flurlicht noch?<br>Wie hell ist die Stehlampe?<br>Ist in der Küche das Licht an? | sofort | Alexa, Home Assistant |
| Mehrere Geräte abfragen | Welche Lichter sind an?<br>Sind alle Lichter aus?<br>Ist noch irgendwo Licht an?<br>Wie viele Lichter sind an?<br>Welche Rollos sind offen?<br>Sind alle Rollos zu?<br>Ist irgendein Licht an?<br>Habe ich das Licht ausgemacht? | sofort | Alexa, Home Assistant |
| Raumtemperatur | Wie warm ist es im Bad?<br>Welche Temperatur ist im Bad?<br>Wie viel Grad sind es im Bad?<br>Auf wie viel Grad steht die Heizung im Bad? | sofort | Alexa, Home Assistant |
| Geräte aufzählen | Welche Geräte kennst du?<br>Welche Geräte gibt es in der Küche?<br>Welche Lampen habe ich?<br>Welche Räume kennst du? | sofort | Alexa |
| Neue Geräte suchen | Suche neue Geräte<br>Finde meine Geräte | sofort | Alexa |

## Timer

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Timer stellen | Stell einen Timer auf 10 Minuten<br>Timer 5 Minuten<br>Stelle einen Timer für eine halbe Stunde<br>20 Minuten Timer<br>Starte einen Countdown von 30 Sekunden<br>Stell einen zweiten Timer auf 3 Minuten<br>Timer auf anderthalb Stunden<br>Timer | sofort | Alexa, Home Assistant |
| Timer mit Namen | Stell einen Nudel-Timer auf 8 Minuten<br>Stelle einen Timer für die Pizza auf 12 Minuten<br>Timer Eier 6 Minuten | sofort | Alexa, Home Assistant |
| Restzeit | Wie lange läuft der Timer noch?<br>Wie viel Zeit ist noch auf dem Timer?<br>Welche Timer laufen?<br>Wie lange noch?<br>Restzeit<br>*nach „Stell einen Timer auf 10 Minuten“* | sofort | Alexa, Home Assistant |
| Pausieren, verlängern, löschen | Pausiere den Timer<br>Verlängere den Timer um 5 Minuten<br>Füge 2 Minuten zum Timer hinzu<br>Verkürze den Timer um eine Minute<br>Stopp den Timer<br>Lösch alle Timer<br>Timer abbrechen<br>*nach „Stell einen Timer auf 10 Minuten“* | sofort | Alexa, Home Assistant |
| Zwei Timer auf einmal | Stell zwei Timer, einen auf 5 und einen auf 10 Minuten<br>Kannst du in 5 Minuten klingeln | sofort | Alexa |

## Wecker

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Wecker stellen | Weck mich morgen um 7 Uhr<br>Stell einen Wecker für halb acht<br>Wecker auf 6 Uhr 30<br>Weck mich in einer Stunde<br>Stelle einen Wecker für Samstag um 9 Uhr | sofort | Alexa |
| Wiederkehrende Wecker | Weck mich jeden Werktag um 6 Uhr<br>Stelle einen Wecker für jeden Montag um 7<br>Wecker am Wochenende um 9 Uhr | sofort | Alexa |
| Abfragen, ändern, löschen | Wann klingelt mein Wecker?<br>Welche Wecker sind gestellt?<br>Auf wie viel Uhr steht mein Wecker?<br>Lösch den Wecker um 7 Uhr<br>Wecker aus<br>Verschieb den Wecker auf 8 Uhr<br>*nach „Weck mich morgen um 7 Uhr“* | sofort | Alexa |
| Früher oder später wecken | Stell den Wecker eine halbe Stunde früher<br>Weck mich eine Stunde später<br>Ist ein Wecker gestellt?<br>*nach „Weck mich morgen um 7 Uhr“* | sofort | Alexa |

## Erinnerungen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Erinnern lassen | Erinnere mich um 18 Uhr an den Müll<br>Erinnere mich morgen früh daran, Mama anzurufen<br>Erinnere mich in 20 Minuten an die Wäsche<br>Erinnere mich jeden Dienstag um 19 Uhr an die Mülltonne<br>Denk dran, mich um 17 Uhr an den Kuchen zu erinnern | sofort | Alexa |
| Erinnerungen abfragen und löschen | Welche Erinnerungen habe ich?<br>Lösch die Erinnerung an den Müll<br>*nach „Erinnere mich um 18 Uhr an den Müll“* | sofort | Alexa |

## Listen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Einkaufsliste füllen | Setz Milch auf die Einkaufsliste<br>Füge Butter und Eier zur Einkaufsliste hinzu<br>Schreib Brot auf die Einkaufsliste<br>Pack Käse auf die Liste<br>Wir brauchen Klopapier<br>Ich brauche noch Tomaten | sofort | Alexa, Home Assistant |
| Einkaufsliste vorlesen und kürzen | Was steht auf der Einkaufsliste?<br>Lies meine Einkaufsliste vor<br>Streich Milch von der Einkaufsliste<br>Steht Milch auf der Einkaufsliste?<br>Leere die Einkaufsliste<br>Was muss ich einkaufen?<br>*nach „Setz Milch auf die Einkaufsliste“* | sofort | Alexa, Home Assistant |
| Aufgaben und eigene Listen | Setz Steuer machen auf die Aufgabenliste<br>Was steht auf meiner To-do-Liste?<br>Setz Zelt auf die Packliste<br>Welche Listen habe ich?<br>Erstelle eine Liste Urlaub | sofort | Alexa, Home Assistant |
| Notizen | Merk dir, dass der Schlüssel im Schrank liegt | sofort | Alexa |

## Kalender

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Termine abfragen | Was steht noch an?<br>Was haben wir noch vor?<br>Was steht nächste Woche an?<br>Was steht im Januar an?<br>Bin ich am Samstag frei?<br>Was steht heute im Kalender?<br>Welche Termine habe ich morgen?<br>Was ist mein nächster Termin?<br>Habe ich am Freitag Termine? | sofort, braucht Kalender | Alexa |
| Fragen, wann ein bestimmtes Ereignis ist | Wann ist der Zahnarzt?<br>Wann habe ich den Termin beim Zahnarzt?<br>Um wie viel Uhr ist der Zahnarzt?<br>Wie viele Tage sind es noch bis zum Zahnarzt? | sofort, braucht Kalender | Alexa |
| Müllabfuhr (aus dem Kalender) | Welche Tonne ist nächste Woche dran?<br>Wann kommt die Müllabfuhr? | sofort | Alexa |
| Termine eintragen, verschieben, löschen | Trag morgen um 15 Uhr Friseur in den Kalender ein<br>Füge am Montag um 18 Uhr Chorprobe hinzu<br>Neuer Termin: Konzert am 5. Januar um 20 Uhr<br>Am Samstag kommt Oma, trag das ein<br>Trag am Samstag von 14 bis 18 Uhr Grillen ein<br>Trag Urlaub vom 3. bis 10. August ein<br>Füge einen Termin hinzu<br>Verschieb den Termin Friseur auf Montag<br>Lösch den Termin Friseur | sofort, braucht Kalender | Alexa |
| Tagesüberblick | Was steht heute an?<br>Gib mir meinen Tagesüberblick | sofort | Alexa |

## Lautstärke und Ton

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Lauter, leiser, stumm | Lauter<br>Mach leiser<br>Lautstärke 5<br>Stell die Lautstärke auf 30 Prozent<br>Stumm<br>Ton an<br>Wie laut bist du?<br>Lautstärke auf Maximum | sofort, braucht Echo | Alexa, Home Assistant |
| Bass und Höhen | Mehr Bass<br>Höhen runter<br>Klang zurücksetzen | sofort, braucht Echo | Alexa |

## Musik und Radio

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Musik starten | Spiel Musik<br>Spiel Queen<br>Spiel Bohemian Rhapsody von Queen<br>Spiel meine Playlist Sport<br>Spiel das Album Thriller<br>Spiel entspannte Musik | sofort, braucht Musik | Alexa, Home Assistant |
| Pause, weiter, nächstes Lied | Pause<br>Weiter<br>Nächstes Lied<br>Voriges Lied<br>Musik aus<br>Stopp die Musik<br>Überspringen | sofort, braucht Echo | Alexa, Home Assistant |
| Von vorn, gemischt, Dauerschleife | Spiel das Lied noch mal<br>Von vorne<br>Zufallswiedergabe an<br>Zufallswiedergabe aus<br>Spiel das Lied in Dauerschleife<br>Wiederholung aus | sofort, braucht Musik | Alexa |
| Musik beim Sprechen leiser, an oder aus | Mach die Musik beim Sprechen nicht mehr leiser<br>Mach die Musik beim Sprechen wieder leiser | sofort, braucht Musik | Cat |
| Was läuft gerade? | Was läuft gerade?<br>Wer singt das?<br>Wie heißt das Lied? | sofort, braucht Musik | Alexa |
| Radio | Spiel Radio<br>Spiel WDR 2<br>Radio aus | sofort, braucht Radio | Alexa |
| Einschlafgeräusche und Sleeptimer | Spiel Regengeräusche<br>Mach in 30 Minuten die Musik aus<br>Stell einen Sleeptimer auf 20 Minuten | sofort, braucht Echo | Alexa |

## Durchsagen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Durchsagen in Räume | Durchsage Das Essen ist fertig<br>Sag überall, dass das Essen fertig ist<br>Sag in der Küche, dass ich gleich komme | sofort, braucht Echo | Alexa, Home Assistant |
| Nicht stören | Bitte nicht stören<br>Nicht stören ausschalten | sofort, braucht Echo | Alexa |

## Wetter

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Wetter jetzt und später | Wie ist das Wetter?<br>Wie wird das Wetter morgen?<br>Wetter am Wochenende<br>Wie warm ist es draußen?<br>Wie wird es heute?<br>Wie viel Grad hat es draußen? | sofort, braucht Wetter | Alexa, Home Assistant |
| Regen, Schnee, Schirm | Regnet es heute?<br>Brauche ich einen Regenschirm?<br>Schneit es morgen?<br>Wird es morgen regnen?<br>Soll ich einen Schirm mitnehmen? | sofort, braucht Wetter | Alexa |
| Wann es regnet oder aufhört | Wann regnet es?<br>Wann hört es auf zu regnen?<br>Bleibt es heute trocken? | sofort, braucht Wetter | Alexa |
| Frost, Wind, Jacke, nächste Tage | Gibt es morgen Frost?<br>Wie stark ist der Wind?<br>Wie hoch ist die Luftfeuchtigkeit?<br>Brauche ich heute eine Jacke?<br>Wie wird das Wetter die nächsten Tage? | sofort, braucht Wetter | Alexa |
| Sonnenaufgang und Sonnenuntergang | Wann geht die Sonne unter?<br>Wann ist Sonnenaufgang?<br>Wann wird es dunkel? | sofort, braucht Wetter | Alexa |
| Wetter an anderen Orten | Wie ist das Wetter in Hamburg? | sofort | Alexa |

## Uhrzeit und Datum

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Uhrzeit | Wie spät ist es?<br>Wie viel Uhr ist es?<br>Uhrzeit<br>Wie spät ist es in New York?<br>Sag mir die Uhrzeit<br>Wie viel Uhr haben wir gerade? | sofort | Alexa, Home Assistant |
| Datum, Wochentag, Kalenderwoche | Welcher Tag ist heute?<br>Welches Datum haben wir?<br>Der wievielte ist heute?<br>Welche Kalenderwoche haben wir?<br>Welcher Tag war gestern?<br>Datum<br>Welches Jahr haben wir? | sofort | Alexa, Home Assistant |
| Feiertage und "Wie lange noch bis ...?" | Wie viele Tage sind es noch bis Weihnachten?<br>Wann ist Ostern?<br>Welcher Wochentag ist der 3. Oktober?<br>Wie lange noch bis Silvester?<br>Wann ist der nächste Feiertag?<br>Wann ist die nächste Zeitumstellung? | sofort | Alexa |
| Mondphase | Wann ist Vollmond?<br>Welche Mondphase haben wir? | sofort | Alexa |

## Rechnen und Umrechnen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Rechnen | Was ist 12 mal 7?<br>Wie viel ist 100 geteilt durch 8?<br>Was ist die Wurzel aus 144?<br>15 Prozent von 80<br>3 plus 4<br>Was ist 2 hoch 10?<br>Ist 17 eine Primzahl?<br>Was ist die Hälfte von 90? | sofort | Alexa |
| Einheiten | Wie viel sind 5 Meilen in Kilometer?<br>100 Fahrenheit in Celsius<br>Wie viele Gramm hat ein Pfund?<br>Wie viele Sekunden hat ein Tag? | sofort | Alexa |
| Währungen | Wie viel sind 10 Dollar in Euro? | Modell oder Claude | Alexa |

## Zufall und Spiele

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Münze, Würfel, Karte, Zufallszahl | Wirf eine Münze<br>Kopf oder Zahl?<br>Würfel<br>Wirf zwei Würfel<br>Nenn mir eine Zahl zwischen 1 und 10<br>Zieh eine Karte<br>Sag mir eine Zufallszahl<br>Wirf einen Würfel mit 20 Seiten | sofort | Alexa |
| Entscheiden lassen | Entscheide dich zwischen Pizza und Pasta<br>Wähle Rot, Grün oder Blau<br>Ja oder nein? | sofort | Alexa |
| Schere, Stein, Papier | Schere, Stein, Papier<br>Lass uns Schere, Stein, Papier spielen | sofort | Alexa |
| Zahlenraten | Lass uns Zahlenraten spielen | sofort | Alexa |
| Buchstabieren | Buchstabiere Rhythmus<br>Wie schreibt man Portemonnaie? | sofort | Alexa |
| Quiz und Stadt, Land, Fluss | Spiel ein Quiz<br>Wer wird Millionär<br>Starte Gehirnjogging<br>Lass uns Stadt, Land, Fluss spielen | sofort | Alexa |

## Unterhaltung

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Witze | Erzähl mir einen Witz<br>Kennst du einen Witz?<br>Noch einen Witz<br>Bring mich zum Lachen<br>Erzähl einen Flachwitz | sofort | Alexa |
| Rätsel | Gib mir ein Rätsel<br>Stell mir ein Rätsel | sofort | Alexa |
| Zungenbrecher | Sag einen Zungenbrecher<br>Kennst du einen Zungenbrecher? | sofort | Alexa |
| Fakten und Sprüche | Erzähl mir einen Fakt<br>Erzähl mir was Interessantes<br>Mach mir ein Kompliment<br>Motivier mich<br>Gib mir ein Zitat | sofort | Alexa |
| Singen, Gedicht, Beatbox | Sing ein Lied<br>Sing Happy Birthday<br>Sag ein Gedicht auf | sofort | Alexa |
| Fragen an Cat selbst | Wie heißt du?<br>Wer bist du?<br>Wie alt bist du?<br>Bist du ein Mensch?<br>Wer hat dich gebaut?<br>Wie geht es dir?<br>Was machst du gerade?<br>Hörst du mir die ganze Zeit zu?<br>Wo gehen meine Daten hin?<br>Bist du besser als Alexa?<br>Ich liebe dich<br>Du bist doof<br>Magst du mich?<br>Hast du Gefühle? | sofort | Alexa, Home Assistant |
| Grüße, Danke, Entschuldigung | Hallo<br>Guten Morgen<br>Gute Nacht<br>Danke<br>Tschüss<br>Entschuldigung<br>Ich bin wieder da<br>Frohe Weihnachten | sofort | Alexa, Home Assistant |
| Geschichten, Lieder, Geräusche | Erzähl mir eine Gutenachtgeschichte<br>Sing ein Weihnachtslied<br>Kannst du rappen?<br>Kannst du beatboxen?<br>Trompetenfanfare<br>Applaus | sofort | Alexa |
| Sprüche aus Filmen und Liedern | Beam mich hoch<br>Sprich wie Yoda<br>Möge die Macht mit dir sein<br>High Five<br>What is love<br>Romeo, oh Romeo<br>Selbstzerstörung aktivieren<br>Wie macht der Fuchs? | sofort | Alexa |

## Bedienung

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Nachfragen, was Cat gehört hat, und Verlauf löschen | Was hast du gehört?<br>Lösche, was ich gerade gesagt habe<br>Lösche alles, was ich heute gesagt habe | sofort | Alexa |
| Was kannst du? | Was kannst du?<br>Was kannst du alles?<br>Hilfe<br>Was kannst du mit Timern machen?<br>Welche Befehle kennst du? | sofort | Alexa |
| Wiederholen | Wiederhole das<br>Wie bitte?<br>Was hast du gesagt?<br>Nochmal bitte<br>*nach „Wie spät ist es?“* | sofort | Alexa |
| Abbrechen | Abbrechen<br>Vergiss es<br>Stopp<br>Schon gut<br>Sei still | sofort | Alexa, Home Assistant |
| Personen und Stimmen | Wer bin ich? | sofort, braucht Personen | Alexa |

## Nachrichten und Wissen

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Nachrichten | Was gibt es Neues?<br>Was sind die Nachrichten?<br>Schlagzeilen<br>Lies mir die Nachrichten vor | sofort | Alexa |
| Personen und Begriffe nachschlagen | Wer war Albert Einstein?<br>Was weißt du über Albert Einstein?<br>Was bedeutet Empathie?<br>Was ist die Definition von paradox? | sofort, braucht Internet (Wikipedia) | Alexa |
| Alter, Höhe, Länge, Einwohner, Hauptstädte | Wie alt ist Angela Merkel?<br>Wie hoch ist der Eiffelturm?<br>Wie hoch ist der Mount Everest?<br>Wie viele Einwohner hat Deutschland?<br>Was ist die Hauptstadt von Kolumbien? | sofort, braucht Internet (Wikidata) | Alexa |
| Formeln und Zahlensysteme | Wie lautet die erste binomische Formel?<br>Wie lautet der Satz des Pythagoras?<br>Warum ist der Himmel blau?<br>Was ist 42 in binär?<br>Was ist 255 in hexadezimal? | sofort | Alexa |
| Freie Fragen, Übersetzen, Rezepte | Was heißt Guten Morgen auf Spanisch?<br>Wie macht man Pfannkuchen? | Modell oder Claude | Alexa |

## Internet und Standort

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Wissen, wo das Haus steht | Wo bin ich?<br>Wo wohne ich?<br>Was ist mein Standort?<br>In welcher Stadt sind wir? | sofort | Alexa |
| Den Wohnort ansagen | Ich wohne in Hamburg<br>Mein Standort ist Leipzig | sofort, braucht Internet (Open-Meteo) | Cat |
| Entfernungen und Fahrzeit (geschätzt) | Wie weit ist es nach Berlin?<br>Wie weit ist Paris entfernt?<br>Wie weit ist es von Hamburg nach München?<br>Wie lange fahre ich nach Leipzig? | sofort, braucht Internet (Open-Meteo) | Alexa |
| Im Internet suchen und zusammenfassen | Google mal, wann es schneit<br>Wann ist die nächste Sonnenfinsternis, google das mal<br>Kannst du im Internet nachschauen, wie alt Papageien werden?<br>Such im Internet nach neuen Elektroautos<br>Schau im Internet nach dem höchsten Turm Europas<br>Google Apfelkuchen | sofort, braucht Internet und Claude. Dauert länger, weil Claude sucht und liest. Zählt im Tageslimit. | Alexa |
| Von selbst nachschlagen, wenn Cat eine Tatsache nicht kennt | Wer hat die Glühbirne erfunden?<br>Wie viele Zähne hat ein Hai?<br>Wann erscheint GTA 6?<br>In welchem Jahr war Tschernobyl? | sofort, braucht Internet und Claude. Fragt erst das Lexikon. Zählt nur dann im Tageslimit, wenn dort nichts steht. | Alexa |
| Verkehr, Börse, Kino, Fernsehen, Öffnungszeiten, Orte in der Nähe | Wie ist der Verkehr zur Arbeit?<br>Wo gibt es heute Stau?<br>Wie steht der DAX?<br>Welche Filme laufen im Kino?<br>Was kommt heute im Fernsehen?<br>Wann hat der Baumarkt geöffnet?<br>Welches Restaurant ist in der Nähe?<br>Wann fährt der nächste Bus? | sofort, braucht Internet und Claude. Läuft über die Websuche. | Alexa |
| Bundesliga | Wie hat Bayern gespielt?<br>Wann spielt Werder Bremen als nächstes?<br>Auf welchem Platz steht Borussia Dortmund?<br>Wie ist die Tabelle in der Bundesliga? | sofort, braucht Internet (OpenLigaDB) | Alexa |
| Pollenflug | Wie ist der Pollenflug heute?<br>Fliegen gerade Pollen? | sofort, braucht Internet (Open-Meteo), nur in der Saison | Alexa |

## Geht mit Cat nicht

| Funktion | Beispiele | Stufe | Herkunft |
|---|---|---|---|
| Anrufe und Nachrichten verschicken | Ruf Mama an<br>Schick Papa eine Nachricht<br>Wähle 0170 123456 | geht nicht, Cat sagt es sofort | Alexa |
| Bestellen und Pakete verfolgen | Bestell Waschmittel<br>Wo ist mein Paket?<br>Bestell mir eine Pizza | geht nicht, Cat sagt es sofort | Alexa |
| Video, Hörbuch, Podcast, Bluetooth, Apps | Spiel den Podcast Fest und Flauschig<br>Lies mein Hörbuch weiter<br>Verbinde mein Handy über Bluetooth<br>Öffne Netflix<br>Mach die nächste Folge an<br>Spule 30 Sekunden zurück | geht nicht, Cat sagt es sofort | Alexa |
| Gegensprechen, Handy finden, Flüstern, Sprechtempo | Drop In im Wohnzimmer bitte<br>Finde mein Handy<br>Aktiviere den Flüstermodus<br>Sprich schneller | geht nicht, Cat sagt es sofort | Alexa |
