# Fortschritt

## Entscheidungen vorab (Schritt 1, geklärt mit dem Nutzer)

- Arbeit zunächst **lokal auf dem PC**, noch kein Server-Zugriff (Schritt 2/3 ausstehend).
- Remote: `https://github.com/Romsmo/HomeLM` (privat), Push über das lokal eingerichtete Git-Login.
- Erreichbarkeit im LAN: **zuerst nur ein Port an 192.168.0.10**, HTTPS/Caddy erst in Phase 6.
- Home Assistant existiert nicht: HA-Plugin nur gegen Mocks, deaktiviert.
- Wetter-Standort: **offen**, wird vor Phase 3 benötigt.

## Phase 0: Fundament

**Gebaut**
- `backend/`: FastAPI-Skelett mit `/health`, Pydantic Settings (Prefix `CAT_`, `.env`), `uv`, `pytest`, `ruff`. Der Backend-Prozess liefert zusätzlich das gebaute Frontend aus (`CAT_STATIC_DIR`), API-Routen haben Vorrang.
- `frontend/`: Vite, React 19, TypeScript strict, Tailwind 4, `vitest`; leere Seite.
- `Dockerfile` (Multi-Stage: Frontend bauen, Backend-Abhängigkeiten, schlanke Laufzeit, Nicht-Root-Benutzer, Healthcheck) und `docker-compose.yml` mit **einem** Service `backend` (`mem_limit 512m`, `cpus 1.0`, Volume `./data`). Ein eigener Frontend-Container wäre nur zusätzlicher RAM-Verbrauch ohne Nutzen, daher die einfachste Variante.
- Port-Bindung: `${CAT_BIND_ADDR:-127.0.0.1}:${CAT_HOST_PORT:-8080}`. Standard ist nur lokal; auf dem Server `CAT_BIND_ADDR=192.168.0.10` setzen, nie `0.0.0.0`.
- `.env.example`, `.gitignore` (u. a. `.env`, `data/`, `.local/`), `.gitattributes` (LF).

**Abnahme: bestanden (lokal)**
- `docker compose up --build`: Container `healthy`, `GET /health` liefert `{"status":"ok","version":"0.1.0"}`, `GET /` liefert die Frontend-Seite (HTTP 200), Laufzeit-Benutzer `cat`, ca. 43 MiB RAM im Leerlauf.
- Backend: `uv run pytest` 3 Tests grün, `ruff check` und `ruff format` sauber.
- Frontend: `npm run build` und `npm test` (1 Test) grün.

**Entscheidungen / Hinweise**
- Lokal ist `uv` nur als Python-Modul vorhanden: `python -m uv ...` statt `uv ...` (Installation per `pip install --user uv`).
- Der PC hat einen TLS-Scan durch Norton (eigenes Root-Zertifikat). Deshalb scheitern `uv`/`npm`/Docker-Builds ohne Zusatz. Lokal gesetzt: `UV_SYSTEM_CERTS=1`, `NODE_OPTIONS=--use-system-ca`. Für Docker-Builds gibt es das optionale Build-Secret `extra_ca` im Dockerfile; die lokale Datei `.local/extra-ca.pem` (nur das öffentliche Norton-Root-Zertifikat) und `docker-compose.override.yml` sind gitignored und gehören nur auf diesen PC. Auf dem Server ist beides nicht nötig.
- `docs/phase-prompts.md` nennt als Deployment-Ziel `/srv/cat`; maßgeblich ist `CLAUDE.md` (`/srv/homelm`).

**Offene Punkte**
- Weboberfläche hat noch **keine Authentifizierung** (kommt mit Phase 1, bevor ein anderer Bind als `127.0.0.1` verwendet wird).
- Host-Port: 8080 gehört auf dem Server openHAB, Cat nutzt deshalb 8090 (Inventar vom 2026-10-17).
- `fastapi.testclient` meldet eine Deprecation-Warnung zu `httpx`; später beobachten.

**Rollback**
- Lokal: `docker compose down` und Ordner löschen. Auf dem Server wurde noch nichts verändert.

## Phase 1: UI-Layout und WebSocket

**Gebaut**
- Login: `POST /api/login` (Passwort aus `CAT_PASSWORD`, Vergleich zeitkonstant), signiertes Sitzungs-Cookie (HttpOnly, SameSite=Strict, 7 Tage), Sperre nach 5 Fehlversuchen für 60 s, `GET /api/me`, `POST /api/logout`. Ohne Passwort kein Login (503). Das Cookie hat kein `Secure`-Flag, weil Cat im LAN per HTTP läuft; das ändert sich mit HTTPS (Phase 6).
- WebSocket `/ws`: nur mit Sitzung und passendem `Origin`; typisierte Events als Pydantic-Modelle (`backend/src/cat/ws/protocol.py`), TypeScript-Spiegel in `frontend/src/protocol.ts`, Beschreibung in `docs/protocol.md` (ein Test hält alle drei synchron). Beim Verbinden wird Chatverlauf, Stage und Widget-Stand erneut gesendet.
- Antwort vorerst Echo (wortweise gestreamt). Verlauf liegt im Speicher (Persistenz: Phase 8).
- Frontend: Dashboard mit Header (Status, Uhr/Datum, Wetter-Platzhalter, Abmelden), Widget-Spalte links (Platzhalter), Stage mit animiertem Cat-Orb in der Mitte (idle/listening/thinking/speaking), Chat rechts (Markdown, Leeren, Export als Markdown-Datei). Layout: breit drei Spalten, Tablet Widgets oben und darunter Stage/Chat, schmal untereinander.
- Wiederverbindung mit exponentiellem Backoff (1 s bis 15 s). Ist der Server nur weg, bleibt das Dashboard stehen; nur bei 401 geht es zur Anmeldung.

**Abnahme: bestanden (lokal, im Browser geprüft)**
- Anmelden, Nachricht senden, Echo erscheint live im Chat.
- Backend beendet: Anzeige wechselt auf "Getrennt, verbinde neu"; Backend gestartet: nach wenigen Sekunden wieder "Online" ohne Reload.
- Tests: Backend 19, Frontend 24 (u. a. Reconnect, Reducer, Login-Fehler, Ausfall bleibt im Dashboard).
- Beim Browser-Test gefunden und behoben: Ein Serverausfall warf zunächst fälschlich auf die Anmeldeseite zurück (jetzt nur bei 401; Test ergänzt).

**Offene Punkte**
- Nicht auf dem Server getestet (kein Zugriff): Verhalten des Cookies/Origin-Checks hinter echtem LAN-Hostnamen.
- `CAT_PASSWORD` und `CAT_SESSION_SECRET` müssen vor dem ersten Server-Start in die `.env` eingetragen werden.

## Phase 2: LLM, Tool-Calling und Stage

**Gebaut**
- `backend/src/cat/llm/`: eigene Schnittstelle (`LLMProvider`, `TextDelta`, `ToolCall`, `LLMError`), Implementierung mit LiteLLM (Streaming, Tool-Calls aus Teilstücken zusammengesetzt, Fehler in verständliche deutsche Meldungen übersetzt, ohne Schlüssel oder Interna). Standardmodell `anthropic/claude-haiku-5-5` (LiteLLM kennt es mit Tool-Unterstützung; gegen die Live-API nicht geprüft, siehe offene Punkte). LiteLLM nutzt die mitgelieferte Preisliste (`LITELLM_LOCAL_MODEL_COST_MAP`) und Telemetrie ist aus: kein Abruf von GitHub beim Start, offline lauffähig.
- `agent/`: Tool-Registry (Risikostufe pro Werkzeug schon vorgesehen), Agent-Schleife mit Schrittlimit (`CAT_AGENT_MAX_STEPS`, Standard 6), deutscher Systemprompt (kurz, 1-2 Sätze für Sprache, Stage-Regeln, aktuelle Zeit), Chatverlauf wird auf die letzten 30 Nachrichten begrenzt und normalisiert.
- Stage-Werkzeuge `show_html`, `show_chart`, `show_markdown`, `clear_stage`; Vorfilter (`stage/sanitize.py`: Größenlimits, entfernt iframe/object/embed/base/link/meta-http-equiv/externe Skripte). Die eigentliche Grenze ist die Sandbox im Browser.
- Frontend: HTML in `<iframe sandbox="allow-scripts">` ohne `allow-same-origin`, strikte CSP im Dokument (kein Netzwerk, Bilder nur `data:`), feste postMessage-Schnittstelle (nur `{"type":"cat.ready"}`, nur von diesem Frame). Diagramme mit Chart.js (nur benötigte Teile registriert, wird erst bei Bedarf nachgeladen; gewählt, weil klein, Canvas-basiert und für Balken/Linie/Torte/Ring ausreichend). Markdown mit `react-markdown` + GFM-Tabellen, ohne rohes HTML. Stage-Historie (bis 20) mit Blättern und Leeren; die Historie überlebt ein Neuladen.
- Ohne API-Schlüssel antwortet Cat im Chat mit einer klaren Anleitung statt mit einem Fehler.

**Abnahme (lokal)**
- Mit geskriptetem Pseudo-LLM im Browser geprüft: "Zeig mir eine analoge Uhr als HTML-Grafik" rendert eine laufende Uhr in der Sandbox; ein Balkendiagramm und eine Markdown-Tabelle erscheinen; Blättern (n / m) und Neuladen funktionieren.
- CSP praktisch geprüft: Ein `fetch()` aus dem Uhr-HTML an den eigenen Server wird blockiert (keine Anfrage im Netzwerkprotokoll).
- Tests: Backend 51 (Agent-Schleife mit gemocktem LLM, Stage-Events, Sanitizing, LiteLLM-Teilstücke, End-to-End über WebSocket), Frontend 42.
- **Nicht bestanden / offen: echter Modellaufruf.** Es gibt lokal keinen API-Schlüssel (und er gehört nicht in den Chat), deshalb ist weder die Qualität des erzeugten HTML noch der Modellname gegen die Live-API geprüft. Erster Test nach Eintragen von `ANTHROPIC_API_KEY`: "Zeig mir eine analoge Uhr als HTML-Grafik".

**Offene Punkte**
- Datenschutz: Mit dem Agenten gehen Chatinhalte an Anthropic (so im Plan vorgesehen).
- Docker-Image wächst durch LiteLLM deutlich; `mem_limit` wurde auf 768 MB angehoben (Messung folgt).
- LiteLLM ist eine große Abhängigkeit; die Version ist per `uv.lock` festgenagelt, Updates bewusst und einzeln einspielen.

## Phase 3: Live-Widgets

**Gebaut**
- Plugin-System nach `CLAUDE.md` Abschnitt 10: `plugins/base.py` (`Plugin`-Protokoll mit `start/stop/tools/widgets/intents/refresh`, `WidgetSpec`, `PluginContext`, `BasePlugin`), `PluginManager` (Start/Stopp, ein kaputtes Plugin legt weder Cat noch andere Plugins lahm, Refresh-Routing), Auswahl per `CAT_PLUGINS` (Standard `system,weather`). Plugin-Werkzeuge landen automatisch in der Tool-Registry des Agenten.
- Plugin `system` (psutil): CPU, RAM, Datenträger, Last und Uptime, Push per `widget.update` alle `CAT_SYSTEM_INTERVAL_S` Sekunden (Standard 3). Plattenzugriff im Thread, nichts blockiert den Event-Loop. Fehler erscheinen im Widget. Werkzeug `get_system_status`.
- Plugin `weather` (Open-Meteo, kein Schlüssel): Standort per `CAT_WEATHER_LAT/LON/NAME`, Cache (`CAT_WEATHER_TTL_S`, Standard 600 s), Refresh-Knopf mit Drossel (min. 5 s), deutsche Wettertexte aus WMO-Codes, Fehler sauber im Widget ("Wetterdaten nicht erreichbar (kein Internet?)"), bei Ausfall bleibt der letzte gute Stand sichtbar. Ohne Standort kein Netzwerkzugriff, stattdessen ein Hinweis. Werkzeug `get_weather`.
- Frontend: Widget-Darstellung nach `kind` (System mit Balken ab 85 % gelb/ab 95 % rot, Wetter mit 3-Tage-Vorhersage und Refresh, Uptime), Uhr/Datum im Header (clientseitig), Header zeigt das Wetter kurz an.
- Container: Datenträger-Widget misst die Partition von `/data` (`CAT_DISK_PATH`).

**Abnahme: bestanden (lokal, im Browser geprüft)**
- Werte aktualisieren sich ohne Reload (Cat-Uptime lief im Browser von 12 s auf 16 s; CPU/RAM laufen live).
- Wetter live gegen Open-Meteo abgerufen (mit lokalem CA-Bündel), Refresh-Knopf funktioniert.
- Ausfall getestet: Ohne das CA-Bündel blockiert Norton den Abruf, das Widget zeigt "Wetterdaten nicht erreichbar (kein Internet?)", Header "Wetter: nicht verfügbar", der Rest des Dashboards läuft normal.
- Docker-Stack lokal gebaut und gestartet: `healthy`, Login per API, Chat ohne Schlüssel liefert die Anleitung, Leerlauf ca. 50 MiB RAM.
- Tests: Backend 67, Frontend 53 (Plugins mit gemocktem Netzwerk, Cache und Drossel, Fehlerpfade, Manager-Isolation, Live-Push über WebSocket).
- Beim Testen gefundenen Fehler behoben: Der Refresh-Befehl über WebSocket fragte noch einen nicht vorhandenen Hook ab (Test hat es gezeigt).

**Hinweise**
- Im Container zeigen CPU, RAM, Last und Uptime die Werte des Hosts (bei Docker Desktop die der Linux-VM, daher lokal z. B. 7,7 GB statt 15,9 GB). Auf dem Debian-Server sind es die echten Serverwerte.
- Der Datenträger zeigt nur die Partition des Datenordners, nicht die USB-SSD mit der Nextcloud (rote Linie, wird nicht gemountet).
- Die Last wird unter Windows von psutil nur emuliert (auf dem Server korrekt).
- Der Wetter-Standort fehlt noch (`CAT_WEATHER_LAT/LON` in der `.env`).

**Offene Punkte**
- `.env` auf dem Server anlegen: `CAT_PASSWORD`, `CAT_SESSION_SECRET`, `ANTHROPIC_API_KEY`, Wetter-Koordinaten.
- Noch nicht umgesetzt (brauchen Server bzw. Freigaben): Server-Inventar (Schritt 2), Umsetzungsplan mit Freigabe (Schritt 3), Deployment nach `/srv/homelm`, Caddy-Route, Phase 4 (openHAB, braucht Adresse und Token) ff.

## Deployment Phase 0-3 auf dem Server (2026-10-17)

**Gemacht**
- Der Nutzer hat `catscastle` selbst zur Gruppe `docker` hinzugefügt und `/srv/homelm` angelegt. Inventar mit Docker-Daten: `docs/server-inventory.md`.
- Repo-Stand per `git archive | tar` nach `/srv/homelm` kopiert (ohne `.git`, ohne lokale Dateien). Image **auf dem Server** gebaut (`nice -n 19 ionice -c3`, ca. 2 Minuten, Image 630 MB), weil Docker Desktop auf dem PC die Engine nicht startete. Stack `homelm` mit einem Container `homelm-backend`, `mem_limit 768m`, `cpus 1.0`, Container-Benutzer 1000:1000 (Besitzer von `./data`).
- `/srv/homelm/.env` (Rechte 600) mit Bindung `192.168.0.10:8090`, zufällig erzeugtem `CAT_SESSION_SECRET` (nie angezeigt), Plugins `system,weather`.

**Abnahme: bestanden, mit Einschränkung**
- `/health` vom PC (LAN) erreichbar, `/api/me` ohne Login 401, Login ohne konfiguriertes Passwort 503, `ss` zeigt nur `192.168.0.10:8090`, Docker-Mapping `8000/tcp -> 192.168.0.10:8090`. Cat hat keine Caddy-Route und ist damit nicht über 80/443 erreichbar.
- Andere Dienste unverändert: gleiche Container wie vorher plus `homelm-backend`; Nextcloud (302), Trafficnetwork (200), Portainer aus dem LAN (200), openHAB (200). Cat im Leerlauf ca. 50 MiB; Server frei 5,0 GB, Last ca. 0,9 direkt nach dem Start.
- **Nicht geprüft:** Erreichbarkeit "von außen". Dafür fehlt ein Standpunkt außerhalb des Hauses. Cat lauscht nur auf der LAN-Adresse und hat keine Caddy-Route; ob der Router Port 8090 weiterleitet, sollte der Nutzer kurz in der Router-Oberfläche prüfen (keine Weiterleitung nötig und keine eingerichtet, soweit bekannt).
- **Noch offen für Login/Chat:** `CAT_PASSWORD` und `ANTHROPIC_API_KEY` in `/srv/homelm/.env` (als Kommentarzeilen vorbereitet), Wetter-Koordinaten, danach `docker compose up -d --no-build`.

**Rollback**
- `cd /srv/homelm && docker compose down` (ohne `-v`) stoppt Cat, nichts anderes ist betroffen. Image entfernen: `docker image rm homelm-backend`. Dateien in `/srv/homelm` löschen ist optional.

## Phase 4: Geräte (openHAB, Home Assistant gegen Mocks)

**Gebaut**
- Gemeinsames Gerätemodell und **Allowlist** `data/config/devices.yaml` (nur dort aufgeführte Geräte existieren für Cat; fehlerhafte Datei = keine Geräte). Risikostufen mit festen Untergrenzen je Typ (Schlösser, Türen, Garagen immer `high`, nicht absenkbar). Dokumentation: `docs/devices.md`, Beispiel `docs/devices.example.yaml`.
- **Steuerungsmodus** `CAT_DEVICE_CONTROL`: `readonly` (Standard), `test`, `full`. Prüfreihenfolge im Backend für Chat, Sprache und Panel gleich: Allowlist, Modus, Befehl, Bestätigung (nur `high`), erst dann das Backend.
- **Bestätigung im Backend erzwungen** (`confirm.request`/`confirm.response`/`confirm.resolved`): einmalige IDs, Ablehnung, Timeout (60 s) und fehlende Oberfläche ergeben "nicht ausgeführt".
- **Audit-Log** `data/audit.jsonl` für jeden Tool-Aufruf (auch Fehler und unbekannte Werkzeuge) und jeden Panel-Befehl, mit Maskierung und Kürzung.
- Plugin `openhab` (REST lesen/senden, SSE für Änderungen, Wiederverbindung, offline-Markierung) und Plugin `homeassistant` (REST + WebSocket nach der aktuellen HA-Dokumentation, nur Mocks, nicht aktiv). Werkzeuge `list_devices`, `get_state`, `set_state`, `show_devices`.
- Frontend: Geräte-Panel auf der Stage (Schalter, Dimmer-Regler, Rollladen, Thermostat, Schloss/Tür/Garage) mit Live-Zuständen, Geräte-Karte in der Widget-Spalte, Bestätigungsdialog (Fokus auf "Abbrechen", Escape lehnt ab, Ablauf lehnt ab).

**Abnahme**
- **Lesen gegen das echte openHAB: bestanden.** Lokal gestartetes Cat las die Zustände von 6 Test-Items vom Server (Licht, Dimmer, Rollo, Temperatur, Leistung), Leistungswerte änderten sich live per SSE (351,7 W, 352 W, 352,4 W).
- **Steuern gesperrt: bestanden.** Ein am Panel vorbei per WebSocket gesendeter Befehl wurde im Modus `readonly` abgelehnt, das echte Licht blieb aus (per REST gegengeprüft), der Versuch steht im Audit-Log.
- **"high" verlangt Bestätigung: bestanden (Tests).** Backend-Tests prüfen Zustimmung, Ablehnung, Timeout, fehlende Oberfläche, gefälschte und doppelte IDs; kein Pfad erreicht das Backend ohne Zustimmung.
- **Nicht geprüft: Schalten einer Test-Lampe per Chat gegen echtes openHAB.** Das braucht Ihre Freigabe (Modus `test` und ein als `test: true` markiertes Gerät, siehe offene Punkte). Gegen den Fake-Server ist es getestet.
- Tests: Backend 163, Frontend 71.

**Gefundene und behobene Fehler**
- Plugin markierte Geräte als offline, sobald ein SSE-Strom sauber endete (Flackern); jetzt nur noch bei Fehlern.
- Rollladen-Skala: openHAB 0 % = offen, Home Assistant 0 % = zu. Cat meldet überall "Prozent geschlossen" und rechnet bei HA um.
- openHAB-`Color`-Items liefern "H,S,B": Cat zeigt die Helligkeit.

**Offene Punkte**
- Entscheiden, welche Geräte Cat sehen darf (Vorschlag in `docs/devices.example.yaml`; auf dem Server liegt zunächst diese Auswahl harmloser Items, Modus `readonly`).
- Für Phase-4-Abnahme "Test-Lampe per Chat": Testgerät nennen, Modus `test` freigeben.
- Eine offene Rückfrage geht bei einem Verbindungsabbruch des Browsers verloren (der Server lehnt nach 60 s selbst ab, sicher).

## Phase 5: Fast-Path-Intents

**Gebaut**
- `backend/src/cat/intents/`: Textaufbereitung (Umlaute/ß, Füllwörter, Zahlwörter bis 100), Regel-Parser für An/Aus, Helligkeit, Rollläden, Heizung, Temperatur lesen, Zustand abfragen, Türen/Garage; Wortschatz in `synonyms.yaml` (plus Nutzerdatei `data/config/synonyms.yaml`); Raum- und Namenszuordnung mit rapidfuzz. Doku und Beispiele: `docs/intents.md`.
- Läuft **vor** dem Agenten (`dialog.py`) und über dieselben Prüfungen wie die Tools (Modus, Allowlist, Bestätigung bei `high`, Audit mit Quelle `fastpath`). Kein Raten: bei Mehrdeutigkeit, unbekanntem Raum oder Nicht-Gerätebefehl übernimmt der Agent. Standardraum (für Satelliten, Phase 7) vorbereitet.
- Antworten kurz und natürlich ("Okay, Küchenlicht ist an.").

