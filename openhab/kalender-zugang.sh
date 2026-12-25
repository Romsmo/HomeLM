#!/bin/bash
# Gibt openHAB Zugriff auf den Familienkalender in Nextcloud, ohne dass jemand ein Passwort tippt:
# Das Skript zeigt einen Link, du bestätigst ihn in Nextcloud ("Login Flow v2"), und Nextcloud
# schickt ein eigenes App-Passwort. Es landet nur in der Zugangsdatei von openHAB.
#
# Aufruf auf dem Server (läuft im openHAB-Container):
#   docker exec -i -u openhab docker-openhab-1 bash -s -- https://catscastlecloud.de Familie < kalender-zugang.sh
set -euo pipefail

NC="${1:?Adresse der Nextcloud fehlt}"
NC="${NC%/}"
KALENDER="${2:-Familie}"
ORDNER="${OPENHAB_USERDATA:-/openhab/userdata}/familienkalender"
NAME="Familienkalender (openHAB)"

feld() { # Wert eines Textfeldes aus einfachem JSON
  sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" | sed 's#\\/#/#g'
}

start=$(curl -fsS -m 20 -A "$NAME" -X POST "$NC/index.php/login/v2")
token=$(feld token <<<"$start")
abfrage=$(feld endpoint <<<"$start")
link=$(feld login <<<"$start")
[ -n "$token" ] && [ -n "$abfrage" ] && [ -n "$link" ] || { echo "Nextcloud antwortet nicht wie erwartet."; exit 1; }
echo "Bitte diesen Link öffnen und „Zugriff gewähren“ wählen (20 Minuten gültig):"
echo "$link"

antwort=""
for _ in $(seq 400); do
  # 404 heißt: noch nicht bestätigt
  if antwort=$(printf 'data = "token=%s"\n' "$token" | curl -fsS -m 20 -K - "$abfrage" 2>/dev/null); then break; fi
  antwort=""
  sleep 3
done
[ -n "$antwort" ] || { echo "Nicht bestätigt, nichts geändert."; exit 1; }
login=$(feld loginName <<<"$antwort")
passwort=$(feld appPassword <<<"$antwort")

# Der Kalenderpfad braucht die Benutzer-ID, der Anmeldename kann auch eine E-Mail-Adresse sein.
nutzer=$(printf 'user = "%s:%s"\n' "$login" "$passwort" |
  curl -fsS -m 20 -K - -H 'OCS-APIRequest: true' "$NC/ocs/v2.php/cloud/user?format=json" | feld id)
[ -n "$nutzer" ] || { echo "Die Benutzerdaten ließen sich nicht lesen, nichts geändert."; exit 1; }

umask 077
mkdir -p "$ORDNER"
printf 'url=%s\nlogin=%s\nnutzer=%s\npasswort=%s\nkalender=%s\n' \
  "$NC" "$login" "$nutzer" "$passwort" "$KALENDER" >"$ORDNER/zugang.properties.neu"
mv "$ORDNER/zugang.properties.neu" "$ORDNER/zugang.properties"
echo "Fertig: openHAB hat Zugriff auf den Kalender „$KALENDER“ von $nutzer."
