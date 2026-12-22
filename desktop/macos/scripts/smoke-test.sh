#!/usr/bin/env bash
# shellcheck disable=SC2015,SC1111  # „ok || fail“ ist gewollt (beide scheitern nie), deutsche Anführungszeichen ebenso
# Startet die gebaute Mac-App mit eigenem Datenordner und prüft, was versprochen ist:
#   * die Oberfläche lädt (Bildschirmfoto),
#   * das Backend lauscht nur auf 127.0.0.1 und nur mit Zugangsschlüssel,
#   * die Datenbank ist verschlüsselt,
#   * Beenden der App beendet das Backend – auch wenn die App abstürzt.
#   desktop/macos/scripts/smoke-test.sh [Pfad/zu/Ægis.app] [Ordner für Bildschirmfotos]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
APP="${1:-$ROOT/dist/mac/Ægis.app}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/aegis-smoke.XXXXXX")"
SHOTS="${2:-$WORK/shots}"
VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")"
BIN="$APP/Contents/MacOS/Aegis"
FAILED=0
ok() { printf '  ✓ %s\n' "$*"; }
fail() { printf '  ✗ %s\n' "$*"; FAILED=1; }
field() { /usr/bin/python3 -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$1" "$2"; }

launch() {  # $1 = Unterordner
  "$BIN" --home "$WORK/$1" --snapshot-dir "$WORK/$1-shots" --update-api http://127.0.0.1:9 --update-check-delay 3600 \
    >"$WORK/$1.out" 2>&1 &
  local ready="$WORK/$1-shots/ready-$VERSION.json"
  for _ in $(seq 1 120); do [ -f "$ready" ] && break; sleep 0.5; done
  [ -f "$ready" ] || { echo "App ist nicht bereit geworden:"; cat "$WORK/$1.out"; tail -20 "$WORK/$1/logs/backend.log" 2>/dev/null; exit 1; }
  READY="$ready"
}

gone_within() {  # $1 = PID, $2 = Sekunden
  for _ in $(seq 1 $(( $2 * 10 ))); do kill -0 "$1" 2>/dev/null || return 0; sleep 0.1; done
  return 1
}

echo "▸ Ægis $VERSION starten"
launch eins
PORT="$(field "$READY" port)"; TOKEN="$(field "$READY" token)"
APP_PID="$(field "$READY" appPid)"; BACKEND_PID="$(field "$READY" backendPid)"
mkdir -p "$SHOTS" && cp "$WORK/eins-shots/fenster-$VERSION.png" "$SHOTS/mac-app-start.png"
ok "Oberfläche geladen (Port $PORT), Bildschirmfoto $SHOTS/mac-app-start.png"

echo "▸ Zugang nur aus der App"
code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/health")"
[ "$code" = 403 ] && ok "ohne Zugangsschlüssel: 403" || fail "ohne Zugangsschlüssel: $code"
code="$(curl -s -o /dev/null -w '%{http_code}' -H "X-Aegis-Desktop: falsch-falsch-falsch-falsch-falsch-falsch" "http://127.0.0.1:$PORT/api/health")"
[ "$code" = 403 ] && ok "falscher Zugangsschlüssel: 403" || fail "falscher Zugangsschlüssel: $code"
code="$(curl -s -o /dev/null -w '%{http_code}' -H "X-Aegis-Desktop: $TOKEN" -H "Host: angreifer.example:$PORT" "http://127.0.0.1:$PORT/api/health")"
[ "$code" = 403 ] && ok "fremder Hostname (DNS-Rebinding): 403" || fail "fremder Hostname: $code"
grep -q '"ok"' <<<"$(curl -fs -H "X-Aegis-Desktop: $TOKEN" "http://127.0.0.1:$PORT/api/health")" && ok "mit Zugangsschlüssel: 200" || fail "mit Zugangsschlüssel"
grep -q '<title>Ægis</title>' <<<"$(curl -fs -b "aegis_desktop=$TOKEN" "http://127.0.0.1:$PORT/")" && ok "Cookie der App öffnet die Oberfläche" || fail "Cookie"

echo "▸ Kein offener Port nach außen"
listen="$(lsof -nP -iTCP -sTCP:LISTEN -a -p "$BACKEND_PID" | awk 'NR>1 {print $9}')"
[ "$listen" = "127.0.0.1:$PORT" ] && ok "Backend lauscht nur auf $listen" || fail "Backend lauscht auf: $listen"
app_listen="$(lsof -nP -iTCP -sTCP:LISTEN -a -p "$APP_PID" | awk 'NR>1 {print $9}' || true)"
[ -z "$app_listen" ] && ok "die App selbst öffnet keinen Port" || fail "App lauscht auf: $app_listen"
lan_ip="$(ipconfig getifaddr en0 2>/dev/null || true)"
if [ -n "$lan_ip" ]; then
  code="$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://$lan_ip:$PORT/api/health" || true)"
  [ "$code" = 000 ] && ok "über die Netzwerkadresse $lan_ip nicht erreichbar" || fail "über $lan_ip erreichbar ($code)"
fi

echo "▸ Verschlüsselung"
header="$(head -c 15 "$WORK/eins/data/aegis.db")"
[ "$header" != "SQLite format 3" ] && ok "aegis.db ist verschlüsselt (kein SQLite-Klartext-Kopf)" || fail "aegis.db ist unverschlüsselt"
perms="$(stat -f '%Lp' "$WORK/eins/data/master.key")"
[ "$perms" = 600 ] && ok "Hauptschlüssel nur für den Benutzer lesbar (600)" || fail "Hauptschlüssel-Rechte $perms"
perms="$(stat -f '%Lp' "$WORK/eins/data")"
[ "$perms" = 700 ] && ok "Datenordner nur für den Benutzer (700)" || fail "Datenordner-Rechte $perms"

echo "▸ Zweiter Start mit denselben Daten wird abgelehnt"
second="$("$APP/Contents/Resources/python/bin/python3" -I -B -c "
import os, sys
os.environ.update(AEGIS_DATA_DIR=sys.argv[1], AEGIS_DESKTOP_TOKEN='x'*40)
from aegis import desktop
sys.exit(desktop.main())" "$WORK/eins/data" >/dev/null 2>&1; echo $?)"
[ "$second" = 3 ] && ok "zweites Backend endet mit „läuft bereits“" || fail "zweites Backend: Code $second"

echo "▸ App beenden"
kill -TERM "$APP_PID"
gone_within "$BACKEND_PID" 10 && ok "Backend beendet" || fail "Backend läuft weiter"
gone_within "$APP_PID" 10 && ok "App beendet" || { fail "App hängt beim Beenden"; kill -9 "$APP_PID" 2>/dev/null || true; }
grep -q "Application shutdown complete" "$WORK/eins/logs/backend.log" && ok "Datenbanken sauber geschlossen" || fail "kein sauberes Herunterfahren"

echo "▸ Absturz der App"
launch zwei
APP_PID="$(field "$READY" appPid)"; BACKEND_PID="$(field "$READY" backendPid)"
kill -KILL "$APP_PID"
gone_within "$BACKEND_PID" 10 && ok "Backend beendet sich selbst, wenn die App abstürzt" || { fail "verwaistes Backend"; kill -9 "$BACKEND_PID" 2>/dev/null || true; }

rm -rf "$WORK"
[ "$FAILED" = 0 ] && echo "✓ Mac-App: alle Prüfungen bestanden" || { echo "✗ Mac-App: Prüfungen fehlgeschlagen"; exit 1; }