**Abnahme: bestanden (Tests und Messung)**
- "Mach das Licht im Wohnzimmer an" bzw. "Mach das Licht in der Küche an" läuft ohne LLM-Aufruf (Ende-zu-Ende-Test mit einem LLM-Fake, der bei einem Aufruf fehlschlagen würde; ein unklarer Satz geht danach an den LLM).
- **Verarbeitungszeit** (Parser und Zuordnung): Median **0,11 ms** (13 Geräte), 0,9 ms (301 Geräte), Maximum 15,9 ms, also weit unter 100 ms. Der Backend-Aufruf kommt dazu.
- 37 Befehls- und Abfragesätze (inkl. Füllwörter, Umgangssprache, Zahlwörter) und 11 Abgabefälle parametrisiert getestet; Backend jetzt 242 Tests.
- **Nicht geprüft:** Erkennungsqualität mit echter Sprache (kommt erst mit Phase 6/7); Satzmuster gegen Ihre echten Gerätenamen (die Allowlist ist noch vorläufig).

**Gefundene und behobene Fehler**
- YAML liest die Schlüssel `on`/`off` als Wahrheitswerte: An/Aus-Wörter waren leer (Test hat es sofort gezeigt). Datei quotiert, Loader fängt es auch bei Nutzerdateien ab.
- Zusammengesetzte Raumwörter ("Terrassenlampen") verdeckten die Geräteklasse.

## Phase 8: Second Brain

**Gebaut**
- `memory/notes.py`: Markdown-Notizen mit Frontmatter unter `data/memory/<thema>/<titel>.md` (Quelle der Wahrheit, Pfadschutz, Größen- und Mengenlimits, gleiche Titel ergänzen). `memory/index.py`: SQLite-FTS5-Index als Wegwerf-Cache, gleicht sich bei jeder Suche mit den Dateien ab; Wortanfangs-Suche statt Stemmer; `VectorIndex`-Schnittstelle vorbereitet. `memory/service.py`: Werkzeuge `memory_search`, `memory_write`, `memory_list`, Kontext für den Prompt, Ablehnung von Geheimnissen. `memory/sessions.py`: Sitzungsverlauf als JSONL und Zusammenfassung alter Sitzungen in Notizen. Doku: `docs/memory.md`.
- Agent: relevante Erinnerungen werden vor der Antwort lokal gesucht und in den Systemprompt gegeben (`system_extra`); der Prompt erklärt, wann geschrieben wird.

**Abnahme: bestanden (Tests)**
- "Merk dir, dass ich Kaffee ohne Zucker trinke" wird als Datei `vorlieben/kaffee.md` gespeichert; in einer **neuen App-Instanz** (Neustart) mit **anderem Modell** (anderer Fake-Anbieter) landet die Erinnerung beim Satz "Wie trinke ich meinen Kaffee?" im Prompt, bei einer unabhängigen Frage nicht. Ein Test löscht außerdem die Index-Datei, danach wird aus den Dateien neu aufgebaut.
- Backend 265 Tests.
- **Nicht geprüft:** Verhalten mit dem echten Modell (kein API-Schlüssel), Trefferqualität bei vielen Notizen, Zusammenfassung gegen die Live-API.

**Gefundene und behobene Fehler**
- SQLite-Verbindungen wurden nach `with` nicht geschlossen (Datei blieb offen; unter Windows ein Fehler, unter Linux ein Handle-Leck). Jetzt immer geschlossen.
- Mein Muster gegen Geheimnisse enthielt durch einen Patch-Fehler ein Backspace-Zeichen statt `\b`; der Test hat es sofort gezeigt.

**Offene Punkte**
- Notizen und Sitzungsverläufe liegen im Klartext in `data/`: in die Sicherung aufnehmen.

## Phase 9: Offline-Fallback, Sandbox, eigene Integrationen

**Gebaut**
- **Offline-Fallback** (`llm/fallback.py`, Doku `docs/offline.md`): `FallbackProvider` schaltet auf ein lokales Modell (Ollama, Standardvorschlag `ollama/qwen3:4b`), wenn der Cloud-Anbieter **nicht erreichbar** ist (nicht bei falschem Schlüssel oder Modellnamen, nie mitten in einer Antwort), mit 60 s Abkühlzeit, damit nicht jede Nachricht in den Timeout läuft. Qwen3-Denkblöcke werden entfernt (`ThinkFilter`, `/no_think`). Neues Ereignis `provider.state`; der Kopf zeigt "Modell: ..." bzw. gelb **"Offline-Modell: ..."**. Der Ollama-Container (`mem_limit 3,5 GB`, Modell entlädt nach 2 Minuten) liegt hinter dem Compose-Profil `offline`.
- **Code-Sandbox** (`sandbox/`, `cat/sandbox/`, Doku `docs/sandbox.md`): Tool `run_python` in eigenem Container ohne Netzwerk, schreibgeschützt, ohne Capabilities, 512 MB, 64 Prozesse; Datei-Austausch statt Docker-Socket; Text und PNG-Diagramme gehen an Modell bzw. Stage.
- **Eigene Integrationen** (`plugins/pending.py`, `plugins/external.py`, Doku `docs/plugins-pending.md`): `propose_plugin` legt Vorschläge nur in `data/plugins/pending/` ab; geladen wird nur von Hand Freigegebenes aus `active/`, und nur wenn es in `CAT_PLUGINS` steht.

**Entscheidung zum RAM (wie vom Nutzer vorgegeben):** Der Server hat 7,5 GB RAM (kein Upgrade), davon verfügbar rund 5 GB inklusive Datenbank-Cache, bei bereits belegtem Swap. Ein geladenes Qwen3-4B braucht 3 bis 3,5 GB. Der Fallback ist daher **vorerst deaktiviert** (`CAT_FALLBACK_MODEL` leer, Ollama-Container nicht gestartet). Die Umschaltlogik ist vollständig gebaut und getestet, sie wird mit einem RAM-Upgrade nur noch eingeschaltet (Schritte in `docs/offline.md`). Fast-Path und Geräteanzeige laufen auch ohne Internet.

**Abnahme (lokal, Tests): bestanden**
- Cloud nicht erreichbar -> Fallback antwortet, Anzeige wechselt auf "Offline-Modell", nach der Abkühlzeit zurück; Konfigurationsfehler werden nicht verdeckt (Backend-Tests, inkl. WebSocket-Ende-zu-Ende).
- Python-Code nur über den Sandbox-Client, nie im Cat-Prozess; Ergebnis, Fehler, Zeitlimit, Bilder, tote Sandbox getestet. Ein erzeugtes Plugin ist ohne Freigabe inaktiv (auch bei Eintrag in `CAT_PLUGINS`), Vorschläge werden nie ausgeführt.
- Backend 309 Tests (1 übersprungen: der echte Worker braucht POSIX, wird auf dem Server in Docker geprüft).
- **Nicht geprüft:** Ollama/Qwen3 mit echtem Modell (bewusst nicht aktiviert, siehe RAM-Entscheidung; Antwortzeit und Qualität bleiben unbekannt), "Internet getrennt" am echten Server.

**Gefundene und behobene Fehler**
- `ThinkFilter` gab einen zurückgehaltenen Tag-Anfang am Ende nie frei (Antwort "x <th" verlor Text): `flush()` ergänzt.

## Deployment Phase 4-9 auf dem Server (2026-10-17)

**Gemacht**
- Repo-Stand nach `/srv/homelm`, Images auf dem Server gebaut (`nice -n 19 ionice -c3`): `homelm-backend` (646 MB) und `homelm-sandbox` (416 MB). Stack `homelm` besteht jetzt aus `homelm-backend` und `homelm-sandbox`; Ollama bleibt hinter dem Profil `offline` und läuft **nicht**.
- Cat hat ein festes Subnetz (`172.28.250.0/24`); die Container-Liste der übrigen Dienste ist vor und nach jedem Deployment unverändert geblieben. Cat im Leerlauf ca. 52 MiB, Sandbox ca. 7 MiB; Server-Last 0,2 bis 0,5, frei ca. 5 GB.
- Auf dem Server liegt eine vorläufige Allowlist `data/config/devices.yaml` (6 harmlose Items, Kopie von `docs/devices.example.yaml`), Modus `CAT_DEVICE_CONTROL=readonly`.

**Sandbox auf dem Server geprüft (über den Cat-Client): bestanden**
- Rechnen, Fehlerausgabe und ein matplotlib-Diagramm (1 Bild, ca. 1 s) funktionieren.
- Kein Netzwerk (`socket` scheitert mit OSError), kein DNS (gaierror), Dateisystem schreibgeschützt, Umgebung ohne Secrets, 900-MB-Allokation endet mit MemoryError, Endlosschleife wird nach dem Zeitlimit beendet (SIGKILL), Fork-Bombe stoppt beim Prozesslimit (61 Kinder), danach nur 5 Prozesse im Container.
- Gefundener Fehler: Verwaiste Kindprozesse blieben als Zombies stehen (der Worker war PID 1 ohne Reaper) und füllten das Prozesslimit dauerhaft; `docker exec` und neue Aufträge scheiterten. Behoben mit `init: true` und `killpg` nach jedem Auftrag, erneut geprüft.
- Im Container sind `/srv` und `/mnt` leere Basisordner, keine Hausdaten.

**Noch offen (braucht den Nutzer)**
1. **ufw-Regel** für den Weg Cat -> openHAB (sonst bleiben alle Geräte "offline"): `sudo ufw allow from 172.28.250.0/24 to any port 8080 proto tcp comment 'HomeLM zu openHAB'`. Cat zeigt bis dahin im Log "openHAB ist nicht erreichbar".
2. In `/srv/homelm/.env` eintragen (Variablennamen, nie im Chat): `CAT_PASSWORD`, `ANTHROPIC_API_KEY`; Wetter: `CAT_WEATHER_LAT`, `CAT_WEATHER_LON`, `CAT_WEATHER_NAME`. Danach `cd /srv/homelm && docker compose up -d --no-build`.
3. Entscheidungen: welche Geräte Cat sehen darf (Allowlist), Test-Lampe für die Abnahme "per Chat schalten", Modus `test`/`full`.
4. RAM-Upgrade (16 GB) für den Offline-Fallback.

**Rollback**
- Phase 4 bis 9 zurücknehmen: ältere Image-Stände gibt es nicht als Tag; Rollback = Repo auf einen früheren Commit zurücksetzen (z. B. `06ae227` = Phase 0-3), neu kopieren und `docker compose build && docker compose up -d --no-build`. Cat stoppen: `cd /srv/homelm && docker compose down` (ohne `-v`), das beendet beide Container und berührt nichts anderes.

## Phase 6: Sprachpipeline

**Gebaut**
- `backend/src/cat/voice/`: `vad.py` (Silero-VAD v6 als ONNX direkt mit onnxruntime, ohne torch; Segmentierung mit Hysterese, Vorlauf, Mindestlänge, einstellbarer Pause, Zeitlimit), `stt.py` (faster-whisper, int8, eigener Thread mit `nice`, Warmlauf, Filter gegen erfundene Standardsätze), `tts.py` (Piper, deutsche Stimme, satzweise), `sentences.py` (Satzteiler für den Strom des LLM), `pipeline.py` (`VoiceEngine`, `VoiceSession`: Halbduplex, STT -> Dialog -> TTS, Latenzmessung je Stufe), `setup.py` (Modelle laden, Hinweistext mit Raum- und Gerätenamen).
- `ws/voice.py`: WebSocket `/ws/voice` und `GET /api/voice` (Protokoll: `docs/voice-protocol.md`). Der Dialog liefert jetzt ein `Reply` (Antworttext, Zeit bis zum ersten Wort) und streamt Textteile an die Sprachausgabe; Antworten für Sprache bekommen die Vorgabe "1 bis 2 Sätze, kein Markdown".
- Frontend: Mikrofon-Knopf im Chat (AudioWorklet auf 16 kHz PCM16, Wiedergabe der Antwort, Latenzanzeige). Bei `http://<IP>` ist der Knopf gesperrt und erklärt es (Browser verlangen HTTPS oder localhost).
- Testwerkzeug `scripts/voice_roundtrip.py` (WAV oder `--say` durch die ganze Pipeline, Antwort als WAV, Latenzen), Vorladen der Modelle mit `scripts/download_models.py`. Doku: `docs/voice.md`.

**Abnahme (lokal, echte Modelle): bestanden**
- Gesprochen "Wie warm ist es draußen" (von Piper erzeugt) -> Silero erkennt Beginn und Ende -> Whisper base erkennt den Satz -> der Fast-Path liest den **echten** Außentemperatur-Wert aus Ihrem openHAB (12,21 °C) -> Piper spricht die Antwort in 4,1 s. Latenz ab Ende der Äußerung: Erkennung 394 ms, erstes Wort 413 ms, **erstes Audio 525 ms** (plus die eingestellte Pause von 1,5 s bis zum Sprachende).
- Tests: Backend 335 (davon 1 mit echten Modellen: Sprache -> VAD -> STT, und Stille ergibt keinen Text), Frontend 90.

**Gefundene und behobene Fehler**
- Der Satzteiler trennte "z. B." (Ausnahme saß an der falschen Stelle des Regex).
- Whisper base hört "Küche" als "Kiche"; der Hinweistext mit Raumnamen ist dafür da (auf dem Server gegen `small` zu messen).
- Windows-Eigenheit in Tests: Timer unter 15 ms feuern sofort, daher scheinbare Null-Zeiten; Tests nutzen jetzt 50 ms.

## Phase 7: Satellit

**Gebaut**
- **Server:** `satellites.py` (Register in `data/config/satellites.yaml`: je Satellit ID, Raum, **SHA-256-Hash** des Tokens, nie Klartext; kaputte Datei = niemand kommt herein; Sperre nach 10 Fehlversuchen), Anmeldung am `/ws/voice` per `Authorization: Bearer` (Browser weiter per Cookie), **Raum aus der Registrierung** (der Satellit kann ihn nicht selbst festlegen), `GET /api/satellites`, mehrere Satelliten gleichzeitig (Anfragen werden nacheinander bedient, Sprache wartet bis zu 30 s auf ein laufendes Gespräch). `scripts/satellite_token.py` legt Satelliten an und zeigt das Token genau einmal.
- **Satellit** (`satellite/`, eigenes Paket, Python 3.11, systemd-Dienst): `config.py` (Validierung, `ws://` nur im lokalen Netz), `audio.py` (Mikrofon/Lautsprecher über sounddevice, Signalton), `wakeword.py` (openWakeWord mit ONNX; mitgelieferte Modelle zum Testen, eigenes Modell möglich), `client.py` (Zustandsmaschine WAKE -> BEEP -> STREAM -> THINK -> PLAY; vor dem Wake-Word verlässt kein Audio das Gerät; "Continue conversation" nach Rückfragen; Sperrzeit gegen Selbstauslösung; Watchdog; Wiederverbindung mit wachsender Wartezeit 2 bis 30 s), `__main__.py` (`--list-devices`, `--test-speaker`, `--test-mic`).
- Anleitungen: `docs/satellite.md` (Pi einrichten, Schritt für Schritt), `docs/wakeword.md` (eigenes "Hey Cat" trainieren nach der openWakeWord-Dokumentation), Protokoll `docs/voice-protocol.md`.

**Abnahme**
- **Bestanden (Tests, echter Server + echter Satelliten-Code mit simuliertem Audio):** Anmeldung per Token, Wake-Word -> Streaming -> gesprochene Antwort -> zurück in den Wartezustand; der Raum des Tokens bestimmt "Licht an" (ein Satellit, der sich als "Flur" ausgibt, schaltet trotzdem die Küche); zwei Satelliten gleichzeitig, jeder bekommt seine Antwort; falsches Token abgewiesen, Sperre nach Fehlversuchen; Token-Skript und Server-Register passen zusammen.
- Tests: Backend 351, Satellit 28.
- **Nicht abgenommen:** "Hey Cat, schalte das Licht an" im Raum. Es fehlt echte Hardware (Pi, Mikrofon, Lautsprecher) und ein trainiertes "Hey Cat"-Modell. Ungeprüft sind echtes Audio über `sounddevice`, openWakeWord auf einem echten Pi, die systemd-Einheit und die Hörqualität im Raum.

**Gefundene und behobene Fehler**
- Die Sperrzeit gegen Selbstauslösung wurde schon beim Verbinden gesetzt (hätte mit unbewegter Uhr jede Auslösung geschluckt); gilt jetzt nur nach einem beendeten Gespräch.

**Offene Punkte**
- Raspberry Pi, USB-Konferenzlautsprecher, `docs/satellite.md` durchgehen; "Hey Cat" trainieren (`docs/wakeword.md`).

**Messung und Abnahme auf dem Server (2026-10-17)**
- Modelle werden beim ersten Start automatisch geladen (Whisper von huggingface.co, Stimme von huggingface.co/rhasspy/piper-voices; reine Downloads, 666 MB in `data/models` bei `small`). Bereit nach 5 s (Modelle vorhanden) bzw. 21 s (mit Download).
- **STT-Wahl nach Messung:** `small` (siehe Tabelle in `docs/voice.md`): 2,4 bis 2,6 s Erkennung, 3 von 4 Testsätzen wortgetreu; `base` 1,2 bis 1,6 s, aber 2 von 4 falsch. Preis: ca. 950 MiB RAM für Cat statt 430 MiB.
- **Gesprochene Frage rein, gesprochene Antwort raus: bestanden.** Erst mit `scripts/voice_roundtrip.py` im Container, dann mit dem **echten Satelliten-Code von diesem PC über das LAN zum Server** (Token, Wake-Word simuliert, Frage von Piper gesprochen, Whisper small erkennt "Wie warm ist es draußen?", Fast-Path, Piper-Antwort mit 2,4 s Audio zurück). Latenz dieses Laufs ab Ende der Äußerung: Erkennung 1,9 s, erstes Audio 4,1 s (davon 2 s Warten auf das nicht erreichbare openHAB), dazu 1,5 s Pause bis zum Sprachende.
- Die Antwort lautete "Außentemperatur ist gerade nicht erreichbar.", weil die ufw-Regel für den Weg zu openHAB noch aussteht (Fehler wird sauber gesprochen statt zu hängen; Verbindungsversuch gibt nach 2 s auf).
- Der Test-Satellit wurde danach wieder aus `satellites.yaml` entfernt; ein anderes Token wird vom Server abgewiesen.

**Endzustand Server:** Container `homelm-backend` (ca. 950 MiB) und `homelm-sandbox` (ca. 4 MiB), die zwölf übrigen Container unverändert (Up 3 bis 6 Tage). RAM verfügbar ca. 3,9 GB, Swap 690 MB, Last 0,6, Platte 41 % (128 GB frei, Cat-Daten 666 MB, Docker-Images 7 GB gesamt).


## Phase 10: Lokal zuerst, Claude nur für den Rest (2026-10-17)

Auftrag des Nutzers (ausdrücklich): Claude über das Abo einbinden (keinen API-Schlüssel kaufen), das lokale Modell aktivieren und testen, das lokale Modell hat Priorität 1, Claude nur für das, was es nicht kann, Second Brain einrichten (falls noch nicht) und Claude lesenden Zugriff geben. Diese Anweisung ersetzt meine frühere Empfehlung gegen den Abo-Weg. Grundlage sind Hilfecenter und CLI-Doku (Stand 07.10.2026: `claude -p` zählt gegen das Abo-Limit, nur persönlicher Gebrauch, kein Auslesen von Anmeldedaten).

