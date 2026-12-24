#!/usr/bin/env bash
# Richtet den Musik-Player auf dem Server ein (README.md). Als root ausführen.
#
#   bash install.sh             Player bauen und starten
#   bash install.sh openhab     Player in openHAB eintragen, nach neuen Anlagen noch einmal
#   bash install.sh alles <Adresse> <Name>   beides, mit dieser Anlage als Standardausgabe
#
# Fremde Container werden nicht neu gestartet. Von geänderten Dateien liegt eine Sicherung daneben.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="${BASE:-/srv/docker}"
CONF="${CONF:-$BASE/openhab/conf}"
CADDYFILE="$BASE/caddy/Caddyfile"
ADDRESS=192.168.0.10:8098  # wie in compose.musik.yaml
OLD_BLOCK="musik.catscastlecloud.de {"
STAMP="$(date +%Y%m%d-%H%M%S)"

say() { printf '\n== %s\n' "$*"; }
fail() { printf '\nABBRUCH: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "Bitte als root ausführen."
cd "$BASE"
[ -f .env ] || fail "In $BASE fehlt die .env."

openhab() {
  say "Player in openHAB eintragen"
  for kind in things items; do
    [ -d "$CONF/$kind" ] || fail "$CONF/$kind gibt es nicht."
    file="$CONF/$kind/musikplayer.$kind"
    text="$(docker compose exec -T musik-player /app/.venv/bin/python -m musicplayer "$kind")"
    [ ! -f "$file" ] || cp -a "$file" "$BASE/musikplayer.$kind.bak-$STAMP"
    (umask 077; printf '%s\n' "$text" > "$file")
    chown --reference="$CONF/$kind" "$file"
    echo "geschrieben: $file"
  done
  echo "openHAB liest die Dateien von selbst ein. Widget und Seite: siehe README.md, Abschnitt openHAB."
}

MODE="${1:-}"
case "$MODE" in
  "") ;;
  openhab) openhab; exit 0 ;;
  alles) [ $# = 3 ] || fail "Aufruf: bash install.sh alles <Adresse der Anlage> <Name>" ;;
  *) fail "Unbekannt: $MODE" ;;
esac

say "Prüfen"
free -h
grep -q '^COMPOSE_FILE=' .env || fail "In .env steht kein COMPOSE_FILE."
docker network inspect docker_proxy >/dev/null 2>&1 || fail "Das Netz docker_proxy fehlt."
if ss -Hlnu 'sport = :6001 or sport = :6002' | grep -q . || ss -Hltn 'sport = :8098' | grep -q .; then
  docker ps --format '{{.Names}}' | grep -qx musik-player || fail "Port 8098, 6001 oder 6002 ist schon belegt."
fi

# Die erste Fassung stand als eigene Seite in Caddy. Das muss weg sein, bevor der Player ohne Passwort läuft.
if grep -qF "$OLD_BLOCK" "$CADDYFILE"; then
  say "Alten Block aus dem Caddyfile nehmen"
  cp -a "$CADDYFILE" "$CADDYFILE.bak-$STAMP"
  # An Ort und Stelle schreiben: Der Container sieht nur diese eine Datei (gleicher Inode).
  awk -v block="$OLD_BLOCK" '
    $0 == block { inside = 1; blank = 0; next }
    inside { if ($0 == "}") inside = 0; next }
    blank { print ""; blank = 0 }
    $0 == "" { blank = 1; next }
    { print }
    END { if (blank) print "" }
  ' "$CADDYFILE.bak-$STAMP" > "$CADDYFILE"
  diff "$CADDYFILE.bak-$STAMP" "$CADDYFILE" || true
  if ! docker compose exec -T caddy caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1; then
    cat "$CADDYFILE.bak-$STAMP" > "$CADDYFILE"
    fail "Caddy nimmt die Änderung nicht an. Das Caddyfile ist wieder wie vorher."
  fi
  docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile
fi

say "Dateien ablegen"
[ ! -d musik ] || mv musik "musik.bak-$STAMP"
mkdir musik
cp -a "$HERE"/{Dockerfile,.dockerignore,pyproject.toml,uv.lock,musicplayer} musik/
chown -R root:root musik
cp "$HERE/compose.musik.yaml" compose.musik.yaml
if ! grep -q '^COMPOSE_FILE=.*compose\.musik\.yaml' .env; then
  cp -a .env ".env.bak-$STAMP"
  # Vor einem schließenden Anführungszeichen einfügen, falls eins da ist.
  sed -i -E 's/^(COMPOSE_FILE=.*[^"'"'"'[:space:]])(["'"'"']?)[[:space:]]*$/\1:compose.musik.yaml\2/' .env
  if ! docker compose config --services 2>/dev/null | grep -qx musik-player; then
    cp -a ".env.bak-$STAMP" .env
    fail "Docker Compose nimmt das Modul nicht an. Die .env ist wieder wie vorher."
  fi
fi

say "Bauen (dauert ein paar Minuten)"
nice docker compose build musik-player
if [ "$MODE" = alles ]; then
  say "Anlage eintragen"
  docker compose run --rm --no-deps -T musik-player /app/.venv/bin/python -m musicplayer anlage "$2" "$3"
fi
say "Starten"
docker compose up -d --no-deps musik-player
state=""
for _ in $(seq 30); do
  if docker compose exec -T musik-player /app/.venv/bin/python -c \
    "import urllib.request as u; u.urlopen('http://127.0.0.1:8098/health', timeout=3)" 2>/dev/null; then
    state=ok
    break
  fi
  sleep 2
done
if [ -z "$state" ]; then
  docker compose logs --tail 20 musik-player
  fail "Der Player antwortet nicht."
fi

if [ "$MODE" = alles ]; then openhab; fi

say "Fertig"
for name in catscastlecloud.de home.catscastlecloud.de kalender.catscastlecloud.de trafficnetwork.link; do
  # Fragt Caddy direkt auf dem Server, ohne den Umweg über den Router.
  echo "$name antwortet mit $(curl -sS -m 10 -o /dev/null -w '%{http_code}' --resolve "$name:443:127.0.0.1" "https://$name/" 2>/dev/null || true)"
done
echo "Im Heimnetz: http://$ADDRESS/  Antwort: $(curl -sS -m 10 -o /dev/null -w '%{http_code}' "http://$ADDRESS/" || true)"
docker stats --no-stream --format '{{.Name}}  {{.MemUsage}}' musik-player