**Gebaut**
- `llm/ollama.py`: eigener Client für Ollamas native API (`/api/chat`): `think:false`, `num_ctx`, `num_thread`, `keep_alive`, Werkzeugaufrufe mit Argumenten als Objekt, ThinkFilter, Fehler als `LLMError(unavailable)`. Bewusst ohne LiteLLM (Optionen je Anfrage, weniger Abhängigkeiten im Pfad).
- `agent/router.py` (`RoutedResponder`), `agent/prompt.py` (kompakter lokaler Prompt, Kontext vor der Nutzernachricht), `agent/loop.py` (`escalate_tool`, `extra_in_user`), `agent/tools.py` (`Escalation`, `ToolRegistry.only`): lokal zuerst; Weitergabe an Claude bei `ask_claude`, ausdrücklicher Bitte, Ausfall, zu vielen Schritten oder leerer Antwort. Der Fast-Path läuft davor und fragt nie Claude.
- `claude/` (`bridge.py`, `budget.py`, `text.py`): Brücken-Client, Tageslimit (`data/claude-usage.json`) mit Pausen nach Limit- oder Anmeldefehler, Prompt-Bau (Gespräch plus Gedächtnis-Treffer), ```html-Blöcke gehen auf die Stage, Fußzeile "Antwort von Claude".
- `claude-bridge/` (Node, ohne Abhängigkeiten) und Compose-Dienst `claude-bridge` (Profil `claude`): Claude-Code-CLI 2.1.302 festgenagelt, `--restricted`, nur `Read/Grep/Glob` auf das schreibgeschützt eingehängte Gedächtnis, `dontAsk`, ohne MCP und Sitzungsspeicher, ein API-Schlüssel wird nie weitergereicht, Token nur in `claude.env`. Container: read_only, cap_drop ALL, 768 MB, 1 CPU, kein veröffentlichter Port.
- Anzeige: Kopf zeigt "Claude antwortet: sonnet" während einer Weitergabe; Audit-Eintrag `claude_escalation` je Frage.
- Weitergabe-Regeln im Router (Fund aus dem Test auf dem Server: Auf "Zeig mir eine animierte Uhr" sagte das kleine Modell nur "kann ich nicht", statt `ask_claude` aufzurufen): Schlüsselwörter für sicher zu schwere Aufgaben (animiert, HTML, zeichne, programmiere, Code schreiben) gehen direkt an Claude; Absagen im Antwortanfang (120 Zeichen werden zurückgehalten) werden verworfen und an Claude gegeben, solange Claude verfügbar ist.
- Vorwärmen des Modells beim Start und beim Öffnen der Oberfläche (erste Antwort nach Kaltstart: 9 bis 20 s statt 77 s).
- `scripts/local_eval.py` (Prüfung mit echten Fragen auf einer Datenkopie), Doku `docs/claude.md`, `docs/offline.md` neu (Messwerte, Korrektur `ollama_chat/` und Modellwahl), `CLAUDE.md` angepasst.

**Second Brain:** war bereits eingerichtet (Phase 8, `docs/memory.md`). Neu: lesender Zugriff für Claude auf zwei Wegen (Treffer im Prompt plus schreibgeschützter Ordner in der Brücke). Schreiben bleibt beim lokalen Agenten.

**Messung lokales Modell (Server, 2026-10-17)** (Tabelle in `docs/offline.md`)
- `qwen3:4b` (der aktuelle Tag ist das Thinking-Modell) war unbrauchbar: 440 s für "Hallo, wer bist du?", `think:false` wird ignoriert. `qwen3:4b-instruct-2507-q4_K_M`: 10 Token/s, einfache Frage 4 bis 5 s, mit Werkzeug 30 bis 50 s, Kaltstart bis 75 s.
- 6 Threads auf `cpus: 3` drosselten auf 2,4 Token/s; mit 3 Threads sind es 10 Token/s.
- RAM: Ollama 3,06 GiB, danach ca. 1,2 GB verfügbar, kein Speicherdruck (PSI 0), kein Swap-Verkehr während der Antworten, Nextcloud `status.php` unverändert 15 ms. **Aber:** Der belegte Swap wuchs im Lauf des Tests von ca. 0,8 auf ca. 3,1 GB (kalte Seiten anderer Dienste wurden ausgelagert; Image-Builds auf dem Server spielten mit). Danach im Leerlauf kaum Verkehr (PSI avg300 0,4 %), Nextcloud-Login 30 bis 70 ms, Trafficnetwork 7 ms. Knapp: das RAM-Upgrade bleibt die wichtigste Verbesserung; wird es zäh, `CAT_LOCAL_KEEP_ALIVE` auf 2m senken oder `CAT_LOCAL_MODEL` leeren.
- Qualität (7 Testfragen): Rechnen, Geräteliste und Gedächtnis schreiben/lesen korrekt. Gedicht und lange Geschichte mäßig (Deutsch im Detail schwach), "animierte Uhr" ohne Claude nicht lösbar: genau die Fälle für Claude. Gefundene Schwäche: Antwort in der Ich-Form statt "du" (Prompt nachgebessert, nicht erneut gemessen).

**Abnahme**
- **Bestanden:** Backend 421 Tests (davon 70 neu: Ollama-Client, Router, Claude-Texthilfen, Budget, Brücken-Client, Vorwärmen), Frontend 91, Brücke 15 (Node, mit Attrappe der CLI). Lokales Modell auf dem Server mit echten Fragen (s. o.). Brücken-Container läuft; die echte CLI nimmt alle Flags an und meldet ohne Token sauber `auth`; das Gedächtnis ist dort schreibgeschützt.
- **Nicht abgenommen:** ein echter Aufruf an Claude. Dafür fehlt das Token des Nutzers (`claude setup-token`, Schritte in `docs/claude.md`). Ob die Flagkombination mit echtem Token wie erwartet antwortet (insbesondere `--restricted` zusammen mit OAuth-Token und `Read/Grep/Glob`), ist **ungeprüft**; bei Problemen ist `CLAUDE_RESTRICTED=0` der erste Schalter.
- openHAB-Verbindung vom Container: seit der ufw-Regel des Nutzers in Ordnung (REST 496 Items, SSE-Strom läuft). Der Wetter-Abruf lieferte einmal 503 von Open-Meteo (vorübergehend).

**Entscheidungen**
- Modell `qwen3:4b-instruct-2507-q4_K_M`, Kontext 4096, 3 Threads, `keep_alive` 10 min (Kompromiss zwischen Wartezeit und RAM).
- Kleine Werkzeugauswahl für das lokale Modell (ohne `show_html`, `propose_plugin`): spart Prompt-Token, die auf der CPU Sekunden kosten; solche Aufgaben gehen an Claude.
- Die Antwort von Claude wird als Ganzes geholt und im Chat in Stücken gezeigt (kein Live-Strom), weil Zwischentexte bei Werkzeugschritten sonst im Chat landen würden.

**Offene Punkte (brauchen den Nutzer)**
1. `claude setup-token` ausführen, Token in `/srv/homelm/claude.env` eintragen, `CAT_CLAUDE_URL=http://claude-bridge:8099` in `.env`, Brücke und Cat neu starten (`docs/claude.md`, Abschnitt "Einrichten").
2. Entscheidung, ob die Notizen für Claude lesbar sein sollen (`CAT_CLAUDE_MEMORY`, Standard an).
3. RAM-Upgrade; Allowlist-Auswahl, Test-Lampe, Modus `test`/`full` (Phase 4); HTTPS für das Browser-Mikrofon; Raspberry Pi.

**Rollback**
- Lokal zuerst aus: `CAT_LOCAL_MODEL` in `.env` leeren, `docker compose up -d --no-build backend` (alter Cloud-Modus). Claude aus: `CAT_CLAUDE_URL` leeren und `docker compose --profile claude stop claude-bridge`. Ollama stoppen: `docker compose --profile offline stop ollama`. Die Modelle liegen in `data/ollama` (eigener Ordner). Code: Stand vor Phase 10 ist Commit `840b15e`.

## Phase 11: HUD-Arbeitsraum (2026-10-17)

Auftrag des Nutzers: Oberfläche nach den Vorlagen (Iron-Man/Jarvis-Desktops) komplett neu: ein riesiger Arbeitsraum, in der Mitte die Darstellung von Cat, ringsum Widgets, die sich dem Platz anpassen; Klick auf die Mitte öffnet den Chat, sonst kann man immer sprechen; die Kopfzeile bleibt.

**Echter Claude-Test vorab (Token des Nutzers eingetragen): bestanden**
- Brücke meldet `"token":true`. "Frag Claude: Was ist die Hauptstadt von Australien?" → korrekte Antwort mit Vermerk "Antwort von Claude" (2,5 s, im Audit-Log `claude_escalation`).
- "Zeig mir auf der Stage eine animierte Uhr" → Router schickt es direkt an Claude, der ```html-Block wird für die Stage herausgelöst (8,9 s).
- Zugriff auf das Gedächtnis: Mit einer vorübergehenden Testnotiz ("Meerschwein Keks") beantwortete Claude eine Frage nach dem Haustier aus den Notizen. Die Testnotiz ist wieder gelöscht. Offen bleibt, ob dabei Claudes eigene Suche (Grep/Read) oder nur der FTS-Treffer im Prompt gewirkt hat; beide Wege sind aktiv.
- `claude.env` gehört `root` (Rechte 600): ich kann sie nicht lesen und die Brücke nicht selbst neu erzeugen; der Nutzer hat sie mit erhöhten Rechten gestartet. Das ist gewollt (Token bleibt geschützt), bei künftigem Neustart der Brücke braucht es `sudo docker compose ...` oder `sudo chown`.

**Gebaut (frontend/src)**
- `components/Dashboard.tsx`: Vollbild-Arbeitsraum mit Raster-Hintergrund. Spalten `links | Kern | rechts` (Breite `1fr 2.1fr 1fr`), die Widgets teilen sich die Höhe (flex, Schrift und Ringe skalieren mit `vh`, Überlauf scrollt innen). Unter 1024 px stapelt alles (Kern zuerst).
- `hud/CatCore.tsx`: animierter Kern aus rotierenden Ringen, Skala, rotem Akzentbogen und leuchtender Kugel; Zustände wartet/hört/denkt/spricht ändern Tempo, Farbe und Wellen (Reduced-Motion respektiert). **Klick auf den Kern öffnet den Chat.**
- `hud/ChatOverlay.tsx`: Chat als undurchsichtige Glasfläche über dem Arbeitsraum (Esc, Hintergrund-Klick oder Knopf schließen; Eingabefeld hat sofort den Fokus).
- `hud/Caption.tsx`: letzte Frage und Antwort unter dem Kern, Mikrofon-Knopf und Zustandstext. Klick öffnet den Chat.
- **Immer sprechen:** `useVoice(connected, autoStart)` startet das Mikrofon von selbst, sobald die Sprache auf dem Server bereit ist (merkt sich "aus" im Browser, startet nach Verbindungsabbruch neu, weckt den Audio-Kontext bei der ersten Berührung). Auf `http://` im LAN sperren Browser das Mikrofon: der Hinweis steht unter dem Kern (HTTPS über Caddy ist weiter offen, braucht Ihre Freigabe).
- `hud/Hud.tsx` (Glas-Panel mit Eckklammern, Ringanzeige), `hud/TimeWidgets.tsx` (Datum im Ring, Uhr im Ring), Widgets neu gestaltet (System als zwei Ringe plus Balken, Wetter, Uptime, Geräteliste mit Zustandspunkten). Stage liegt als Fläche über dem Kern ("Ausblenden" gibt ihn frei, "Leeren" löscht). Kopfzeile bleibt (HUD-Optik, Datum entfernt, da im Ring).
- Entfernt: `Orb`, `WidgetColumn`.

**Abnahme**
- Frontend 108 Tests (vorher 91), `tsc` sauber, Build 428 kB. Im Browser (lokaler Dev-Server, Anmeldung mit Testpasswort): Anmeldeseite, Arbeitsraum, Chat-Overlay, Stage über dem Kern und Mobilansicht (375 px) angesehen und in Ordnung.
- **Nicht geprüft:** größere Bildschirme (die Vorschau des Browser-Panels war nur 800x366 px groß; die Emulation größerer Fenster wurde abgeschnitten dargestellt), echtes Mikrofon-Autostart im Browser (braucht HTTPS oder localhost mit Server-Sprache), Touch-Bedienung.

## Phase 12: HTTPS, freier Arbeitsraum, Dateien ablegen (2026-10-17)

**HTTPS für das Browser-Mikrofon (gewählt: Cat-eigenes HTTPS, kein Eingriff in Caddy)**
- `cat.serve` startet zwei Listener in einem Prozess: HTTP (8000, Satelliten, Health-Check) und HTTPS (8443 im Container, `https://192.168.0.10:8490` auf dem Server; 8443 war durch openHAB belegt). Das Login-Cookie ist über HTTPS `Secure`.
- `scripts/make_certs.sh`: eigene CA (10 Jahre) und Serverzertifikat (800 Tage, bis 25.12.2028, SAN: 192.168.0.10, homeserver, localhost). Der CA-Schlüssel liegt außerhalb von `data/` (`/srv/homelm/ca-private`, Cat-Container sieht ihn nicht). Die öffentliche `ca.crt` wurde Ihnen als Datei geschickt; Anleitung je Gerät in `docs/https.md`.
- Geprüft: Zertifikat gegen die CA verifiziert (für `homeserver` und die IP), `/health` und Login-Seite über HTTPS 200, HTTP 8090 unverändert. **Nicht abgenommen:** Browser-Test mit Mikrofon. Der Norton-Web-Schutz auf Ihrem PC ersetzt das Zertifikat durch ein eigenes "Untrusted Root", bis die CA in Windows installiert ist.
- Ein Fehlstart gehört dazu: Der erste Neustart scheiterte am belegten Port 8443, Cat war dadurch etwa eine Minute aus, bis ich den Port auf 8490 legte.

**Freier Arbeitsraum** (`frontend/src/lib/layout.ts`, `hooks/useLayout.ts`, `hud/CanvasItem.tsx`, `hud/LayoutToolbar.tsx`)
- Alle Elemente (Datum, Uhr, System, Uptime, Wetter, Geräte, Dateien, Cat-Kern, Sprache, Stage) sind frei verschieb- und skalierbar (Maus, Touch, Tastatur), ausblendbar, mit Stapelreihenfolge; Rechtecke in Anteilen der Fläche, gespeichert im Browser. Ab 1024 px; darunter bleibt die gestapelte Ansicht. Details: `docs/ui.md`.

**Dateien per Drag-and-drop** (`backend/src/cat/files.py`, `api_files.py`, Frontend `useFileDrop`, `useFiles`, `FilesPanel`, `UploadStatus`)
- Upload überall ins Fenster ziehen oder per "Datei wählen": gespeichert in `data/inbox` (25 MB je Datei, 500 MB gesamt, bereinigte Namen, Audit-Log, Login und Origin-Prüfung, Auslieferung mit `nosniff` und Sandbox-CSP). Bilder und Texte erscheinen sofort auf der Stage (neue Stage-Art `image`). Werkzeuge `list_files` und `read_file` für das lokale Modell; Claude sieht den Ordner schreibgeschützt unter `/inbox` (auch Bilder und PDFs).

**Abnahme**
- Backend 440 Tests (+14 Dateien, +5 HTTPS), Frontend 133 Tests (+25: Layout-Logik, Anpassen per Tastatur und Zeiger, Speichern/Laden, Ausblenden, Drop und Upload mit Statusmeldungen), Brücke 16. Im Browser (lokaler Dev-Server): Arbeitsraum, Anpassen-Modus mit Griffen, echtes Ziehen eines Widgets, Drag-and-drop einer Markdown-Datei (Ablagefläche, Upload, Stage, Dateiliste, Statusmeldung) angesehen und in Ordnung.
- **Nicht geprüft:** echte Datei aus dem Explorer (die Browser-Steuerung kann nur ein simuliertes Drop-Ereignis senden), Skalieren per Touch auf einem Tablet, Claude liest eine abgelegte PDF (die Brücke muss dafür mit der neuen Compose-Datei neu erzeugt werden).
- **Offen (braucht Sie):** `claude.env` gehört `root` (Rechte 600), ich kann die Brücke nicht neu erzeugen. Für den Dateizugriff von Claude einmal ausführen: `cd /srv/homelm && sudo docker compose --profile claude up -d --force-recreate claude-bridge`.

**Nachbesserung (2026-10-17, auf Wunsch):** Kein Bearbeiten-Knopf mehr, die Widgets bedienen sich wie Fenster: Balken oben zum Verschieben, Ecke unten rechts zum Skalieren, immer aktiv. Cat und die Sprachzeile sitzen **fest in der Mitte** (nicht verschiebbar, ein gespeicherter anderer Platz wird ignoriert). Beim Ziehen wird nichts mehr markiert. Frontend 135 Tests; im Browser das Verschieben am Balken und das Skalieren an der Ecke ausprobiert (ein Fehlgriff markierte Text, daher die Auswahlsperre). Außerdem hat jemand beim Testen echte Bilder in den lokalen Dev-Server gezogen: Drop von Bildern aus dem Explorer funktioniert (Stage zeigt das Bild).

## Phase 13: Öffentlicher Zugang ai.catscastlecloud.de (2026-10-17)

Auf ausdrücklichen Wunsch des Nutzers (Abweichung von "Cat nicht aus dem Internet erreichbar"), Absicherung gewählt: Caddy-Login plus Cat-Login. Anleitung, Diff und Rollback: `docs/public-access.md`.
- **Cat-Seite (mein Stack):** Cat tritt dem Netz `docker_proxy` bei (Alias `cat-server`), `CAT_TRUSTED_PROXIES=172.19.0.0/16` (X-Forwarded-* nur von dort), Anmelde-Sperre je echter Client-IP plus **globale Sperre** (20 Fehlversuche aus dem Internet in 10 min sperren die Anmeldung von außen, das Heimnetz ist ausgenommen), Cookie hinter dem Proxy `Secure`. Getestet (Proxy-Header, Sperren, Spoofing-Schutz).
- **Caddy-Seite (Nutzer, sudo):** `scripts/enable_public_access.sh` sichert das Caddyfile, hängt den Block an, prüft mit `caddy validate` (bei Fehler Rückspielen), lädt per Reload. Der Nutzer hat es ausgeführt: Let's-Encrypt-Zertifikat für `ai.catscastlecloud.de` wurde ausgestellt (Caddy-Log), Caddy erreicht Cat (`cat-server`). Den Block selbst konnte ich nicht vorab testen (Testcontainer wurde nicht erlaubt).
- **Fehler unterwegs:** Das neue Cat-Passwort stand doppelt in der `.env` (die letzte Zeile gewinnt, das alte 9-stellige Passwort war weiter aktiv) und der Container war nicht neu erstellt (`up -d` genügt bei geänderter `.env` nicht, `--force-recreate` nötig). Ich habe die alte Zeile entfernt und ein Leerzeichen am Ende abgeschnitten (Sicherung `.env.bak-*`). **Mein Versehen:** Bei der Diagnose habe ich beide Passwörter im Klartext ausgegeben; Nutzer gebeten, ein neues zu setzen (der Container läuft inzwischen mit einem 16-stelligen Wert, vermutlich dem neuen).
- Danach: Anmeldung über die Domain klappt, der Chat antwortet. Die Meldung "Sprachverbindung gestört" erschien im Browser, obwohl der Sprach-WebSocket serverseitig angenommen wurde und (direkt getestet) offen bleibt. Ursache offen. Deshalb: automatisches Neuverbinden mit wachsender Pause (2, 4, 8 ... 30 s, höchstens 6 Versuche, nicht nach Absicht oder bei Mikrofonproblemen), genaue Fehlermeldung mit Close-Code, Server loggt das Ende. Frontend 142 Tests (+7).

## Phase 14: Ganz openHAB, lesen und steuern (2026-10-17)

Auftrag des Nutzers: Cat soll auf alles von openHAB zugreifen und es auch steuern können, aber nichts (an openHAB) verändern. Anlass: "Ist Romans Rollo offen?" fand das Gerät nicht, weil die Allowlist nur 6 Beispiel-Items kannte. **Freigabe zum Steuern echter Geräte:** vom Nutzer ausdrücklich erteilt, `CAT_DEVICE_CONTROL=full` auf dem Server gesetzt.

**Gebaut** (`devices/discovery.py`, Plugin `openhab`, `devices/service.py`, `devices/tools.py`)
- Automatische Erkennung aller Items (`discover: openhab: enabled: true` in `devices.yaml`): **eine** Sammelabfrage statt 500 Einzelabfragen, Zustände daraus, Änderungen per Ereignisstrom, alle 10 Minuten neu erkannt. Raum aus dem semantischen Modell von openHAB (nächste `Location`-Gruppe über dem Item, auch über Equipment-Gruppen). Typen aus dem Item-Typ. Auf dem Server: **431 Geräte aus 496 Items**, 47 davon in Listen und Dashboard, davon 35 steuerbar (13 Dimmer, 12 Rollläden, 9 Schalter/Lichter), der Rest Messwerte.
- **Vorsicht eingebaut:** Schlösser, Türöffner, Garagentore, Alarm: nur lesbar. Technik (Statusanzeigen der Automatisierung, Wärmepumpe/Luxtronik, Lüftung, Heizung, Trigger, Reboot, Test): nur lesbar. Szenen, Farbtemperaturen, RSSI, Rohtexte, Zeiten: nur auf Nachfrage (Suche). Eigene Muster und von Hand eingetragene Geräte (gelten vor erkannten) in `devices.yaml`. Details: `docs/devices.md`.
- **Nichts an openHAB verändern:** Das Plugin liest (GET) und sendet Befehle an Items (POST mit ON/OFF/UP/50). Test stellt sicher: nie PUT, DELETE oder PATCH, Befehle als `text/plain` an `/rest/items/<Name>`.
- `list_devices` mit `query` (unscharfe Suche über alle Geräte) und Raumübersicht; `get_state` und `set_state` finden Geräte auch bei anderer Schreibweise (Groß-/Kleinschreibung, Umlaute, Unterstriche, beste eindeutige Übereinstimmung, sonst Vorschläge); Fast-Path, Dashboard und Sprachhinweise nutzen nur die gelisteten Geräte (sonst wäre alles mehrdeutig).
- **Doppelte Items:** Manche Rollläden haben in openHAB zwei Items (eines mit Etikett "Romans Rollo" ohne Wert, eines technisch "Rollo_Roman_Control" mit Wert). Hat ein Gerät keinen Wert, nennt Cat ähnliche Geräte mit Wert, ohne zu raten, ob es dasselbe ist.
- `scripts/chat_probe.py`: Fragen an das laufende Cat über `/ws` (wie die Oberfläche).

**Abnahme**
- Backend 470 Tests (+26: Erkennung gegen nachgebaute Daten, Raumableitung, Vorsichtsregeln, eindeutige Namen und ids, Dienst, Suche, Plugin ohne Änderungen an openHAB). Erkennung gegen das **echte** openHAB (nur GET) ausprobiert: 431 Geräte, Räume wie "Romans Zimmer", "Aussenbereich", "Keller".
- Auf dem Server (nur lesende Fragen über `/ws`): "Ist Romans Rollo offen?" gibt "Den Zustand von Romans Rollo kenne ich nicht. Ähnliches Gerät: Rollo Roman Control ist offen."; "Ist das Deckenlicht von Roman an?" gibt "aus"; "Welche Rollos sind gerade offen?" nennt drei offene Rollläden (112 s, weil das Modell nach dem Neustart kalt war).
- **Nicht getan:** Ich habe keine echten Geräte geschaltet (kein Anlass ohne Ihre Frage). Der Steuerweg ist per Test und mit nachgebildetem openHAB geprüft, ein echter Schaltversuch steht aus, z. B. "Schalte das Deckenlicht von Roman an".

**Hinweise**
- Cat ist über `ai.catscastlecloud.de` aus dem Internet erreichbar und steuert jetzt echte Geräte. Dahinter stehen zwei Logins und die Sperren; Bestätigungspflicht gilt weiter für alles mit Risiko `high`, die erkannten Geräte enthalten aber keine Schlösser oder Tore.
- Die vorläufige Beispiel-Allowlist wurde ersetzt (Sicherung `devices.yaml.bak-*`).

## Phase 15: Lernen statt vorgefertigter Phrasen, Schutz vor erfundenen Erfolgsmeldungen (2026-10-17)

Befund aus dem Test des Nutzers: "Mach es wieder aus" ergab "Okay, Deckenlicht Roman ist aus", das Licht blieb an. Ursache (Audit-Log und Sitzungsprotokoll): Das Satz ging nicht durch den Fast-Path (kein Gerätename), das lokale Modell antwortete nach 14 s **ohne ein Werkzeug aufzurufen**. Außerdem fragte der Nutzer, warum "das so schnell geht": Das war der regelbasierte Fast-Path mit vorgefertigten Synonymlisten (`intents/parser.py`, `synonyms.yaml`), kein Modell.

**Geändert**
- **Vorgefertigte Phrasen entfernt:** `intents/parser.py`, `vocabulary.py`, `synonyms.yaml`, `fastpath.py`, ihre 369 Zeilen Tests und `docs/intents.md` sind gelöscht. Dafür `intents/learned.py` (**Lernen aus Wiederholungen**, `docs/learning.md`): Löst das Modell dieselbe Formulierung zweimal gleich (`CAT_LEARN_AFTER`), merkt sich Cat einen Kurzbefehl und führt ihn danach ohne Sprachmodell aus (Millisekunden, auch offline), über denselben Gerätedienst (Modus, Risiko, Bestätigung, Audit). Bausteine: Gerät und Zahl als Platzhalter, Raum (Satellit), Abläufe mit mehreren Geräten, Abfragen. Nicht gelernt wird, was vom Gespräch abhängt ("es" direkt nach demselben Gerät), nur teilweise Erfolge oder andere Werkzeuge. Cat sagt im Chat, was es gelernt hat; das Widget **"Gelernt"** zeigt alles und löscht einzeln oder komplett (`/api/learned`).
- **Sicherung gegen erfundene Erfolgsmeldungen** (`agent/loop.py`, `intents/claims.py`): Behauptet eine Antwort eine Schaltung oder einen Gerätezustand, ohne dass in dieser Anfrage ein Gerätewerkzeug lief, wird sie nicht gezeigt; das Modell bekommt einen Korrekturhinweis, danach ehrliche Meldung ("Das habe ich nicht ausgeführt ...").
- **Kontext fürs Modell:** zuletzt bedientes Gerät ("es" auflösen) und der Raum des Sprechers (Satellit) stehen bei jeder Anfrage dabei (`room` kommt jetzt bis zum Agenten; vorher kannte nur der Fast-Path den Raum).
- Werkzeug-Trace pro Anfrage (`ToolContext.trace`) als Grundlage für Sicherung und Lernen.

**Abnahme**
- Backend 427 Tests (+35 Lernen/Sicherung/API, -Fast-Path-Tests), Frontend 146 (+4 Widget "Gelernt"). Die Satelliten-Tests laufen mit einem vorab gelernten Raum-Kurzbefehl.
- Der Tausch hat einen Preis: Anfragen, die noch nicht gelernt sind, brauchen das Modell (5 bis 60 s), vorher waren die häufigsten Befehle sofort da. Das ist die ausdrückliche Entscheidung des Nutzers.

**Live-Nachweis (2026-10-17, Server):** "Schalte Deckenlicht Roman an" (Modell erkannte: schon an), danach "Mach es wieder aus": `set_state off` im Audit-Log, openHAB-Zustand OFF (das war der gemeldete Fehler). Dieselbe Frage "Ist das Deckenlicht Roman an?" dreimal: 24 s, 34 s (hier gelernt, als Vorlage `ist das {dev} an`), dann **0,0 s** über den gelernten Kurzbefehl. Dabei lernte Cat anfangs fälschlich "mach es wieder aus" (das "es" hing vom Gespräch ab, `previous_device` reichte nicht, weil es nach einem Neustart leer war): behoben durch die Prüfung, ob das Gerät im letzten Gesprächsverlauf genannt oder angeboten wurde (+4 Tests), der Testeintrag ist gelöscht. Beim Testen habe ich das Deckenlicht von Roman kurz an- und ausgeschaltet.

## Phase 16: Antworten so schnell wie möglich (2026-10-17)

Auftrag des Nutzers: das System so weit wie möglich beschleunigen. Gemessen wird immer über das laufende Cat (`scripts/chat_probe.py`, `/ws`), der Zeitlog je Anfrage steht im Backend-Log (`Zug:`, `Router:`, `Dialog:`).

**Wo die Zeit steckte (Messung):** nicht im Netz, nicht in der Datenbank oder im Gedächtnis (0,001 s), sondern im Modell: auf dieser CPU kostet jedes Prompt-Token Zeit und jedes Ausgabe-Token 0,14 s. Dazu kamen **unsichtbare Zusatzrunden**: Antwortete das Modell ohne Werkzeug ("Okay, das Licht ist aus"), lief die Korrektur als zweiter Modelllauf (+4 bis 7 s), und ein falsches `get_state` bei einem Befehl kostete einen ganzen Schritt.

**Geändert**
- **Kleinerer, gleichbleibender Prompt:** nur 7 Werkzeuge mit Kurzbeschreibungen für das lokale Modell (Systemprompt plus Werkzeuge 2618 auf ca. 1100 Token), Parameterbeschreibungen entfernt, veränderlicher Kontext in der Nutzernachricht (Ollama behält so den Anfang im Cache). Prompt mit zwei Beispielen (Befehl gegen Frage).
- **Fertige Antworten ohne zweiten Modelllauf:** `set_state`, `get_state` (bei Fragen) und `list_devices` mit Zustandsfilter liefern ihren Antworttext selbst ("Okay, Deckenlicht Roman ist aus."); der Agent gibt ihn direkt aus. Neu: `list_devices(query, state=an|aus|offen|zu)` filtert im Code, "Welche Rollos sind offen?" braucht dadurch nur noch einen Modellschritt (vorher 26 bis 40 s, jetzt 5 bis 11 s). Lange Listen sind kurz (`Name (Raum): Zustand`, Rollläden im Klartext "offen/zu").
- **Abfragen werden sofort gelernt** (Befehle weiter nach zweimal); Befehle, die das Modell fälschlich mit `get_state` beantwortet hat, werden nicht als Frage gelernt (`is_question`, Fragezeichen oder Fragewort am Anfang).
- **Threads und Speicher:** 5 Threads (`cpus: 5.0`, `cpu_shares: 256`), Modell 60 min im RAM, kürzere Sprechpause (`CAT_VAD_SILENCE_S=1.1`).
- **Weniger Umwege:** Geräte-Runden (Befehle, Abfragen, Kurzbefehle) bleiben aus dem Verlauf des lokalen Modells (`ChatMessage.tooled`): Das Modell ahmte sonst die früheren Antworten "Okay, X ist aus." nach, statt `set_state` aufzurufen. Ein Befehl gilt erst nach `set_state` als erledigt (kündigt das Modell nur an, "Ich schalte es aus", folgt eine Korrektur). Schreibt das Modell einen Aufruf als Text (`get_state(device="...")`), wird er trotzdem ausgeführt.
- **Sicherheit gewonnen:** Sagt der Nutzer "aus" und das Modell sendet `on` (oder umgekehrt), wird nichts gesendet, das Modell bekommt eine Korrektur (`power_conflict`). Das ist auf dem Server passiert ("Mach das Deckenlicht von Roman aus" schaltete an). Gerätebezug (Wörter aus Gerätenamen, Räumen, Typen) verlangt ein Werkzeug, sonst wird die Antwort nicht gezeigt. Geräte-Suche findet gleiche Wörter in anderer Reihenfolge ("Rollos Roman" = "Romans Rollo").

**Messung (Server, warm, eine Anfrage nach der anderen)**

| Anfrage | vorher | jetzt |
|---|---|---|
| Einfache Frage ("Wie spät ist es?") | 16,8 s | 3 bis 4 s |
| Zustand eines Geräts | 17 s | 4 bis 6 s, gelernt 0,0 s |
| Befehl (ungelernt, direkter Aufruf) | 11 bis 17 s | 7 s (mit Umweg 12 bis 19 s) |
| Sammelfrage "Welche Rollos sind offen?" | 26 bis 40 s | 5 bis 11 s |
| Gelernter Kurzbefehl | 0,0 s | 0,0 s |

**Abnahme:** Backend 464 Tests (+13 in `tests/test_speed.py`), ruff sauber. Gegenprobe auf dem Server nach jedem Schritt; Ressourcen: Ollama 2,7 GiB, Backend 0,8 GiB, Nextcloud unberührt.

**Grenzen / offen**
- Der Boden liegt beim Modell: ca. 4 s für einen Werkzeugaufruf plus ca. 3 s Ausgabe, solange es ein 4B-Modell auf der CPU ist. Schneller ginge es nur mit RAM-/CPU-Upgrade oder einem kleineren Modell (schwächere Werkzeugwahl, nicht getestet).
- Das Modell wählt bei Befehlen noch gelegentlich zuerst `get_state` oder erfindet eine Antwort (Korrekturrunde, +5 bis 7 s). Wiederholte Befehle werden gelernt und laufen dann in Millisekunden.
- Beim Testen habe ich das Deckenlicht von Roman mehrmals geschaltet. "Sprachverbindung gestört" (Sprach-WebSocket im Browser): weiter ohne bekannte Ursache, Fehlertext des Nutzers steht aus.
- Rollback: `git revert` der Commits dieser Phase; Daten (`learned.json`) bleiben kompatibel. Die Entfernung von `mach das deckenlicht von roman an` aus `data/learned.json` (Fehllernen) war ein Einzeleingriff, Sicherung nicht nötig (Eintrag fehlerhaft).

## Phase 17: Zwillings-Items, Automationen, Antwortzeit, Modellvergleich (2026-10-19)

Auftrag des Nutzers (mit Chat-Bild: Antwort nach 15,3 s, "Automationen" falsch, "Markisen" nicht beantwortet, Rollo nicht aufgegangen): (1) Antwortzeit prüfen, (2) sauberen Zugriff auf alles, (3) leichteres Modell recherchieren, (4) Second Brain prüfen.

**1. Antwortzeit auf dem Bild.** 15,3 s = 2,2 s Spracherkennung + 14,7 s bis zum ersten Wort. Nicht gut (Ziel: unter 7 s). Ursache: Die Frage "zähle mir auf, welche ganzen Rollos einschließlich Markisen offen sind" beginnt mit einem Imperativ, galt als Befehl, das Modell antwortete zweimal ohne Werkzeug (2 Korrekturrunden zu je 7 s) und Cat gab am Ende "Das habe ich nicht ausgeführt". Jetzt: Befehl nur bei Schaltwörtern (an, aus, hoch, runter, Zahl, Prozent), Auskunfts-Imperative ("zähle", "liste", "gib", "finde", "nenne" ...) zählen als Frage. Gemessen danach: 4 bis 7 s für Zustand, Sammelfragen und Automationen, Befehl ca. 5 s.

**2. Zugriff.**
- **Rollo ging nicht auf, Ursache gefunden:** In openHAB gibt es je Rollo zwei Items. Das schöne ("Romans Rollo", `Rollo_Roman_Romans_Zimmer__Control`) meldet nie einen Wert und ist nicht mit dem Gerät verbunden, das echte ist `Rollo_Roman_Control` (Wert 0). Cat schickte den Befehl an das erste: kein Fehler, aber keine Bewegung. Jetzt verbindet die Erkennung solche Paare (`twins`, `devices/discovery.py`): Befehle gehen an beide Items, der Zustand kommt vom Zwilling, in Listen steht nur der schöne Name. Betrifft alle Rollos (Roman, Marius, Treppenhaus) und die 3 Markisen. Nachweis auf dem Server: Befehl "Fahr das Rollo von Roman auf 30 Prozent" setzt `Rollo_Roman_Control` sofort auf 30 (vorher blieb er unverändert). **Vom Nutzer bestätigt (2026-10-19): Das Rollo hat sich bewegt.**
- **Automationen** sind in openHAB **Regeln** (59 Stück, `/rest/rules`), nicht Items. Cat hielt Status-Items ("Status Beschattung ...") dafür. Neu: Werkzeug `list_automations(query, state)` (nur lesen), fasst Varianten zusammen, Antwort ohne Modelllauf. Regeln werden nicht ausgeführt oder verändert (Ausführen oder Umschalten, z. B. "Recall Szenario 1", wäre ein eigener Schritt mit Ihrer Freigabe).
- **Markisen und Rollos zusammen:** `list_devices` kennt jetzt Rollladen-Wörter (Rollo, Rollladen, Jalousie, Markise), "Rollos oder Markisen" liefert alle Geräte dieses Typs. Zwillings-Duplikate erscheinen nicht mehr doppelt.
- Neue Tests: 475 gesamt (+12).

**3. Modell.** Messung mit `scripts/model_bench.py` an Cats echten Aufgaben: `qwen3:4b-instruct-2507` 22/22 (4,4 s je Schritt), `granite4:3b` 20/22, `llama3.2:3b` 18/22, `qwen3:1.7b` 8/22 (schaltet verkehrt). **Kein Wechsel empfohlen.** Plan und Gründe: `docs/offline.md` (Abschnitt "Modellvergleich"). Wichtigster Hebel: Speicherbandbreite (ein oder zwei RAM-Riegel?).

**4. Second Brain.** Eingebaut und mit dem echten Modell geprüft (auf einer Kopie, nichts Echtes geschrieben): "Merk dir bitte, dass ich morgens Kaffee mit Hafermilch trinke" ruft `memory_write` (Markdown-Notiz), "Was trinke ich morgens?" beantwortet es aus der Notiz (Suche vor der Antwort). Auf dem Server liegen **noch keine Notizen** (`data/memory` enthält nur den Index). Gefunden und behoben: Notizen standen in der Ich-Form ("Ich trinke ..."), jetzt dritte Person, Antworten im Du. Weiter offen: Claude sieht die Notizen nur lesend über `/memory`; der Ordner `/inbox` für abgelegte Dateien fehlt in der Claude-Brücke, bis Sie den Container einmal neu erstellen (`cd /srv/homelm && sudo docker compose --profile claude up -d --force-recreate claude-bridge`). Alte Gespräche (ab 3 Tagen, mindestens zwei Nutzernachrichten) fasst Cat beim Start mit dem lokalen Modell zusammen; die ältesten sind vom 17.10., die erste Zusammenfassung ist also beim nächsten Start nach dem 20.10. zu erwarten.

**Hinweise / Rollback**
- Beim Benchmark wurde das Cat-Modell kurz aus dem RAM entladen (Kaltstart danach ca. 45 s). Die drei Testmodelle (`granite4:3b`, `llama3.2:3b`, `qwen3:1.7b`, zusammen ca. 5,5 GB) liegen noch im Ollama-Volume und lassen sich mit `docker exec homelm-ollama ollama rm <name>` löschen.
- Das Deckenlicht von Roman ist nach meinen Tests an, das Rollo von Roman steht (laut openHAB) auf 30 %.
- Rollback: `git revert` der Commits dieser Phase. Die Zwillings-Verbindung lässt sich für ein Gerät umgehen, indem es von Hand in `devices.yaml` steht (das gilt vor der Erkennung).

## Phasen 18 bis 21: Aktivierungsphrasen, Füllsätze, Second Brain überall, Personen (2026-10-19)

Auftrag des Nutzers: (1) drei natürliche Aktivierungsphrasen mit "Cat" für gesprochene Anfragen, (2) Füllsätze beim Nachdenken, die zur Anfrage passen, mit Lernen und automatischer Erweiterung, (3) das Second Brain überall integrieren, sodass Cat sich Dinge merkt und schneller und schlauer wird, (4) Personen an der Stimme erkennen, sonst durch Fragen (auch im Chat), neue kennenlernen und persönlicher antworten.

**Phase 18: Aktivierungsphrasen** (`voice/wake.py`, `docs/voice.md`). "Hey Cat", "Hallo Cat", "Okay Cat" am Anfang oder Ende der Äußerung (auch Whisper-Schreibweisen wie "Kat", "Kät"; Füllwörter wie "ähm" davor sind erlaubt). Ohne Phrase und ohne offenes Gesprächsfenster (20 s nach einer Antwort) wird die Äußerung nach der Texterkennung verworfen: kein Modell, kein Speichern, keine Stimmerkennung. Nur die Phrase: Rückmeldung "Ja?". Betrifft nur das Browser-Mikrofon (Satelliten haben ihr Wake-Word). Die Oberfläche zeigt "Sag „Hey Cat“ und deine Anfrage" und "Ich höre weiter zu". Whisper bekommt die Phrasen als Hinweistext.

**Phase 19: Füllsätze** (`intents/fillers.py`). Nach 1 Sekunde ohne Antwort sagt und zeigt Cat einen passenden Satz (nachsehen, schalten, merken, nachdenken, Claude; manche mit dem Stichwort, z. B. "Ich schaue kurz bei Markisen nach."), bei langer Wartezeit bis zu zweimal einen weiteren. **Abweichung von der Vorgabe:** Die Auswahl ist keine Modellanfrage, weil schon eine kurze 3 bis 5 Sekunden kostet und der Füllsatz dann zu spät käme; sie entsteht aus den Wörtern der Anfrage in Mikrosekunden. Lernen: Die Liste wächst von selbst (untätig, höchstens 4 Läufe pro Tag lässt Cat das lokale Modell neue Sätze für die am meisten gebrauchte Art schreiben; jeder Satz wird geprüft), Abwechslung nach Gebrauch, Löschen im Widget (gelöschte kommen nicht wieder). Gemessen: Das erste Audio kommt bei langsamen Antworten nach 2,6 bis 3,7 s statt 7 bis 11 s. Auf dem Server hat die Werkstatt schon 5 Sätze geschrieben; vier davon klangen schief ("Hm, gleich nachgedacht."). Darum jetzt strengere Prüfung (kein Mittelwort der Vergangenheit, "ich" oder ein Wartewort nötig), Umformulieren statt freies Schreiben und seltener Einsatz neuer Sätze.

**Phase 20: Second Brain überall** (`memory/`, `docs/memory.md`). Notizen kommen in jeden Pfad (lokal, Claude, Sprache, Satellit), bei bekanntem Sprecher zuerst dessen Notizen. Neu: **Wissens-Cache** (Antworten von Claude auf zeitlose, allgemeine Fragen werden Notizen; dieselbe Frage später sofort aus dem Gedächtnis, ohne Claude und Kontingent), **Selbst merken** (Wortfilter plus ein Modelllauf im Leerlauf holt dauerhafte Fakten aus Gesprächen, Cat sagt, was es gemerkt hat), **Vergessen** ("Vergiss, dass ..." und im Widget), Kurzbefehle als Notiz, Schnittstelle `/api/memory`.

**Phase 21: Personen** (`people/`, `voice/speaker.py`, `docs/people.md`). Stimmerkennung mit WeSpeaker CAM++ (ONNX, 29 MB, `kaldi-native-fbank`, onnxruntime, kein torch). Gemessen an den sherpa-onnx-Beispielen: gleiche Person 0,69 bis 0,81, verschiedene 0,10 bis 0,49 (Cosinus), ca. 40 ms je Äußerung auf dem PC. Erkannt, unsicher ("Bist du Roman?") oder unbekannt ("Wie heißt du?"), Frage immer **nach** der Antwort. Stimme nur nach ausdrücklichem Ja gespeichert (`data/people.json`, Rechte 600), "Vergiss meine Stimme" und "Vergiss mich" löschen sofort, Widget "Gelernt" Reiter "Personen". Dient nur der Personalisierung, nie einer Freigabe. Ohne Stimmmodell (kein Internet beim ersten Start) bleibt die Frage nach dem Namen im Chat und per Sprache.

**Abnahme**
- Backend 595 Tests (+66), Frontend 152 (+6), ruff sauber. Neue Abhängigkeit: `kaldi-native-fbank` (klein, Wheel; für die genaue Merkmalsberechnung des Modells).
- **Live auf dem Server** mit `scripts/voice_people_probe.py` (zwei Piper-Stimmen als zwei Personen, über den echten `/ws/voice`): Äußerung ohne Phrase wird verworfen; "Hey Cat" allein: Rückmeldung; Anfrage mit Phrase beantwortet und danach "Übrigens, ich kenne deine Stimme noch nicht. Wie heißt du?"; Namen genannt: Person angelegt, Frage nach der Stimme; "Ja": gespeichert; **neue Sitzung, gleiche Stimme: "Hallo Probe! ..."** (wiedererkannt); **andere Stimme: als unbekannt erkannt und nach dem Namen gefragt**; Testpersonen danach gelöscht. Füllsätze im Log ("Füllsatz (think, Versuch 1): ...").
- **Nicht geprüft:** echtes Mikrofon (Whisper-Erkennung von "Cat" mit Ihrer Aussprache, Raumhall), Stimmerkennung mit echten Menschen (nur synthetische Stimmen und die Beispiele von sherpa-onnx; die Schwellen 0,60/0,45 sind Anfangswerte und brauchen Ihre Erfahrung), Zwillings-Stimmen.

**Entscheidungen / Hinweise**
- Der Chat fragt jetzt beim ersten Satz nach dem Namen ("Übrigens, mit wem spreche ich eigentlich?"). Abschalten: `CAT_PEOPLE_CHAT_ASK=false`; Kennenlernen komplett aus: `CAT_PEOPLE=false`.
- Wer einen bekannten Namen nennt, aber eine unbekannte Stimme hat, wird für die Sitzung als diese Person behandelt (nur Personalisierung), ohne dass die Stimme gespeichert wird.
- Beim ersten Start lädt Cat das Sprechermodell (29 MB) von GitHub und prüft die SHA-256-Summe. Das ist die einzige neue Verbindung nach außen (kein Nutzerdatum geht dabei raus).
- Rollback: `CAT_PEOPLE=false`, `CAT_WAKE_REQUIRED=false`, `CAT_FILLER=false`, `CAT_REFLECT=false`, `CAT_KNOWLEDGE_CACHE=false` schalten die Teile einzeln ab; `git revert` der Commits dieser Phasen; Daten bleiben (`data/people.json`, `data/fillers.json`, Notizen).

## Phase 22: Noch schneller (2026-10-19)

Auftrag des Nutzers: nochmals prüfen, was sich beschleunigen lässt. Gemessen wurde jeder Schritt einzeln (Server, warm), nur behalten, was messbar etwas bringt.

**Was bringt etwas (umgesetzt)**
- **Geräte per Kurzzeile statt Werkzeugaufruf** (`local_compact`, Standard an; `agent/loop.py`, `agent/prompt.py`). Ein Werkzeugaufruf im JSON-Format kostet ca. 29 Ausgabe-Token (4 bis 5 s), eine Zeile wie `S|Deckenlicht Roman|off` nur ca. 9 (1 bis 2 s). Das Modell schreibt jetzt `S|Gerät|Befehl` (schalten), `G|Gerät` (lesen), `L|Stichwort|Zustand` (auflisten) und `A|Stichwort|Zustand` (Automationen); der Agent macht daraus den normalen Werkzeugaufruf (mit allen Sicherungen: Gegenteil-Prüfung, Audit-Log, Bestätigung bei `high`). Kurzzeilen werden nie angezeigt (der Anfang der Antwort wird gepuffert), mehrere Zeilen sind mehrere Aufrufe, steht sonst etwas in der Antwort, gilt sie als normaler Text. Die vier Gerätewerkzeuge entfallen aus dem Prompt (ca. 700 Zeichen weniger). Benchmark `scripts/model_bench.py` (jetzt wie im Betrieb): Geräteschritte **1,0 bis 2,3 s statt 4,3 bis 5,4 s**, Durchschnitt über alle Aufgaben 4,4 auf 2,4 s, Trefferquote 23/24 (der eine Fehler ist die bekannte Verwechslung an/aus, die `power_conflict` abfängt).
- **Hintergrundaufgaben machen Platz** (`state.touch()`): Füllsatz-Werkstatt und Selbst-Merken (Modelllauf im Leerlauf) brechen sofort ab, wenn der Nutzer spricht oder schreibt (Verbindung zu Ollama wird geschlossen). Gemessen vorher: eine Spracherkennung brauchte einmal 31 Sekunden, weil gerade so ein Lauf die CPU belegte. Danach wird Cats Prompt neu vorgewärmt, weil Ollama nur EINEN Prompt-Anfang im Gedächtnis hält und der fremde Text ihn verdrängt hatte (die nächste Anfrage hätte ca. 5 s Prompt-Verarbeitung nachholen müssen).
- **Zweite Chat-Nachricht direkt hinterher**: gab "Cat antwortet noch", weil ein gelernter Kurzbefehl "fertig" meldet, bevor er die Sperre löst. Jetzt 0,5 s Gnadenfrist.
- Whisper erkennt "Cat" gelegentlich als "Card" oder "Kart": gilt jetzt ebenfalls als Aktivierung.

**Gemessen, aber nicht übernommen**
- **Mehr Threads für die Spracherkennung:** 2 Threads 2,7 s, **3 Threads 2,1 s (Optimum, bleibt)**, 4 Threads 2,4 s, 6 Threads 5,0 s (die Kerne teilen sich Nextcloud, Postgres und Ollama; wartet ein Thread auf einen belegten Kern, bremst er alle).
- **Whisper `base` statt `small`:** dreimal schneller (0,5 statt 1,6 s auf dem PC), aber schlechter bei Gerätenamen ("Marquisen", "Romant", "Kart"). Bleibt bei `small`.
- `chunk_length` in faster-whisper (kürzeres Audiofenster): kein Effekt auf die Zeit.
- Kürzere Werkzeugnamen (`set` statt `set_state`): kein Effekt (28 statt 29 Token).
- **Vorzeitige Spracherkennung während der Sprechpause:** Würde höchstens 0,6 s sparen und rechnet umsonst, wenn der Nutzer weiterspricht. Nicht gebaut.

**Messung (Server, warm, Chat)**

| Anfrage | vorher (Phase 16/17) | jetzt |
|---|---|---|
| Befehl "Mach das Deckenlicht von Roman an" | 5 bis 7 s | 2,6 s |
| "Welche Rollos und Markisen sind offen?" | 4,7 bis 11 s | 2,9 s |
| "Welche Automationen sind gerade aktiv?" | (neu) 4 bis 7 s | 2,0 s |
| Einfache Frage ("Wie viele Tage hat eine Woche?") | 3 bis 4 s | 2,0 s |
| Gelernte Kurzbefehle | 0,0 s | 0,0 s |

Im Sprachweg kommen Pause (1,1 s) und Spracherkennung (ca. 2,1 s) dazu, bevor das Modell anfängt; das erste Audio ist durch den Füllsatz nach ca. 3 bis 4 s da.

**Nachtrag Phase 22: Prompt-Verarbeitung war der Rest** (`Ollama:`-Zeile im Log zeigt jetzt Prompt-Token und Zeit je Anfrage). Bei den noch langsamen Anfragen (7 bis 12 s) war die Ausgabe nur 1 bis 1,5 s lang, den Rest kostete die **Verarbeitung des Prompts**: 130 bis 500 Token pro Sekunde auf dieser CPU, und jede Anfrage brachte 300 bis 600 neue Token mit (Uhrzeit, gefundene Notizen, bis zu 30 Nachrichten Verlauf mit langen Claude-Antworten). Da die Uhrzeit am Anfang der Nutzernachricht steht, verwirft sie zusätzlich bei jeder neuen Minute den wiederverwendbaren Teil. Gemacht:
- **Geräteanfragen bekommen keine Uhrzeit und keine Erinnerungen** (nur Raum und zuletzt bedientes Gerät). Die Uhrzeit steht nur noch bei Fragen mit Zeitwörtern (spät, Uhr, heute, morgen, Datum ...).
- **Kurzer Verlauf** für das lokale Modell: höchstens 8 Nachrichten, ältere auf 280 Zeichen gekürzt.
- **Kurzbefehle-Notiz nie ins Modell** (sie passte durch ihre Gerätewörter auf fast jede Frage und brachte jedes Mal ca. 150 Token).
- Ergebnis: Prompt-Verarbeitung je Anfrage 0,7 bis 2,9 s statt 2 bis 12 s. Steady-State im Chat: Befehl 2,0 bis 2,4 s, Sammelfrage 2,4 bis 4,3 s, Automationen 1,8 s, Zustand 2,4 s.
- Bekannte Restschwäche: Selten (ca. jede 20. Anfrage) ruft das Modell statt der Kurzzeile ein falsches Werkzeug auf (einmal `get_weather` bei "Mach das Deckenlicht aus"); dann kostet es einen zweiten Schritt (ca. 13 s).
- Sicherung: `.env` auf dem Server wurde für den Test der Threads geändert und zurückgestellt (Sicherung `.env.bak-20261019-stt`).

**Hinweise**
- Der Benchmark entlädt das Cat-Modell am Ende (Kaltstart danach 30 bis 40 s): Danach einmal etwas fragen oder warten, bis `warm()` fertig ist.
- Zurück zu Werkzeugaufrufen: `CAT_LOCAL_COMPACT=false`.
- Offene Hebel (brauchen Sie): RAM und CPU-Takt, siehe `docs/offline.md`, Abschnitt "Modellvergleich".

## Phase 23: Fehlbefehle, Erklären statt Schalten, Personen, Effizienz (2026-10-20)

Auftrag des Nutzers (mit Chat-Protokoll vom 20.10.): (1) Stimmen werden nicht auseinandergehalten, (2) Cat versteht oft falsch und macht Dinge, die es nicht sollte, (3) lernfähiger: Missverständnisse aufklären, Unbekanntes erklären können, (4) Modell effizienter, (5) erklären, wie das Second Brain umgesetzt ist und ob es beim Tempo hilft (Antwort: `docs/memory.md`, letzter Abschnitt).

**Was im Protokoll schiefging (Audit-Log bestätigt)**
- "Mit Dach-Rollo meine ich Rollo Roman und Rollo Marius" wurde als Befehl gelesen: beide Rollos fuhren **hoch**. Weitere Beispiele: "nehme folgenden Füllsatz mit auf" fuhr Romans Rollo runter, "Roman." (Antwort auf "Wie heißt du?") setzte das Rollo auf 0 %, "Bitte die Dachrollos schließen" sendete 0 % (= offen) und meldete "ist auf 0 Prozent zu".
- "Roman." wurde nie als Name erkannt, weil Roman auch ein Gerätewort ist. Nach "Bist du Christian?" und "Nein Roman" fragte Cat nur erneut nach dem Namen.
- Die Stimmerkennung hatte nur Christian (8 Proben, untereinander 0,60 bis 0,89 ähnlich). Romans Stimme lag im "unsicher"-Bereich (0,45 bis 0,60) zu Christian.
- "..., merk dir das" ging an Claude statt in eine Notiz. "Ich hab doch nie gesagt ..." und "Nein, du sollst dir Roman als Nutzer merken" lösten Werkzeugaufrufe aus (u. a. `get_weather`).

**Gebaut** (Details in `docs/learning.md` und `docs/people.md`)
- **Nur echte Schaltbefehle:** `set_state` nur, wenn der Text nach Schaltbefehl klingt und nicht verneint oder berichtet; sonst "Das habe ich nicht als Schaltbefehl verstanden, deshalb habe ich nichts geschaltet". Rollo-Richtung geprüft (schließen gegen 0 %/up wird abgewiesen), Bestätigungstexte "ist offen", "ist zu", "ist zu 30 Prozent geschlossen".
- **Wortschatz:** Begriffe erklären ("Mit Dach-Rollo meine ich ..."), danach gelten sie für alle genannten Geräte (Auflösung im Code, keine Prompt-Token). Unbekannte Begriffe: Cat sagt es und bietet das Erklären an, statt zu raten.
- **Korrigieren, rückgängig, entschuldigen** ("meinte ich", "Mach das rückgängig", "Ich hab nie gesagt ..."), **merken** und **Füllsätze aufnehmen** laufen jetzt ohne Modell (0,0 s). Cat merkt sich den Zustand vor jeder Schaltung.
- **Personen:** Name-gleich-Gerätewort, "Nein, ich bin Roman" (legt an, merkt die Stimme als "nicht Christian"), "Wer bin ich?", "Ich bin X", Lernphase nach dem Ja (3 weitere Äußerungen), Ausreißer-Schutz im Fingerabdruck, Schwelle für "unsicher" 0,50, Log jeder Zuordnung.
- Widget "Gelernt": neuer Reiter "Begriffe".

**Effizienz (gemessen, `scripts/speed_bench.py`, Server)**
- Das Modell verarbeitet den Prompt nur mit **38 Token/s** (Kaltstart 1100 Token = 28 s, jedes zusätzliche Token ca. 26 ms) und gibt 7,8 Token/s aus. Daher zählt jedes Prompt-Token: Geräteanfragen ohne Uhrzeit und Notizen (Phase 22) und kurzer Verlauf sind die richtigen Hebel.
- **Neu: Das Modell bleibt 24 Stunden geladen** (`OLLAMA_KEEP_ALIVE`, `CAT_LOCAL_KEEP_ALIVE`; vorher 60 Minuten, danach kostete die erste Antwort ca. 30 s).
- Verglichen und **nicht** übernommen: `Q4_0` (Ausgabe +11 %, Prompt -16 %), `Q4_K_S` (Ausgabe +8 %, gleicher Prompt, aber nur 21/24 richtig, weil die Vorlage des GGUF die Werkzeuge anders darstellt), 4 oder 6 Threads (7,5 und 6,6 statt 7,8 Token/s), `num_batch` 256/1024 (kein Effekt). Es gibt `q4_0`/`q4_K_S` auch nicht im Ollama-Verzeichnis (nur `q4_K_M`, `q8_0`, `fp16`). Die Testmodelle wurden wieder gelöscht.

**Abnahme**
- Backend 643 Tests (+34), Frontend 153 (+1), ruff sauber.
- **Live auf dem Server** (Chat): "Testperson." wird Name (0,0 s), "Wer bin ich?" fest beantwortet, "Mit Dach-Rollo meine ich Rollo Roman und Rollo Marius." erzeugt den Begriff (0,1 s, **kein** Rollo bewegt), "Was ist ein Dachrollo?" beantwortet, Füllsatz und "merk dir das" ohne Modell. Nicht live getestet (bewegt echte Geräte): Rückgängig und die Rollo-Richtungsprüfung, dafür Tests mit nachgebautem Backend.

**Hinweise**
- Auf dem Server liegen jetzt die Begriffe/Füllsatz/Notiz aus den Live-Tests (genau die, die Sie im Chat erklärt hatten: Dach-Rollo, Füllsatz "Einen Moment, ist gleich erledigt", Rollo-Regel) und die Testperson "Testperson" (zu löschen im Widget "Gelernt", Reiter "Personen").
- Das Modell kann weiter Fehler machen (4B-Modell); die Sicherungen fangen die bekannten Fälle, nicht alle denkbaren. Wenn etwas Falsches passiert: "Mach das rückgängig".
- Rollback: `CAT_TEACH=false` schaltet das Beibringen ab; `git revert` der Commits dieser Phase.

## Phase 24: Handy-Version (2026-11-20)

**Auftrag:** Eine mobile Version fuer Handys, die nur einen Chat hat, automatisch auf das Mikrofon hoert (wenn nicht deaktiviert) und auf das Handy optimiert ist.

**Gebaut** (nur Frontend, Details `docs/ui.md`, Abschnitt "Handy-Ansicht")
- `components/mobile/MobileChat.tsx`: Vollbild-Chat mit Kopfzeile (Verbindung, Menue), Verlauf, Leuchtpunkt (`VoiceOrb`) fuer den Sprachzustand, Eingabe mit Mikrofon- und Sendeknopf, Stage im Vollbild-Blatt, Bestaetigungsdialog. `useVoice(connected, true)` startet das Mikrofon selbst, ausser der Nutzer hat es ausgeschaltet (`cat.mic`); `resume` startet es nach Rueckkehr in die App wieder.
- `useUiMode`: waehlt Handy- oder Desktop-Ansicht (`?ui=`, gemerkt in `cat.ui`, sonst Bildschirmgroesse); Umschalter im Menue und in der Desktop-Kopfzeile.
- `usePhone`: sichtbare Hoehe (Tastatur), Wake Lock (Bildschirm bleibt an, abschaltbar).
- `index.html`: `viewport-fit=cover`, `interactive-widget`, Theme-Farbe; PWA: `manifest.webmanifest` und Symbole (`public/`, erzeugt mit einem eigenen kleinen PNG-Skript, kein neues Paket).
- Server unveraendert: Die Aktivierungsphrase gilt auch am Handy, unadressierte Sprache wird verworfen.

**Abnahme**
- Frontend 172 Tests (+19, darunter `MobileChat`, `useUiMode`), `tsc` und `vite build` sauber.
- Lokal mit Backend und Browser-Emulation 375x812 geprueft: Login, Chat-Ansicht, Menue, kein horizontales Scrollen, Tippflaechen mindestens 44 px, Eingabe 16 px; Manifest und Symbole werden mit richtigen Typen ausgeliefert.
- **Nicht geprueft:** echtes Handy (Mikrofon-Erlaubnis, Tastaturverhalten auf iOS/Android, Wake Lock, Installation als App), Aussehen der PNG-Symbole auf dem Startbildschirm, Auslieferung hinter Caddy-Anmeldung.

**Hinweise**
- Das Mikrofon braucht HTTPS (`https://ai.catscastlecloud.de`). Ohne zeigt die Ansicht den Grund an, der Chat per Text geht trotzdem.
- Rollback: `git revert` des Commits dieser Phase; die Desktop-Ansicht ist unveraendert, `?ui=desktop` umgeht die Handy-Ansicht sofort.

## Phase 25: Nur Heimnetz, eine Passwortabfrage (2026-11-21)

**Auftrag:** Die Website nur aus dem lokalen Netz erreichbar machen (Router 192.168.1.1 und das Netz dahinter) und die doppelte Passwortabfrage entfernen, sodass nur der Login der Website bleibt.

**Ist-Zustand (gelesen, Server):** Der Block `ai.catscastlecloud.de` in `/srv/docker/caddy/Caddyfile` (root, nur mit sudo beschreibbar) hatte `basic_auth` (Benutzer `catscastle`, die zweite Abfrage) und keine IP-Beschränkung. Caddy sieht echte Client-IPs (Log zeigt z. B. `remote_ip` externer Besucher). Server: `eno1` 192.168.0.10/24 (Standardroute 192.168.0.1), `wlan0` 192.168.1.78/24. Die Caddyfile enthält inzwischen weitere Blöcke (`home.`, `blackboard.`), die nicht von Cat stammen und nicht angefasst werden.

**Gebaut**
- `backend/src/cat/lan.py` und `CAT_LAN_ONLY`: Middleware, die jede Anfrage (HTTP und WebSocket) mit nicht privater oder unbekannter Client-IP mit 403 abweist (fail closed, IPv4-in-IPv6 wird erkannt). Zweite, unabhängige Sperre hinter Caddy: Eine falsche Caddyfile macht Cat so nicht öffentlich, auch wenn die Caddy-Passwortabfrage entfällt.
- `scripts/caddy_lan_only.sh` (Nutzer, sudo): Sicherung `Caddyfile.bak-lan-*`, entfernt `basic_auth` und setzt `@extern not remote_ip 192.168.0.0/16` plus `respond @extern "Forbidden" 403` in den `ai`-Block, überschreibt die Datei in place, `caddy validate`, Reload, bei Fehler automatischer Rollback; `--rollback` stellt die letzte Sicherung wieder her. Minimaler Diff (3 Zeilen gegen 3 Zeilen); die Umschreib-Logik ist an einer Kopie der echten Caddyfile getestet (nur der `ai`-Block ändert sich, zweiter Lauf ohne Änderung).

**Abnahme**
- Backend 665 Tests (+22 in `tests/test_lan.py`: private/öffentliche/unbekannte Adressen, HTTP und WebSocket, Schalter aus), ruff sauber.
- **Caddy angewendet (2026-11-21 09:46)**, auf Freigabe des Nutzers über einen Wegwerf-Container (`--user 0`, ohne Netz, nur `/srv/docker/caddy` eingehängt), weil sudo ein Passwort verlangt: Sicherung `Caddyfile.bak-lan-20261121-0946` (Prüfsumme identisch), nur der `ai`-Block geändert (Diff wie oben, 3 gegen 3 Zeilen), `caddy validate` gültig, Reload ohne Neustart. Die Datei blieb dieselbe (Inode, Besitzer root).
- **Geprüft:** `https://ai.catscastlecloud.de/health` mit `--resolve` auf `192.168.0.10` (Quelle im Heimnetz): 200. Über die öffentliche Adresse (84.145.92.66, so wie es ein Besucher von außen tut): 403, auch `/`. Danach unverändert: `catscastlecloud.de` 302, `trafficnetwork.link` 200, Portainer 403 (bekannt, LAN-Beschränkung ungenau), `home.` und `blackboard.` 200.
- **Offener Punkt (NAT-Loopback):** Ein PC im Heimnetz, der die Domain über DNS auflöst (84.145.92.66), bekommt **403**, weil der Router die Anfrage über die öffentliche Adresse zurückspiegelt und Caddy diese als Quelle sieht. Im Heimnetz geht Cat deshalb nur über die Server-Adresse (`http://192.168.0.10:8090`, `https://192.168.0.10:8490`) oder wenn der Router/DNS im Heimnetz `ai.catscastlecloud.de` auf `192.168.0.10` auflöst (dann gilt auch das Let's-Encrypt-Zertifikat und das Mikrofon geht ohne CA). Auf dem Server läuft kein DNS-Dienst; der Eintrag gehört in den Router (Nutzer).

**Hinweise**
- NAT-Loopback: Sieht Caddy für Geräte im Heimnetz die öffentliche IP statt der Geräteadresse, gibt es 403 (siehe `docs/public-access.md`, dort die Abhilfe).
- Unterwegs geht Cat nicht mehr; dafür braucht es ein VPN ins Heimnetz.
- Rollback: `sudo bash scripts/caddy_lan_only.sh --rollback`; `CAT_LAN_ONLY=false`.

**Nachtrag: HTTPS am Handy.** Der HTTPS-Port 8490 lief schon (Phase 10); es fehlte nur, dass ein Gerät der Heimnetz-CA vertraut. Neu: `GET /api/tls` und `GET /api/ca.crt` (nur nach Login; die öffentliche `ca.crt` neben dem Serverzertifikat, nie ein Schlüssel; `CAT_TLS_HOST_PORT` als `tls_host_port`) und in der Handy-Ansicht die Karte `SecureHint` (nur auf unsicherer Seite): "Zertifikat laden" und "HTTPS öffnen". Tests: Backend +4, Frontend +5 (177). Nicht geprüft: die Installation auf einem echten Handy.

**Nachtrag 2: Domain im Heimnetz.** Der Nutzer wollte die Domain (echtes Zertifikat) statt der IP. Cat vertraut jetzt zusätzlich der aufgelösten Adresse von `ai.catscastlecloud.de` (`CAT_LAN_TRUSTED_HOSTS`, `LanPolicy` in `cat/lan.py`, alle 5 Minuten neu aufgelöst, bei DNS-Fehler bleibt die letzte Liste; Server aktuell 84.145.92.66). Caddy: die starre Regel `remote_ip 192.168.0.0/16` entfernt (Sicherung `Caddyfile.bak-lan2-20261121-1008`, validate, Reload), die Sperre sitzt allein in Cat. Backend 674 Tests (+5).
- **Geprüft:** `https://ai.catscastlecloud.de/` vom PC im Heimnetz: 200, Zertifikat gültig, `/api/me` 401. Simulierte Quellen über den Proxy-Weg: 8.8.8.8 und 217.88.249.83 → 403, 84.145.92.66, 192.168.1.50, 192.168.0.7 → 200. Die anderen Seiten wie vorher.
- **Nicht geprüft:** ein echter Zugriff von außen (der WebFetch-Test lief über den Anschluss des Nutzers und zählt nicht). Bitte mit dem Handy im Mobilfunk gegenprüfen (erwartet 403).

## Phase 26: Geräte in openHAB immer finden (2026-11-21)

**Auslöser:** "Schließe die Markisen" im Chat antwortete "Die Markisen können nicht geschlossen werden, sie sind nur als Sensor vorhanden." Audit-Log: `set_state(device="Markisen", command="off")` wurde auf den Sensor **"Markise Nord Position Manuell"** (`Number`) aufgelöst, der fast so heißt wie die Markise. In openHAB gibt es die Markisen aber als drei steuerbare Rollladen (`Markise_<Seite>_Terrasse_Control` mit Technik-Zwilling `Markise_<Seite>_Control`).

**Gebaut** (`devices/service.py`, `devices/tools.py`, `intents/text.py`, `plugins/openhab`; Beschreibung in `docs/devices.md`)
- **Steuerbares vor Sensoren:** `resolve(only_controllable=True)` fuer Befehle; nur wenn es nichts Steuerbares gibt, kommt die Antwort zum Sensor.
- **Sammelwörter:** "die Markisen" meint alle steuerbaren Markisen im selben Raum (nicht ueber Raeume hinweg, Rollos und Markisen nicht gemischt).
- **Passender Befehl:** "off" fuer einen Rollladen wird bei eindeutigem "schliessen/oeffnen" im Text zu `down`/`up`.
- **Neue Items sofort:** `DeviceService.refresh_catalog()` liest bei unbekanntem Namen (oder nur Sensor) die Item-Liste von openHAB neu (hoechstens alle 15 s), fuer `set_state` und `get_state`; die Erkennung alle 10 Minuten bleibt.
- Tests: `tests/test_markisen.py` mit den echten Markisen-Items (13), Backend 687 Tests, ruff sauber.

**Unveraendert:** Risikostufen, Bestaetigung, Vorsichtsregeln (Schloesser, Tore, Alarm, Technik nur lesbar) und der Steuerungsmodus. Cat aendert an openHAB nichts ausser Befehlen an Items.

**Nachtrag Phase 26: tun oder nur lesen.** Auftrag des Nutzers: Cat soll unterscheiden, ob es etwas **tun** oder nur **lesen** soll, und danach handeln. Bisher prueften wir nur grob "Frage oder Schaltwort", und Woerter wie "zu", "auf", "an" stehen auch in Fragen ("Ist das Rollo zu?"). Neu: `intent_kind` (`act`, `read`, `none`) in `intents/text.py`; `agent/loop.py` erzwingt es: bei `read` wird ein `set_state` des Modells nicht ausgefuehrt, sondern durch `get_state` ersetzt (Antwort mit dem Zustand), bei `none` (Feststellung, Rueckblick, Name) wird nichts geschaltet, bei `act` muss `set_state` laufen, bevor Cat "erledigt" sagt. Hoefliche Bitten ("Kannst du ... schliessen?") sind Auftraege, "Kannst du mir sagen, ob ..." Fragen. Tests: `tests/test_intent.py` (30), Backend 717 Tests, ruff sauber. Nicht live gegen das Modell getestet (ein echter Fahrbefehl waere noetig); die Regel ist Code, nicht Prompt.

**Nachtrag Phase 26: Sonstiges.** Auftrag: Was weder Befehl noch Frage ist, soll als "Sonstiges" gelten, durch Nachsehen/Recherche zu loesen versucht werden und sonst ehrlich beantwortet werden. Bisher endete das bei Geraete-Nachrichten sofort in der Standardmeldung "nicht als Schaltbefehl verstanden". Jetzt (`agent/loop.py`, `ToolContext.other_tries`): Beim ersten abgewiesenen `set_state` bekommt das Modell den Hinweis, mit `get_state`, `list_devices` oder `memory_search` nachzusehen und sonst ehrlich zu sagen, dass es nichts klaeren kann; eine unbelegte Behauptung ueber Geraete wird nicht gezeigt; beim zweiten Mal endet der Zug mit einer ehrlichen Meldung ("Nachgesehen habe ich auch, daraus ergibt sich aber nichts ..."). Nachrichten ohne Geraete laufen wie bisher lokales Modell, Wissens-Cache, Claude, dann ehrliche Absage. **Eine Websuche gibt es nicht** (die Claude-Bruecke hat bewusst keine Web-Werkzeuge, docs/claude.md); sie waere eine Datenweitergabe an ein neues Ziel und braucht die ausdrueckliche Freigabe des Nutzers. Tests: +4 (Backend 720), ruff sauber.

**Nachtrag Phase 26: Kontext und Nutzer.** Chatverlauf vom 21.11. (11:12 bis 11:15): "Schliesse die Markisen" fuhr alle drei, "Mach sie doch wieder auf" und "Ich meinte mach alle auf" aber nur Markise West, und "Ost und Nord auch!" wurde als Nicht-Befehl abgewiesen. Neu: Kurzzeit-Gedaechtnis der letzten Schaltung mit Ablauf (`CAT_CONTEXT_TTL_S`, 600 s; `DeviceService.last_group`, `last_device` verfallen, `recent` wird bereinigt) und der Handler `_followup` in `intents/teach.py` (sie/alle/wieder, "X auch", Gegenteil, "alle" = Geraete gleicher Sorte im Raum, nie bei Tueren, nie geraten). Nutzerbezug: `ToolContext.speaker` (aus der Personenerkennung), "mein Rollo" -> "Rollo <Name>" (`personal_refs`). Tests: `tests/test_context.py` (13, mit den echten Markisen-Items), Backend 733 Tests, ruff sauber.

**Nachtrag Phase 26: natuerlicher.** Auftrag: weitere Verbesserungen, damit Cat natuerlicher und besser wird, ggf. mit Recherche. Recherche (Websuche, nur allgemeine Begriffe): knappe Bestaetigungen bei Geraete-Befehlen, keine Wiederholungen, bekannte Befehle lokal-deterministisch. Umgesetzt: gruppierte Bestaetigungen (`confirm_many`, `join_names` in `intents/replies.py`), Zustand in einem Satz auch fuer Sammelwoerter, "Und Ost?" als Folgefrage (`_and_read`), Namensfrage nur nach Antworten ohne Werkzeug (`dialog.py`), Sammelwort-Aufloesung auch beim Lesen (`shutter_group`). Tests: `tests/test_natural.py` (6), vorhandene Erwartungen auf die gruppierte Ausgabe angepasst, Backend 739 Tests, ruff sauber. Nicht gemacht (Idee): Wechsel der Bestaetigungswoerter ("Okay", "Alles klar"), weil viele Tests und gelernte Kurzbefehle den festen Text nutzen; stille Bestaetigung per Ton bei Sprache.

## Phase 27: Chat vom 11.12.2026 (Szenarien, Gruppen, Werkzeugname)

**Befunde im Chatverlauf:** (1) "Mach auf der Terrasse Gemalter Himmel an" kannte Cat nicht und schaltete nur den Schalter; (2) "alle Rollos" ergab "Kein passendes Geraet ist offen", weil Merk-dir-Saetze nur als Notiz abgelegt wurden und "Rollo Treppenhaus" nicht aufloeste; (3) "Weihnachtsbeleuchtung aussen" (openHAB-Gruppe) war unbekannt, "ja, das meine ich" wurde nicht verstanden; (4) Cat antwortete mit dem Werkzeugnamen "get_weather" oder "ask_claude{...}"; (5) die Namensfrage kam nach jeder neuen Verbindung wieder.

**Gebaut:** Szenarien aus openHAB erkennen und ueber den Ausloeseschalter starten (`devices/scenes.py`, `intents/scenes.py`, Plugin `trigger_scene`); openHAB-Gruppen als Sammelnamen (`discover_groups`, `group_for`, `named_group`); "alle Rollos" ueber Raeume; Aufloesung "alle Woerter in genau einem Geraet"; Alias-Lernen aus "Merk dir ...", "..., merke das", "Kurzform fuer"; "ja, das meine ich" nach einem Vorschlag (`DeviceService.suggestion`); Zustand statt "Kein passendes Geraet" bei list_devices; Werkzeugname als Text wird ausgefuehrt (`agent/loop.py`); Vorstellung gilt kanaluebergreifend (`people/service.py`). Doku: `docs/devices.md`.

**Abnahme:** `tests/test_chatlog_1211.py` (echte Items), Backend alle Tests gruen, ruff sauber. Live-Pruefung siehe unten.

**Grenzen:** Regeln startet Cat nicht direkt (Token darf `/rest/rules/<uid>` nicht, 401); es schaltet den Ausloeseschalter. Ob die Regel lief, ist nicht sichtbar. Das Wetter fuer andere Orte als das Haus gibt es nicht (`get_weather` hat keinen Ortsparameter). Rollback: Commit zurueckdrehen und neu deployen.

## Phase 28: Alle openHAB-Items von Haus aus (2026-12-11)

**Anlass:** "Alle Eventualitaeten aus openHAB sollen gefunden werden, und ein neues Geraet soll direkt gehen."

**Pruefung (nur lesen, echte Daten):** 521 Items, 451 davon sind Geraete. Nicht erfasst waren nur 56 Gruppen (laufen als Sammelnamen), 13 Bilder und ein Player (Yamaha). Reine Lesegeraete sind absichtlich Schloesser, Waermepumpe, Lueftung, Heizung, Trigger. Neue Items kamen bisher erst nach bis zu 10 Minuten an (oder sofort, wenn ein Name unbekannt war).

**Gebaut:** (1) Cat hoert zusaetzlich auf `added`/`removed`/`updated` von openHAB und erkennt nach 3 s neu (`plugins/openhab`, `CATALOG_DEBOUNCE_S`). (2) Der Ereignisstrom laeuft auch, wenn beim Start noch kein Geraet da war (vorher 1 Stunde Pause). (3) Solltemperatur (`Number` mit Tag `Setpoint` oder Name Soll-/Zieltemperatur) wird `thermostat` (5 bis 30 Grad), ausser Waermepumpe/Lueftung/Heizung (bleiben lesbar). (4) `Player` wird Schalter: an = PLAY, aus = PAUSE, Zustand PLAY/PAUSE als an/aus. Doku: `docs/devices.md`.

**Abnahme:** Tests in `test_discovery.py` (Solltemperatur, Player, Item-Ereignis loest sofort neue Erkennung aus), alle Tests gruen, ruff sauber. Live: siehe Eintrag unten.

**Grenzen:** Das Verhalten bei einem echten neuen Item ist nur mit simulierten Ereignissen getestet, ich habe in openHAB nichts angelegt (rote Linie). Nur-lesbare Technik bleibt es mit Absicht; wer sie doch steuern will, traegt sie mit `command_map` in `devices.yaml` ein. Rollback: Commit zurueckdrehen und neu deployen.


## Phase 29: Claude als Aufseher und Modellvergleich (2026-12-19)

**Anlass:** "Wenn die HomeKI nicht weiter weiß, soll Claude sie im Hintergrund selbst prompten und übersteuern können, damit möglichst jede Anfrage funktioniert. Außerdem: gibt es bessere, effizientere Modelle? Wenn ja, migrieren."

**Gebaut (Claude):** `claude/plan.py` (Protokoll: Text = Antwort, oder JSON-Plan mit `actions`, `ask_local`, `teach`, `say`; Parser, Katalog, Werkzeugliste), `claude/supervisor.py` (bis zu 4 Runden: Claude fragen, Aktionen mit Cats eigenen Werkzeugen ausführen, Ergebnisse zurückgeben; Lexikon beibringen; lokales Modell anweisen), Router `_supervise` und `run_local` (Szenarien oder lokaler Agent), neuer Escalation-Grund `stuck` in `agent/loop.py` (unbekanntes Gerät nach Neulesen, unbelegte Erfolgsmeldung), Einstellungen `CAT_CLAUDE_SUPERVISE` und `CAT_CLAUDE_MAX_ROUNDS`, Fußzeile "Claude hat dabei geholfen". Sicherungen im Backend: nur Cats Werkzeuge, `set_state` nur auf Verlangen (Befehl oder kurzes "ja"), Gegenteil-Prüfung, Allowlist und Bestätigung bei `high` unverändert, Audit `source: claude`, eine Anfrage = eine Frage im Tageslimit. Konzept und Grenzen: `docs/claude.md`.

**Nebenbei gefundener Fehler:** "Markise Ost" wurde als "alle Markisen" gelesen ("Ost" hat nur drei Buchstaben und fiel aus der Gruppenprüfung): `DeviceService.shutter_group` zählt jetzt kurze Wörter mit. Regressionstest in `tests/test_supervisor.py`.

**Modell:** Messung mit `scripts/model_bench.py` (Tabelle in `docs/offline.md`): `qwen3.5:4b` 22/24 aber 15,8 s statt 2,5 s je neuer Frage, `granite4.2:3b` 18/24, `ministral-3:3b` 18/24, `qwen3.5:2b` 8/24, `gemma4:e4b` (6,6 GB) passt nicht in den RAM. **Kein Wechsel**, `qwen3:4b-instruct-2507` bleibt.

**Abnahme:** 797 Tests grün (20 neue in `tests/test_supervisor.py`), ruff sauber. Live gegen die echte Brücke und openHAB: "Welche Markisen gibt es und wie stehen sie?" beantwortet (3 s), "Mach den Lichterschmuck draussen an" von Claude auf "Lichterketten Betrieb" abgebildet und geschaltet (3 s, danach von mir wieder ausgeschaltet).

**Grenzen:** Claude hat bei dem Live-Test nichts beigebracht (das Lehr-Feld ist seither im Prompt ausdrücklich erwähnt, live nicht erneut geprüft). Das Zusammenspiel in der Weboberfläche und per Sprache ist nicht von Hand geprüft. Jede Anfrage im Aufseher-Modus verbraucht Abo-Limit (Tageslimit 25 Fragen); der Gerätekatalog geht dabei an Anthropic (abschaltbar mit `CAT_CLAUDE_SUPERVISE=false`). Die Testmodelle (ca. 17 GB) liegen noch im Ollama-Volume. Rollback: Commits zurückdrehen und neu deployen, oder `CAT_CLAUDE_SUPERVISE=false`.

## Phase 30: Echo Dot 5 als Satellit über techo5 (2026-12-22)

**Anlass:** Der Nutzer hat einen Echo Dot der 5. Generation (ohne Uhr) gekauft und will ihn mit techo5 als Satellit nutzen.

**Gebaut:** `backend/src/cat/esphome/` (Register, Verbindung, Gesprächsablauf, Audio, Einstellungen, Einrichtung per Kommandozeile), `api_esphome.py`, Einstellungen `CAT_ESPHOME` und `CAT_AUDIO_BASE_URL`, Anleitung `docs/echo-dot.md`. `VoiceSession` kann ein Sprachende von außen annehmen (`finish()`), weil das Gerät es selbst erkennt; wird eine Antwort abgebrochen, endet jetzt auch ihre Sprachausgabe (gilt auch für `/ws/voice`).

**Entscheidungen**
- **Cat spricht die ESPHome-Schnittstelle des Geräts**, statt techo5 zu verändern: Updates von techo5 bleiben so möglich, und andere ESPHome-Satelliten könnten denselben Weg nutzen.
- Neue Abhängigkeit `aioesphomeapi`: die Bibliothek, mit der auch Home Assistant ESPHome-Geräte anspricht (Noise-Verschlüsselung, Protobuf). Selbst nachbauen wäre fehleranfälliger.
- Audio-Adresse ohne Login, aber mit einmaliger 256-Bit-Zufallszahl, weil das Gerät keine Anmeldung kann (`docs/echo-dot.md`, Abschnitt Sicherheit).

**Abnahme:** 832 Backend-Tests grün (35 neue in `tests/test_esphome.py`), ruff sauber. Ende-zu-Ende gegen eine simulierte Gegenstelle mit techo5s Protokoll- und Abspielcode, mit künstlicher Spracherkennung und Sprachausgabe. Dabei gefunden und behoben: Beim Ersatzweg lief eine abgebrochene Antwort in das nächste Gespräch weiter; bei langem Nachdenken nach einem kurzen Füllsatz konnte die Stille ausbleiben, die die Leitung offen hält.

**Nicht bestanden, weil nicht prüfbar:** echter Echo Dot, Whisper und Piper mit diesem Gerät, Netzweg zwischen Container und Gerät. Nicht auf dem Server ausgerollt.

**Offen (braucht den Nutzer):** Umbau des Geräts (USB-Kontakt an der Platine), feste IP, Schlüssel eintragen. "Hey Cat" für dieses Gerät müsste eigens trainiert werden.

**Rollback:** `CAT_ESPHOME=false` und Backend neu erstellen, oder Commits zurückdrehen. `data/config/esphome.yaml` und `data/config/esphome-keys/` stören dann nicht.

### Nachtrag: erster Betrieb am echten Gerät (2026-12-23)

**Stand:** Der Echo Dot ist umgebaut (techo5 1.0.113), als `wohnzimmer-dot` eingetragen und mit Cat auf dem Server verbunden. Der Nutzer hat ihn dafür im Tunnel `ohtunnel` freigegeben (`/etc/ohtunnel.nft`, Sicherung `/etc/ohtunnel.nft.bak-20261223`).

**Gefunden beim ersten Gespräch**
- **Uhrzeit eine Stunde zurück:** Der Container lief in Weltzeit. Compose setzt jetzt `TZ` aus `CAT_TIMEZONE` (Standard `Europe/Berlin`).
- **Lange Denkpause (30 s) mit drei Füllsätzen:** An der Frage "Wie spät ist es?" hingen vier Notizen aus dem Gedächtnis (1.749 Zeichen, auf dem Server nachgemessen, meist Zusammenfassungen früherer Gespräche). Das Modell brauchte 29 s dafür. Reine Uhrzeit- und Datumsfragen gehen jetzt ohne Notizen und Verlauf an das Modell, andere gesprochene Fragen mit höchstens zwei kurzen Auszügen (`only_asks_time`, `BRIEF_CHARS`).
- **Vorwärmen nach Hintergrundaufgaben** wurde übersprungen, wenn die letzte Anfrage unter 4 Minuten zurücklag. Jetzt läuft es immer. Das war ein echter Fehler, aber nicht die Ursache der 30 s.
- **Offen: RAM ist knapp.** Rund 840 MiB des Modells lagen im Swap; das kann Antworten zusätzlich bremsen.
- "22:44 Uhr" wird vor der Sprachausgabe zu "22 Uhr 44".

**Rollback:** Commit zurückdrehen und Backend neu bauen. Freigabe im Tunnel: Sicherung zurückkopieren und den Dienst `ohtunnel-nft` neu laden (sudo, nur der Nutzer).

## Phase 31: Verwaltung im Browser (2026-12-22)

**Auftrag:** "bau mir eine verwaltungs webanwendung, mit der ich alles verwalten und konfigurieren kann. orientiere dich an Home Assistant." Gelesen als: Satelliten und Cat selbst (Geräte, Räume, Szenarien, Einstellungen), als Teil der vorhandenen Oberfläche. Die Echo-Dot-Anbindung ist Phase 30.

**Gebaut:** zehn Seiten unter `#/verwaltung/...` (`frontend/src/admin/`), Schnittstelle `api_admin.py`, Änderungen an Geräten (`devices/overrides.py`), Einstellungen (`settings_store.py`), Satelliten anlegen, umziehen, Durchsage und Zugang erneuern (`satellites.py`, `ws/voice.py`), Neustart. Bedienung und Grenzen: `docs/admin.md`.

**Entscheidungen**
- Änderungen liegen neben `devices.yaml` und `.env`, nicht darin: Beide bleiben von Hand gepflegt, und Zurücksetzen ist einfach.
- Die Verwaltung wird erst beim Öffnen geladen, der Chat startet so schnell wie vorher.
- Neue Abhängigkeit `@mdi/js` (Apache-2.0): die Symbole, die auch Home Assistant nutzt. Nur die verwendeten landen im Paket.
- openHAB bleibt unverändert, darum sind Automationen nur lesbar und Szenarien nur startbar.

**Abnahme**
- Automatische Tests für Backend und Oberfläche grün, ruff und TypeScript sauber.
- Alle Seiten im Browser gegen ein nachgestelltes openHAB durchgespielt, am PC und in Handybreite.
- Zusammen mit dem Stand von Phase 30 geprüft: nachgestellten Echo Dot angelegt, verbunden und eingestellt.
- Neustart geprüft: Der Prozess beendet sich, wird von einer Schleife statt Docker neu gestartet, und die Seite verbindet sich wieder.
- **Nicht geprüft:** der echte Server, das echte openHAB, Neustart durch Docker, echte Satelliten.

**Nachtrag (2026-12-23), mit Phase 30 zusammengeführt:** Echo Dots ziehen beim Umbenennen eines Raums mit, zählen in der Übersicht als Satelliten, und die Seite "Satelliten" zeigt nach wenigen Sekunden von selbst, wer verbunden ist.

**Rollback:** Commits zurückdrehen und neu deployen. `overrides.json` und `settings.json` stören eine ältere Version nicht, sie werden dann ignoriert.

## Phase 32: Alltagsfunktionen wie bei Alexa (2026-12-23)

**Auftrag:** "Recherchiere was Alexa alles kann und gehe sicher, dass das cat auch kann und wenn nicht implementiere es." Gelesen als: alles, was ein Sprachassistent zu Hause sinnvoll kann. Was an Amazon-Diensten oder kostenpflichtigen Konten hängt, ist im Abgleich benannt und nicht nachgebaut. Routinen und eigene Skills sind Phase 33.

**Gebaut:** Paket `assistant/`, Schnittstelle `api_assistant.py`, zwei Karten im Arbeitsraum (Timer, Listen), Klingeln mit Stopp-Knopf auch am Handy, Werkzeug `assistant` für das lokale Modell und Claude, Skill-Schritt `assistant`. Bedienung, Abgleich mit Alexa und Grenzen: `docs/assistant.md`.

**Entscheidungen**
- **Feste Satzmuster statt Modell.** Das weicht vom Grundsatz "keine vorgefertigten Befehlssätze" ab, der für Gerätebefehle weiter gilt. Grund: Ein Wecker muss exakt stimmen, und das Modell braucht auf dem Server viele Sekunden.
- Der Echo Dot klingelt selbst (Timer-Ereignis der ESPHome-Schnittstelle). So wirken dort "Stopp", Aktivierungswort und Taste.
- Nachrichten, Radio und Kalender sind ab Werk aus, weil sie Daten mit neuen Zielen austauschen.
- Türen, Schlösser und Garagen lassen sich nicht zeitversetzt schalten. War Cat zur geplanten Zeit aus, wird nicht nachgeholt, nur gemeldet.
- Keine neue Abhängigkeit.

**Abnahme**
- Automatische Tests für Backend und Oberfläche grün, ruff und TypeScript sauber. Der Echo Dot ist darin nachgestellt.
- Kalender gegen einen echten CalDAV-Server (Radicale) geprüft: lesen, eintragen, wöchentlicher Termin, falsches Passwort.
- Oberfläche im Browser geprüft, am PC und in Handybreite.
- **Nicht geprüft:** echter Echo Dot, echte Sprache, Nextcloud, tagesschau.de und radio-browser.info (aus der Bauumgebung gesperrt), wie gut das lokale Modell das neue Werkzeug nutzt. Nicht auf dem Server ausgerollt.

**Rollback:** `CAT_ASSISTANT=false` schaltet alles ab. Beim Zurückdrehen der Commits stören `data/clock.json`, `data/lists.json` und `data/do-not-disturb.json` nicht.

## Phase 33: Skills mündlich beschreiben (2026-12-23)

**Auftrag:** "baue Skills ein, die man anders als alexa auch mündlich beschreiben kann und die dann abgespeichert und bei Bedarf ausgeführt werden (also dass cat mündlich den wunsch nach einem skript aufnimmt und dieses wenn auch bei Nötigkeit mit claude baut und zur Verfügung stellt)". Gelesen als: Einfaches baut das lokale Modell, Claude kommt nur dazu, wenn es nicht reicht. Alexas Routinen (Uhrzeit und Gerätezustand als Auslöser) gehören dazu.

**Gebaut:** Paket `skills/`, Schnittstelle `api_skills.py`, Seite "Skills" in der Verwaltung. Bedienung, Grenzen und Aufbau: `docs/skills.md`.

**Entscheidungen**
- Feste Schritte statt freiem Code: Cat kann vorlesen, was wirklich passiert, und jede Schaltung läuft durch den Gerätedienst. Python gibt es nur zum Rechnen in der Sandbox.
- Immer vorlesen und fragen, weil die Spracherkennung sich verhören kann.
- Der Prompt des lokalen Modells für normale Anfragen ist unverändert. Skills erkennt Cat vorher am Satz, das kostet keine Token.
- Ein Bau zählt als eine Frage im Tageslimit von Claude, das Limit selbst ist unverändert.

**Abnahme**
- Automatische Tests für Backend und Oberfläche grün, ruff und TypeScript sauber. Modelle, Geräte und Sandbox sind darin nachgestellt.
- Seite im Browser geprüft, am PC und in Handybreite.
- **Nicht geprüft:** wie gut das echte lokale Modell und Claude die Pläne schreiben, wie lange der Bau auf dem Server dauert, echte Geräte, echte Sprache. Das geht erst auf dem Server.

**Rollback:** `CAT_SKILLS=false` schaltet alles ab. Beim Zurückdrehen der Commits stört `data/skills.json` nicht.

## Phase 34: Befehle an den Echo selbst (2026-12-24)

**Auftrag:** "fixe, dass befehle, die nur den jeweiligen Echo betreffen wie lauter, leiser, stopp, pause, aus,... direkt ausgeführt werden und auf den sateliten gehen und nicht direkt an die ki [...] außerdem sollen solche befehle, die nicht standard sind von der ki verstanden werden und dann auch wieder zum echo zurückgehen als ausgeführte aktion".

**Gebaut:** `assistant/echo_words.py` und `echo_talk.py`, Werkzeug `echo` für das lokale Modell (Kurzzeile `E|Befehl`) und Claude. Bedienung und Grenzen: `docs/assistant.md`.

**Entscheidungen**
- Lautstärke läuft vor allen Rückfragen, "Leiser" wird also nie als Name verstanden.
- "Stopp" hält einen Rollladen an, der in den letzten 75 Sekunden losgefahren ist, sonst den Ton.
- Nach dem Aktivierungswort zählt Sprache schon ab 0,12 s (vorher 0,3 s), damit ein kurzes "Aus" nicht als Geräusch gilt.
- Der Prompt des lokalen Modells ist um zwei Sätze länger.

**Abnahme**
- Automatische Tests grün, vom Ton des nachgestellten Echo Dot bis zum Befehl an ihn.
- **Nicht geprüft:** echter Echo Dot, und wie zuverlässig das echte lokale Modell freie Formulierungen übersetzt (das Modell ist in der Bauumgebung nicht erreichbar).

**Rollback:** Commit zurückdrehen, es gibt keine neuen Daten.

## Phase 35: Gedächtnis und natürlichere Gespräche (2026-12-24)

**Auftrag:** Cat klüger und natürlicher machen, seltener nach der Person fragen, "Revidiere das" und "Brich das ab" verstehen, ein Kurz- und Langzeitgedächtnis nach dem Vorbild menschlicher Gespräche bauen.

**Ursachen (aus den Protokollen des Servers, nur gelesen):** Das Modell sah geschaltete Runden nicht und behauptete "Revidiert.", ohne zu schalten. Es ahmte die Frage "Bist du Roman?" nach. Der Echo Dot galt nicht als Mikrofon und bekam bei jeder Verbindung einen neuen Kanal.

**Gebaut**
- Kurz- und Langzeitgedächtnis: `docs/memory.md` (mit Quellen).
- Stimme und Nachfragen: `docs/people.md`.
- Geräte an Art und Ort finden: `docs/devices.md`.
- Gespräch: Selbstkorrektur im Satz ("Mach das Licht an, äh nein, aus"), "ach, doch nicht" am Satzende, Berichtigung danach ("Nein, hoch!"), "noch etwas heller", "Und morgen?" nach dem Wetter, sofortige Antwort auf "Danke" und "Hallo", beim Sprechen wechselnde Bestätigungen statt immer "Okay".

**Entscheidungen**
- Rückgängig und Abbrechen laufen fest vor dem Modell: Sie müssen stimmen und dürfen nicht nur behauptet werden.
- Älteres als 10 Minuten nimmt Cat nur nach Rückfrage zurück.
- Verblasste Notizen werden nicht gelöscht.
- Eine Websuche ist nicht eingebaut, weil sie Fragen an ein neues Ziel sendet. Das braucht eine Freigabe.
- Keine neue Abhängigkeit, keine neue Einstellung.

**Abnahme**
- Automatische Tests grün, darunter die Sätze und Stimmwerte vom 24.12., ruff sauber. Geräte, Modell und Stimme sind darin nachgestellt.
- **Nicht geprüft:** echter Server, echter Echo Dot, echte Rollläden, wie gut das lokale Modell die Zeile "Eben im Gespräch" nutzt und vorhandene Titel wiederverwendet. Die erste Fassung (hinter Caddy, mit Passwort) lief ab 24.12.2026, 19:16 Uhr, auf dem Server, `install.sh` nimmt ihren Caddy-Block wieder heraus.

**Rollback:** Commits zurückdrehen. `usage.json` und die neuen Felder in `people.json` stören eine ältere Version nicht. Eine ältere Version schreibt `people.json` aber ohne `mics` und `asked` zurück.

## Phase 36: Quick-Response und Python-Skripte (2026-12-24)

**Auftrag:** Cat dreistufig machen: zuerst feste Sätze mit Aktion und Antwort wie bei Alexa, dann das lokale Modell, dann Claude. Dazu eine eigene Seite in der Verwaltung mit Claude-Chat und einfache Python-Skripte ohne Rechte mit Übergabewerten für Quick-Response und Skills.

**Gebaut**
- Quick-Response: `docs/quick.md`. Python-Skripte: `docs/scripts.md`.
- Skills lassen sich in der Verwaltung auch anlegen und bearbeiten (`docs/skills.md`).
- Die Sandbox schaut öfter nach neuen Aufträgen, ein kurzes Skript braucht dadurch etwa 0,15 statt bis zu 0,5 Sekunden.

**Entscheidungen**
- Die Anweisung vom 2026-10-17 "keine vorgefertigten Befehlssätze" ist damit ersetzt.
- Geräte schaltet die erste Stufe nur, wenn jedes Wort verstanden ist. Türen, Schlösser und Garagen nie.
- Das Modell schreibt neue Formulierungen nur im Leerlauf dazu, damit niemand darauf wartet.
- Skripte laufen in der vorhandenen Sandbox, es gibt keinen neuen Container und keine neue Abhängigkeit.

**Abnahme**
- Automatische Tests, ruff und TypeScript grün. Verwaltung im Browser am PC- und Handyformat durchgespielt, mit nachgestellten Geräten und nachgestelltem Claude.
- Erkennung mit 312 Geräten und 200 eigenen Satzmustern: höchstens 5 ms in der Bauumgebung. Skripte liefen mit dem echten Sandbox-Programm (ohne Container), eine Endlosschleife bricht nach 15 Sekunden ab.
- Auf dem Server seit 24.12.2026 (ede01f6, mit Phase 35 und 38): 33 von 40 schaltbaren Geräten am Namen erkannt, keins verwechselt, höchstens 24 ms. Skript in der Sandbox: 0,1 s. Nichts geschaltet. Sicherung `~/homelm-backup-20261224-1525`, Images `homelm-backend:rollback-20261224-1525` und `homelm-sandbox:rollback-20261224-1525`.
- Offen: Einige Lampen stehen doppelt in Cat ("... Farbe" und "... OnOff Only"), "Welche Lichter sind an?" nennt sie deshalb zweimal. Bei Markisen heißt "schließen" herunterfahren.
- **Nicht geprüft:** echtes Schalten, Sprechen über den Echo, echtes Claude im Chat, Qualität der Formulierungen des lokalen Modells.

**Rollback:** Commits zurückdrehen oder `CAT_QUICK=false`. Skills mit dem Schritt "Python-Skript" kennt eine ältere Version nicht, vorher `data/skills.json` sichern. `quick.json` und `scripts.json` stören sie nicht.

## Phase 37: Musik-Player als eigene Anwendung (2026-12-24)

**Auftrag:** Apple Music (Abo) als Player in openHAB, notfalls über einen simulierten Web-Player mit Anmeldung per Apple-ID und Code. Ausgabe per AirPlay auf dem Yamaha oder auf dem Echo, einstellbar, auch so, dass der Echo nur zum Sprechen da ist. Danach: "trenn den Apple music player von Cat. es soll einzeln sein." Zuletzt: keine Domain, nur per IP und Port im Heimnetz, ohne Passwort.

**Gebaut:** eigene Anwendung in `music-player/` mit eigener Webseite und eigenen Daten. Sie läuft ohne Cat und erscheint in openHAB als Player. Cat hat nur noch eine Fernbedienung (`cat/music/`, Musikkarte). Der erste Aufbau als Teil von Cat ist ersetzt.

**Entscheidungen**
- Echter Chrome mit Apples Webseite, weil Apple für Linux nichts anderes anbietet und der Kopierschutz unangetastet bleibt.
- Eigenes Compose-Modul in `/srv/docker`. Port nur an `192.168.0.10` und `127.0.0.1`, nichts in Caddy.
- Ohne Passwort und Token (Anweisung des Nutzers): Wer im Heimnetz ist, darf alles. Der Player prüft weiter den Namen im Aufruf und die Herkunft, damit keine fremde Webseite ihn bedient.
- Der Player kennt Anlagen und Standardausgabe, Cat fragt sie ab. Einstellungen gibt es nur an einer Stelle.
- Den Ton für den Echo reicht Cat weiter, weil der Echo so nur eine Adresse braucht.
- Kein Java-Add-on für openHAB: Das vorhandene HTTP-Binding reicht.
- Abhängigkeiten nur im Player: `aiohttp`, `pyatv` (AirPlay, Version festgenagelt, weil innere Klassen benutzt werden), `rapidfuzz`.

**Abnahme**
- Automatische Tests für Player, Backend und Oberfläche grün.
- Kette in der Bauumgebung: Webseite im Browser, echter Chrome mit **nachgebauter** Apple-Seite, Ton per AirPlay an shairport-sync 4.3.7. Der Testton kam unverfälscht an.
- Auf dem Server: Image gebaut (1,94 GB), Probelauf ohne Anmeldung. Apples Seite lädt, der Yamaha antwortet aus dem Docker-Netz, Chrome braucht rund 345 MB, in der Spitze 483 MB. Grenze deshalb 700 MB.
- Dabei gefunden: pyatv kündigt rohes PCM widersprüchlich an, shairport-sync machte daraus Rauschen. Der Player sendet jetzt ALAC.
- **Nicht geprüft:** echte Apple-Seite und Anmeldung mit Code, echter Yamaha, echter Echo, echtes openHAB. AirPlay 2 und "AirPlay 1 mit Prüfung" liefen gegen keinen Empfänger. Die erste Fassung (hinter Caddy, mit Passwort) lief ab 24.12.2026, 19:16 Uhr, auf dem Server, `install.sh` nimmt ihren Caddy-Block wieder heraus.

**Nachtrag: suchen und auswählen.** Auftrag: "in openhab/ cat jede Playlist/ song spielen/ suchen", als Widget "Apple Music Player" auf einer Seite "Apple_Player".
- Player: Suche mit bis zu 12 Treffern je Art, alle eigenen Playlists (alle Seiten von Apple). openHAB bekommt die Trefferliste als JSON in einem Item, weil das HTTP-Binding nur abfragen kann.
- Cat: Suche in der Musikkarte, "Such Lieder von Queen", "Spiel Nummer zwei", "Welche Playlists habe ich?".
- Geprüft an einem echten openHAB 4.2.2 mit HTTP-Binding in der Bauumgebung, Apple-Seite nachgebaut. Dabei gefunden: openHAB schreibt "&" unverschlüsselt in die Adresse.
- Widget und Seite fügt der Nutzer in der Oberfläche ein, dafür braucht es die Rechte eines Administrators.
- Auf dem Server seit 24.12.2026, 19:58 Uhr (295284c): Player und Cat laufen, das Thing in openHAB ist online. Sicherung `~/homelm-backup-20261224-195659`, Image `homelm-backend:rollback-20261224-195659`. Noch offen: Ton auf dem Yamaha, Suche mit dem echten Apple-Konto, Speicher beim Abspielen.
- Widget und Seite sind in der Main UI eingerichtet und funktionieren (Nutzer, 25.12.2026).

**Rollback:** Cat: `CAT_MUSIC_URL` leeren und neu starten. Player: siehe `music-player/README.md`.

## Phase 38: Familienkalender über openHAB (2026-12-24)

**Auftrag:** "Binde meinen Familienkalender in Openhab ein und gib dann Cat darüber zugriff zum lesen und schreiben". Gelesen als: Die Nextcloud hinter der Website bekommt openHAB als Teilnehmer, und Cat geht über openHAB, nicht direkt. Eingebunden ist der gemeinsame Kalender "Familie", nicht die persönlichen.

**Gebaut:** Regel, Items und Einrichtungsskript in `openhab/`, Transport und Sätze in `assistant/`. Bedienung, Einrichtung und Grenzen: `docs/kalender.md`.

**Entscheidungen**
- Regel in openHABs eingebauter Sprache (Rules DSL), kein Add-on. Das iCalendar-Binding kann nur lesen.
- Die Regel ist ein enger Briefkasten für genau einen Kalender. Das Verstehen und Ändern der Termine bleibt in Cat, wo es Tests hat.
- App-Passwort über Nextclouds Login Flow v2: niemand tippt oder sieht es.
- Löschen erst nach "ja", Serien ändert Cat nicht.

**Abnahme**
- Von Cat bis zur Nextcloud mit den echten Programmen geprüft (openHAB 4.2.2 und Nextcloud 33 als Container in der Bauumgebung): lesen, Serie, eintragen, verschieben, löschen, Zugang per Link, mit der Gruppe geteilter Kalender, fehlender Zugang, verbotene Anfragen. Dazu automatische Tests mit nachgestelltem openHAB.
- Auf dem Server seit 24.12.2026 (db8e250): Regel meldet "ok", Cat liest den Kalender über openHAB. Sicherung `~/homelm-backup-20261224-1235`, Image `homelm-backend:rollback-20261224-1235`.
- **Nicht geprüft:** Schreiben auf dem Server, echte Sprache.

**Rollback:** `CAT_CALENDAR_OPENHAB=false`, Rest in `docs/kalender.md`.

## Phase 39: Neue Stimme Supertonic (2026-12-24)

**Auftrag:** Bessere Stimme als Thorsten. CosyVoice fiel weg, weil es eine Grafikkarte braucht. Nach Hörproben: "Supertonic, Mann 2 mach den".

**Gebaut:** `voice/supertonic.py`, Auswahl in der Verwaltung. Beschreibung und Messwerte: `docs/voice.md`.

**Entscheidungen**
- `sherpa-onnx` mit dem int8-Modell statt des Pakets `supertonic`: Prüfsumme und Quelle liegen fest (GitHub), wenig Speicher. Neue Abhängigkeiten: `sherpa-onnx`, `num2words`.
- Piper bleibt geladen, damit Cat nie stumm ist.
- Ton mit 22050 Hz wie bisher, damit sich für Echo und Satelliten nichts ändert.
- `mem_limit` von Cat 1920 statt 1536 MB.

**Abnahme**
- Automatische Tests grün, dazu das echte Modell zusammen mit Piper in einem Prozess. Eine Spracherkennung verstand Uhrzeit, Datum, Minusgrade und Tausender richtig.
- Tempo auf dem Server gemessen, in einem eigenen Container.
- Auf dem Server seit 24.12.2026 (d00b976): Stimme `supertonic-mann-2` geladen, Echo und openHAB verbunden, Cat belegt 1,1 GiB, danach 1,5 GB verfügbar. Sicherung `~/homelm-backup-20261224-191036`, Image `homelm-backend:rollback-20261224-191036`.
- **Nicht geprüft:** Klang am Echo Dot, Tempo während das lokale Modell rechnet.

**Rollback:** In der Verwaltung "Piper" wählen und Cat neu starten. Vor einer älteren Version die Einstellungen "Sprachausgabe" und "Supertonic-Stimme" zurücksetzen: Sie kennt die beiden in `settings.json` nicht und schaltet dann die Gerätesteuerung auf "nur lesen".

## Phase 40: Fehlerhilfe mit Claude (2026-12-24)

**Auftrag:** "bau [...] noch einen claude chat in die verwaltung von cat ein, womit man fehler beheben kann". Gelesen als: Claude findet die Ursache selbst und repariert, was sich in Cat einstellen lässt, nach Bestätigung.

**Gebaut:** Paket `doctor/`, Seite "Fehlerhilfe", Log-Datei `data/cat.log`. Beschreibung: `docs/doctor.md`. Der Chat der Quick-Responses und dieser teilen sich `claude/chat.py` und `ClaudeChat.tsx`.

**Entscheidungen**
- Claude bekommt keine Shell und keinen Zugriff auf den Server. Es bittet Cat um Einblicke, und Cat hat eine feste Liste von Reparaturen.
- Programmfehler behebt es nicht selbst, sondern schreibt einen Bericht. Auf dem Server läuft nur, was der Nutzer freigibt.
- Kein neuer Container und keine Änderung an der Brücke.

**Abnahme**
- Automatische Tests grün. Im Browser am PC- und Handyformat mit nachgestellter Brücke: fragen, nachsehen, übernehmen, Bericht.
- Erste Probe mit echtem Claude (24.12.2026, 62988d1): Statt JSON kamen als Text ausgeschriebene Werkzeugaufrufe, und Cat zeigte sie als Antwort. Seitdem weist Cat so etwas ab und fragt neu.
- Zweite Probe (fc9ba5b, leerer Datenordner): Beide Testfragen sinnvoll beantwortet, eine mit passender Reparatur, eine mit Fundstellen im Code.
- Auf dem Server seit 24.12.2026, 21:06 Uhr (fc9ba5b): healthy, openHAB verbunden. Sicherung `~/homelm-backup-20261224-210240`. Ganz ohne Fehlerhilfe: Image `homelm-backend:rollback-20261224-205217`.
- **Nicht geprüft:** die Seite im Browser auf dem Server, Reparaturen an echten Daten.

**Rollback:** Älteres Image starten. `data/cat.log` und `data/doctor-chat.json` stören es nicht.

## Phase 41: Drei Stufen, erste Stufe so umfangreich wie Alexa (2026-12-24)

**Auftrag:** Alle Alexa-Befehle zusammentragen, die erste Stufe ohne KI mindestens gleichwertig machen, danach lokales Modell und Claude, alles in einem Chat mit gemeinsamem Kontext.

**Gebaut:** Paket `reflex/`, Farben und relative Befehle für Geräte, Rückfragen, mehrere Befehle in einem Satz, Verlauf für Stufe 2 und 3, vorgezogene Texterkennung. Plan, Aufbau, Messung: `docs/reflex.md`. Alle Befehle: `docs/befehle.md`.

**Entscheidungen**
- Bausteine statt Satzliste, und nichts Statistisches: Dafür fehlen Trainingsdaten, und ein falsch geratener Schaltbefehl ist schlimmer als ein paar Sekunden Modell.
- "Mach das Licht an" ohne Raum fragt nach, statt das Modell raten zu lassen. "Rollos runter" meint alle.
- Schaltbefehle warten nicht mehr auf die Rückmeldung des Geräts. Meldet openHAB beim Senden einen Fehler, sagt Cat das weiterhin sofort.
- Keine neuen Abhängigkeiten.

**Abnahme**
- Katalog: 348 von 360 Sätzen auf der erwarteten Stufe (vorher 200), der Rest braucht Musikanlage oder gelernte Stimmen. Der Katalog läuft als Test mit.
- Stufe 1 in der Bauumgebung mit 190 Geräten: 1 bis 11 ms.
- **Nicht geprüft:** echte Geräte (auch Farben an echten Lampen), echte Sprache, Tempo auf dem Server, Antwortqualität des lokalen Modells mit dem längeren Verlauf.

**Geklärt:** "Markisen schließen = ausfahren" (Nutzer, 24.12.2026), öffnen ist einfahren.

**Auf dem Server seit 24.12.2026, 22:41 Uhr** (Freigabe des Nutzers: "ja publishe den Umbau."), zuerst Commit f14e3be. Container gesund, openHAB (469 Geräte) und Echo verbunden, keine Fehler im Log, ohne Anmeldung 401. Speicher verfügbar vorher 1333 MB, nachher 1281 MB. Sicherung `/home/catscastle/homelm-backup-20261224-223932`, Image `homelm-backend:rollback-20261224-223932`.

**Fund an der echten Geräteliste (nur gelesen, nichts geschaltet), danach behoben:** "Mach das Licht an" traf ohne Rückfrage "Lichterketten Betrieb", weil die unscharfe Suche nur die Art kannte; jetzt fragt Cat nach. "Alle Lichter aus" nahm auch "Zeitschaltung Weihnachtsbeleuchtung" mit; Hilfsschalter (Zeitschaltung, Automatik, Status, Szenario) zählen nicht mehr als Licht.

**Korrektur auf dem Server seit 24.12.2026, 22:50 Uhr** (Commit 29ef0af, Freigabe des Nutzers: "ja"). Gesund, openHAB und Echo verbunden, beide Sätze im laufenden Container nur lesend bestätigt. Speicher verfügbar danach 1940 MB. Rückweg: Image `homelm-backend:rollback-20261224-224900` (Stand f14e3be) samt `/home/catscastle/homelm-backup-20261224-224900`; ganz vor den Umbau führt der Stand `20261224-223932`. Weiter ungeprüft: echtes Schalten, echtes Gespräch und Tempo am Echo.

**Rollback:** Älteres Image starten, Daten bleiben verträglich. Einzeln: `CAT_VOICE_EARLY=false`, Bereiche unter Quick-Response abschalten.

## Phase 42: Musik beim Sprechen leiser, abschaltbar (2026-12-24)

**Auftrag:** "mach, dass man ausschalten kann dass er die Musik beim sprechen leiser macht"

**Gebaut:** Schalter "Musik beim Sprechen leiser" in der Verwaltung (Gruppe Musik, gilt sofort), dazu der Satz "Mach die Musik beim Sprechen nicht mehr leiser". Gilt für Anlage und Echo, Beschreibung: `docs/music.md`. Der Musik-Player bleibt unverändert.

**Entscheidungen**
- Am Echo regelt das Gerät selbst. Cat stellt dessen Regler "Music ducking" auf 0 und später zurück. Laut Quelltext von techo5 heißt 0: gar nicht leiser. Am Echo ausgelesen: Wert -15, Bereich -40 bis -3. Deshalb schickt Cat erst -3, dann 0 (die erste Fassung auf dem Server, 47e2be6, blieb bei -3).
- Nebenbei behoben: Lagen zwei Gespräche kurz hintereinander, konnte die Musik im zweiten zu früh wieder laut werden.

**Abnahme:** Automatische Tests grün, Player und Echo nachgestellt. **Nicht geprüft:** echter Echo, echter Yamaha.

**Auf dem Server seit 24.12.2026, 23:49 Uhr** (47e2be6, Freigabe des Nutzers: "ja"): gesund, openHAB (469 Geräte) und Echo verbunden, keine Fehler im Log. Der Schalter steht auf an. Sicherung `~/homelm-backup-20261224-234704`, Image `homelm-backend:rollback-20261224-234704`.

**Rollback:** Vor einer älteren Version die Einstellung zurücksetzen und beim Echo prüfen, dass "Music ducking" wieder den alten Wert hat. Eine ältere Version kennt `music_duck` in `settings.json` nicht und schaltet dann die Gerätesteuerung auf "nur lesen".

## Phase 43: So schnell wie möglich (2026-12-25)

**Auftrag:** "Gehe das komplette System von vorne bis hinten selbstständig durch und mach alles so effizient und schnell wie möglich [...] Stufe 1 (primär) und stufe 2 so qualitativ gut, effizient und vor allem so schnell wie möglich!"

**Vorher gemessen** (Server, 16 echte Äußerungen seit dem Umbau, ab dem letzten Wort): feste Befehle 4,2 s bis zum ersten Ton, davon 1,1 s Pause, 2,2 s Texterkennung, 0,9 s Stimme. Lokales Modell: Antwort ab etwa 20 s, weil Hintergrundaufgaben Cats gelesene Anweisungen aus dem Modell verdrängten.

**Gebaut** (Einzelheiten: `docs/voice.md`)
- Satzende sofort bei vollständigen Befehlen, schnelle Spracherkennung mit Gegenprobe, kürzeres Whisper-Fenster, vorbereitete Antworten in Cats Stimme, Modelle warmhalten, Piper erst bei Bedarf.
- Lokales Modell: Alle Hintergrundaufgaben beginnen mit denselben Anweisungen wie Cat (`llm/shared.py`), sie werden also nicht neu gelesen. Der erste Satz wird gesprochen, sobald er steht. Das Aktivierungswort weckt das Modell.
- Stufe 1 versteht mehr: Wetter an anderen Orten (sagt ehrlich, dass Cat nur das Wetter am Haus kennt, vorher riet das Modell), Dachrollo, typische Hörfehler.

**Runden** (nachgesprochene Sätze auf dem Server mit `scripts/latency_bench.py`, letztes Wort bis erster Ton, Einzelmessungen)

| Satz | vor Runde 1 | Runde 1 (01:12) | Runde 2 (02:06) | Runde 3 (09:45) |
|---|---|---|---|---|
| Wie spät ist es? | 3,12 s | 1,45 s | 1,71 s | 1,32 s |
| Timer auf 12 Minuten | 2,92 s | 1,78 s | 1,29 s | 1,45 s |
| Lauter | 2,92 s | 1,40 s | 1,38 s | 1,38 s |
| Danke | 2,81 s | 1,31 s | 0,39 s | 0,37 s |
| Milch auf die Liste | 3,19 s | 1,31 s | 0,49 s | 0,54 s |
| Hauptstadt von Australien (Modell) | 8,46 s | 10,06 s | 6,62 s | 3,65 s |
| Himmel blau (Modell) | 12,93 s | 11,71 s | 11,06 s | 7,59 s |

- Runde 3 lädt Whisper nur noch bei Bedarf: Spitze im Messlauf 1369 statt 1886 MB.
- Runde 4: Umständliche Wünsche laufen ohne Modell (`reflex/rephrase.py`: "Mach doch endlich mal das Licht an, man sieht ja nix", "Es wäre super, wenn das Rollo halb zu wäre", "Kannst du mich in einer Viertelstunde an die Pizza erinnern?"). Hängt eine Bedingung oder Einschränkung daran ("aber nur kurz", "wenn ich gehe"), entscheidet weiter das Modell. Übliche Timer-Antworten sind vorgesprochen.

- Runde 4 gemessen (10:20): Wie spät 1,08 s, Timer 0,49 s, Lauter 0,92 s, Danke 0,44 s. Fünf Kerne mit je drei Threads machen die Stimme 28 Prozent schneller.
- Runde 5, "ich habe das Gefühl, dass nahezu alles aufs Modell geht": Das stimmte. Von 48 erkannten Sätzen seit dem 24.12. 21 Uhr gingen 36 ans Modell oder an Claude. Darauf die Anweisung: "es soll alles auf grundebene mindestens so gut wie Alexa sein und dann wenn alexa nicht mehr weiterwissen würde mit dem Modell reingrätschen".

**Runde 5, freie Formulierungen** (Testhaus, ohne Sprache; "neu" heißt: Sätze vor dem Nachbessern noch nie geprüft)

| Reihe | Sätze | beim ersten Versuch am Modell | nach dem Nachbessern |
|---|---|---|---|
| Alltag 1 und 2 | 347 | 42 von 174 (nur Reihe 1 gemessen) | 23 |
| typische Alexa-Sätze | 200 | 37 | 6 |
| Alltag neu | 171 | 41 | 6 |
| Alltag neu | 143 | 27 | 5 |
| bewusst sehr frei | 60 | 28 | 7 |
| Alltag neu, letzte Reihe | 40 | 6 | 0 |

- Ehrlich gelesen: Bei Sätzen, die niemand vorher geprüft hat, landete zuletzt noch etwa jeder siebte beim Modell. 68 Gegenproben (Wissensfragen, Erzählungen, Bedingungen) bleiben beim Modell und schalten nichts.
- `reflex/rephrase.py` liefert jetzt mehrere Fassungen (`rephrasings`): Regeln, einfacher gebaut, ohne Füllwörter. Kosten: im Mittel rund 1 ms auf dem Entwicklungsrechner.
- Neu ohne Modell: "Wann regnet es" (stündliche Werte desselben Wetterdienstes), Frost, Wind, Luftfeuchte, mehrere Tage, "alle Lichter aus außer", zwei Timer, Wecker früher oder später, geplantes Schalten mehrerer Geräte, Lied von vorn, Zufall, Dauerschleife, offene Fenster (nur lesen), Jahreszeiten.
- Behobene Fehler: "Milch auf die Liste setzen" legte eine Liste "Setzen" an, "Tu Bananen auf die Liste" strich sie, "Mach Musik" hielt sie an, "Schneit es morgen" antwortete mit Regen, "Weck mich am Wochenende" galt nur für einen Tag, "Lass das Licht an" fragte nach dem Licht.
- Behauptet das lokale Modell ohne Schaltvorgang "Licht im Wohnzimmer an", fällt das jetzt auf (`intents/claims.py`).

- Eingespielt am 25.12. um 12:22 Uhr (d419ac2): von den 48 echten Sätzen versteht Stufe 1 jetzt 20 statt 12, der Rest ist vor allem Gespräch, Mitgehörtes und Wissen. Gemessen: Danke 0,4 s, Uhrzeit 1,1 s, Wetter morgen 1,6 s. Sicherung 20261225-121917.
- Danach: Eine Musikanlage gilt als ein Gerät (`quick/house.py`). "Yamaha aus" schaltet nur den Betrieb, "Yamaha lauter" regelt ihre Lautstärke, auch ohne Musik von Cat, höchstens 50 Prozent auf Ansage.
- Eingespielt um 12:33 Uhr (2294079), mit der echten Geräteliste geprüft, ohne zu schalten. Sicherung 20261225-123132 (Stand d419ac2). Offen: der Absenkungswert am Echo ist nicht abgelesen. In `/srv/homelm/bench/probe7` liegen Kopien von Cats Daten, die weg können.

**Vergleich der Anweisungen für das lokale Modell** (Antworten wie gewünscht): kurz 38 von 44, gelenkt 38 (vier Gerätefehler), gesprächig 36. `compact` bleibt. Gemma 4 E2B schaffte 17 bis 22 von 36, qwen3 29. Bekannte Schwäche: qwen3 erfindet Fakten.

**Entscheidungen**
- Alles bleibt auf dem Server (Nutzer: "ok dann lassen wir das" zum Rechnen auf dem Echo, "nein der kommt als helfer nicht in frage" zum PC).
- Parakeet statt Whisper: schneller und genauer. Whisper bleibt als Ersatz, wird aber nur bei Bedarf geladen.
- Keine neue Abhängigkeit, ein neues Modell (640 MB auf der Platte). Die Prüfsumme ist selbst berechnet, nicht mit einer veröffentlichten verglichen.

**Sicherungen auf dem Server:** `homelm-backend:rollback-<Zeit>` und `~/homelm-backup-<Zeit>`: 20261225-005918 (Stand 47e2be6), 20261225-015525 (c63385d), 20261225-092646 (71dbaef), 20261225-100305 (cbc28dd), 20261225-103733 (30baf5b).

**Rollback:** Einzeln `CAT_LOCAL_PROMPT=compact`, `CAT_CPUS=3.0`, `CAT_STT_FAST=false`, `CAT_VOICE_EARLY=false`. Ganz: älteres Image starten, die Daten bleiben verträglich.

## Phase 44: Internet, Standort und die Befehle aus sieben Artikeln (2026-12-25)

**Auftrag:** Alle Befehle aus sieben Artikeln über Alexa sollen gehen, Cat soll den Standort kennen, googeln und das Ergebnis zusammenfassen, danach direkt online.

**Gebaut**
- Paket `web/` (`docs/web.md`): Standort, Entfernungen, Wetter an anderen Orten, Pollenflug, Lexikon, Zahlen und Alter, Bundesliga, Websuche über das Claude-Abo.
- Brücke: eigene Betriebsart nur mit `WebSearch`. Dabei behoben: Ohne Eingangsordner verlor Claude die Lesewerkzeuge für das Gedächtnis.
- Quiz, Stadt Land Fluss, Geschichten, Lieder, Sprüche, "Was hast du gehört", Verlauf löschen (mit Rückfrage), Müllabfuhr aus dem Kalender.
- Sätze, die die Musik fälschlich für sich hielt ("Spiel ein Tierquiz"), laufen richtig.

**Gemessen** (Testhaus, gestellte Dienste): Von 262 Sätzen aus den Artikeln gingen vorher 155 ans Modell, jetzt 34 (Übersetzungen, Rezepte, offene Fragen, Türen, Szenen, Geräte, die es im Testhaus nicht gibt). 68 Gegenproben: 63 bleiben beim Modell, 5 beantwortet Stufe 1 richtig.

**Geht nicht, Cat sagt es ehrlich:** Anrufe, Nachrichten und Drop-In, Bestellungen, Netflix und Fire TV, Podcasts und Hörbücher, Bluetooth, Handy suchen, Vorspulen im Lied, Wecken mit Musik, Flüstermodus, Routen mit Live-Verkehr.

**Eingespielt** am 25.12. um 13:13 Uhr (fa848af), Sicherung 20261225-131027. Mit echten Diensten geprüft: Lexikon, Wikidata, Bundesliga, Wetter in Hamburg, Pollen, Nachrichten, Radiosuche. Dabei gefunden und danach behoben:
- Die alte Brücke kann nicht suchen und erfand Ergebnisse samt Quelle. Cat verwirft jetzt jede Antwort, für die Claude kein Werkzeug benutzt hat. Der Neustart der Brücke braucht `sudo` (`claude.env`), das macht der Nutzer.
- Wikimedia bremst bei vielen schnellen Anfragen (HTTP 429): einmal kurz warten, dann noch ein Versuch. Leere Treffer werden nicht gemerkt.
- "Rhein" fand zuerst den Familiennamen, "Sankt Augustin" heißt beim Dienst "St. Augustin", "leichter Regen" bei 3 Prozent widersprach sich.
- Name und Koordinaten des Wohnorts passen auf dem Server nicht zusammen. "Ich wohne in ..." berichtigt das jetzt auch bei gleichem Namen.
- Nachbesserungen eingespielt um 13:23 Uhr (ee93549), Sicherung 20261225-132149. Brücke vom Nutzer um 14:54 Uhr neu gestartet.
- **Websuche abgenommen:** 11 von 11 Suchen mit Antwort, 9 bis 13 s. Stichproben (DAX, Bundeskanzler, Sonnenfinsternis, ARD-Programm) gegengeprüft und richtig. `haiku` bleibt: im Schnitt 10,6 statt 11,5 s, und `sonnet` hängte Bemerkungen über Anweisungen in den Suchergebnissen an.
- Offen: Der Nutzer muss den Wohnort einmal ansagen, die Koordinaten passen nicht zum Namen. Wikidata bremst nach mehreren schnellen Fragen etwa 30 bis 40 s.

## Phase 45: Natürlich sprechen (2026-12-25)

**Rückmeldung des Nutzers:** "Er sagt statt am zweiten 'am zwei (dann lange pause) oktober'", "Und beim Jahr auch sperrig".

**Ursache:** Der Zerteiler hielt den Punkt in "2. Oktober" für ein Satzende und schickte "am 2." allein zur Stimme. Jahreszahlen liefen als "eintausendneunhundert...".

**Gebaut:** `voice/spoken.py` für alle Wege (feste Antworten, Modell, Claude, Websuche, Durchsagen): Datum mit Beugung, Jahre, Uhrzeiten, Bereiche, Spielstände, Geld, Einheiten, Abkürzungen, Brüche, Telefonnummern, "1 Minute" als "eine Minute". Der Text im Chat bleibt, wie er war.

## Phase 46: Von selbst nachschlagen (2026-12-25)

**Auftrag:** "Er soll fragen nach dingen die er nicht kennt an die Ki geben und dann entscheiden (wenns anders geht auch ohne ki) dass er dann googelt", der Suchwunsch soll "irgendwo in der Anfrage kommen". Das Tageslimit bleibt bei 25.

**Gebaut:** `web/curious.py` (klare Faktenfragen gleich in die Suche), `web/wish.py` (Suchwunsch überall im Satz, "Dann google das"), Übergabe aus dem Modell an die Suche statt an Claudes Gedächtnis. Regeln: `docs/web.md`.

**Eingespielt** am 25.12. um 15:22 Uhr (03fc979), Sicherung 20261225-152058. Phase 45 lief schon ab 15:18 Uhr (17f552c), Sicherung 20261225-151531: längste Pause mitten im Satz 0,04 bis 0,22 s in sechs Sätzen. Das Rücklesen durch die Spracherkennung fehlt (zu wenig Speicher im Container).
**Abnahme im Chat:** drei von drei Suchen richtig ausgelöst (Haizähne von selbst, "google das mal" am Satzende, "Dann google das"), zwei Gegenproben ohne Suche. Offen: Bei "weiches Ei" und "Warum ist das Internet so langsam" gab das lokale Modell an Claude ab, das kostet je eine Frage vom Tageslimit. Füllsatz "sehe schnell bei Weiches nach", einmal "agy:" vor einer Antwort des lokalen Modells.

## Phase 47: Kalender im Alltag, zwei Zwischensprüche weg (2026-12-25)

**Auftrag:** "Streiche die Zwischenphrasen Kurz ich denke und gleich im kopf", im Kalender allgemein fragen, was noch ansteht, Ereignisse hinzufügen, fragen, wann ein bestimmtes Ereignis ist.

**Gebaut**
- `assistant/calendar_talk.py` (ersetzt die Satzmuster in `caldav.py`): offene Fragen (zwei Wochen, sonst der nächste Termin danach), Zeiträume, freies Eintragen mit Dauer und über mehrere Tage, "Wann ist ...?" mit ähnlichen Titeln. Alles ohne Modell, Sätze in `docs/kalender.md`.
- Behoben: "Trag Friseur morgen um 15 Uhr ein" landete um 15:01 Uhr ("ein" als Minute). Bei "Wie heißt der Termin?" kam die Uhrzeit mit in den Titel. "Um drei" beim Eintragen ist jetzt 15 Uhr.
- Das Jahr sagt Cat nur noch dazu, wenn der Tag mehr als 300 Tage weg ist.
- Füllsätze mit "denken", "Kopf" und "Gedanke" gesperrt, auch schon gespeicherte und selbst geschriebene. Ein Gerätename im Füllsatz muss ein Hauptwort aus der Frage sein ("bei Weiches nach"). "agy:" vor Antworten des lokalen Modells wird abgeschnitten.

**Gemessen** (Testhaus mit nachgestelltem Kalender): Von 89 Fragen gingen vorher 65 ans Modell, jetzt 12 (Gegenproben und das mehrdeutige "Was kommt noch?"). Von 52 Sätzen zum Eintragen vorher 21, jetzt 4 zu Recht.

**Eingespielt** am 25.12. um 15:43 Uhr (e0431cc), Sicherung und Image `20261225-154128`. Lesend geprüft über den Chat: fünf Kalenderfragen in 0,2 bis 0,5 s ohne Modell. Acht gestrichene Füllsätze sind aus der laufenden Liste verschwunden, darunter "Kurz, ich denke." und "Kurz im Kopf.". Offen: Das Eintragen ist nur im Testhaus geprüft, nicht im echten Kalender, und Antworten mit mehreren Terminen kamen live noch nicht vor.

**Nachbesserung (Rückmeldung des Nutzers):** Ein Essen in einem Gasthof stand im Kalender, Cat fand es nicht (Name hier geändert). Verstanden wurde "Brandel", die Suche verlangte jedes Wort im Titel, und das lokale Modell behauptete dann ungeprüft, der Termin stehe nicht im Kalender. Jetzt vergleicht die Suche auch den Klang, Ort und Beschreibung, "Essen im Brandl" findet auch "Brandl", halbe Treffer nennt Cat als solche. "Schau im Kalender, wann ..." wird verstanden. Behauptet das Modell etwas über den Kalender, ohne nachzusehen, sagt Cat stattdessen, dass es die Frage nicht verstanden hat.

**Eingespielt** am 25.12. um 15:55 Uhr (e997f55), Sicherung und Image `20261225-155354`. Drei Fragen nach dem Termin, auch mit verhörtem Namen, im Chat richtig beantwortet (0,2 bis 0,8 s, ohne Modell). Am Echo nicht gesprochen geprüft.
