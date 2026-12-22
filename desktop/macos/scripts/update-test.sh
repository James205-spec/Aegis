#!/usr/bin/env bash
# shellcheck disable=SC2015,SC1111  # „ok || fail“ ist gewollt (beide scheitern nie), deutsche Anführungszeichen ebenso
# Ende-zu-Ende-Test des Updaters gegen eine nachgestellte GitHub-API (privates Repository mit Token):
#   1. Eine Kopie der gebauten App findet die neuere Version, zeigt sie an, lädt sie, prüft die
#      Prüfsumme, tauscht sich selbst aus und startet als neue Version neu.
#   2. Ein Paket mit falscher Prüfsumme wird abgelehnt, die installierte App bleibt unverändert.
#   desktop/macos/scripts/update-test.sh [Pfad/zu/Ægis.app] [Ordner für Bildschirmfotos]
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
SOURCE_APP="${1:-$ROOT/dist/mac/Ægis.app}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/aegis-update.XXXXXX")"
SHOTS="${2:-$WORK/shots-out}"
PLIST=/usr/libexec/PlistBuddy
OLD="$($PLIST -c 'Print :CFBundleShortVersionString' "$SOURCE_APP/Contents/Info.plist")"
IFS=. read -r MAJOR MINOR PATCH <<<"$OLD"
NEW="$MAJOR.$MINOR.$((PATCH + 1))"
TOKEN="github_pat_test_$(openssl rand -hex 12)"
FAILED=0
PIDS=()
ok() { printf '  ✓ %s\n' "$*"; }
fail() { printf '  ✗ %s\n' "$*"; FAILED=1; }
cleanup() {
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
  pkill -f "$WORK/Programme" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT
mkdir -p "$SHOTS"

echo "▸ Version $NEW als Update bauen (aus $OLD)"
mkdir -p "$WORK/release" "$WORK/neu"
ditto "$SOURCE_APP" "$WORK/neu/Ægis.app"
$PLIST -c "Set :CFBundleShortVersionString $NEW" "$WORK/neu/Ægis.app/Contents/Info.plist"
codesign --force --sign - --timestamp=none --identifier de.aegis.desktop "$WORK/neu/Ægis.app" 2>/dev/null
(cd "$WORK/neu" && ditto -c -k --sequesterRsrc --keepParent "Ægis.app" "$WORK/release/Aegis-macOS-arm64.zip")
ok "Paket $(du -h "$WORK/release/Aegis-macOS-arm64.zip" | cut -f1)"

start_mock() {  # $1 = Name, weitere Argumente an den Server
  local name="$1"; shift
  /usr/bin/python3 -I "$HERE/mock_github.py" --zip "$WORK/release/Aegis-macOS-arm64.zip" --version "$NEW" \
    --token "$TOKEN" --port-file "$WORK/$name-port.json" --log "$WORK/$name-log.jsonl" "$@" &
  PIDS+=($!)
  for _ in $(seq 1 50); do [ -f "$WORK/$name-port.json" ] && break; sleep 0.1; done
  MOCK_PORT="$(/usr/bin/python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['port'])" "$WORK/$name-port.json")"
}

install_copy() {  # $1 = Name → $WORK/Programme-$1/Ægis.app mit eigenem Datenordner und Token
  mkdir -p "$WORK/Programme-$1" "$WORK/home-$1"
  ditto "$SOURCE_APP" "$WORK/Programme-$1/Ægis.app"
  printf '%s\n' "$TOKEN" > "$WORK/home-$1/github-token"
  chmod 600 "$WORK/home-$1/github-token"
}

wait_file() { for _ in $(seq 1 "$2"); do [ -f "$1" ] && return 0; sleep 0.5; done; return 1; }

echo "▸ Update wird gefunden, geladen, geprüft und installiert"
start_mock ok
install_copy ok
"$WORK/Programme-ok/Ægis.app/Contents/MacOS/Aegis" --home "$WORK/home-ok" --snapshot-dir "$WORK/shots-ok" \
  --update-api "http://127.0.0.1:$MOCK_PORT" --update-check-delay 2 --auto-update >"$WORK/ok.out" 2>&1 &
OLD_PID=$!
if wait_file "$WORK/shots-ok/ready-$NEW.json" 240; then
  ok "neue Version $NEW läuft"
else
  fail "neue Version ist nicht gestartet"
  tail -20 "$WORK/home-ok/logs/app.log" || true
fi
installed="$($PLIST -c 'Print :CFBundleShortVersionString' "$WORK/Programme-ok/Ægis.app/Contents/Info.plist")"
[ "$installed" = "$NEW" ] && ok "installierte App hat Version $installed" || fail "installierte Version: $installed"
kill -0 "$OLD_PID" 2>/dev/null && fail "alte App läuft noch" || ok "alte App wurde beendet"
[ ! -e "$WORK/Programme-ok/Ægis.app.alt" ] && ok "keine Reste der alten App" || fail "Reste der alten App"
codesign --verify --deep --strict "$WORK/Programme-ok/Ægis.app" 2>/dev/null && ok "Signatur der neuen App intakt" || fail "Signatur kaputt"
grep -q "\"path\": \"/repos/jamiefrenzel05-spec/Aegis/releases/latest\", \"host\": [^,]*, \"status\": 200, \"auth\": \"Bearer $TOKEN\"" "$WORK/ok-log.jsonl" \
  && ok "Versionsabfrage mit Token" || fail "Versionsabfrage ohne Token"
grep -q '"path": "/signiert/Aegis-macOS-arm64.zip?sig=x", "host": "localhost:[0-9]*", "status": 200, "auth": null' "$WORK/ok-log.jsonl" \
  && ok "Download nach Umleitung ohne Token (Token bleibt bei GitHub)" || fail "Token wurde an den Download-Host geschickt"
NEW_PID="$(/usr/bin/python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['appPid'])" "$WORK/shots-ok/ready-$NEW.json" 2>/dev/null || true)"
NEW_BACKEND="$(/usr/bin/python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['backendPid'])" "$WORK/shots-ok/ready-$NEW.json" 2>/dev/null || true)"
for shot in update-verfuegbar-"$OLD" update-laedt-"$OLD" fenster-"$NEW"; do
  [ -f "$WORK/shots-ok/$shot.png" ] && cp "$WORK/shots-ok/$shot.png" "$SHOTS/$shot.png"
done
[ -f "$SHOTS/update-verfuegbar-$OLD.png" ] && ok "Bildschirmfoto des Update-Dialogs" || fail "kein Bildschirmfoto des Update-Dialogs"
if [ -n "$NEW_PID" ]; then
  kill -TERM "$NEW_PID"
  for _ in $(seq 1 100); do kill -0 "$NEW_BACKEND" 2>/dev/null || break; sleep 0.1; done
  kill -0 "$NEW_BACKEND" 2>/dev/null && fail "Backend der neuen Version läuft weiter" || ok "neue Version beendet sich sauber"
fi

echo "▸ Falsche Prüfsumme wird abgelehnt"
start_mock bad --bad-digest
install_copy bad
"$WORK/Programme-bad/Ægis.app/Contents/MacOS/Aegis" --home "$WORK/home-bad" --snapshot-dir "$WORK/shots-bad" \
  --update-api "http://127.0.0.1:$MOCK_PORT" --update-check-delay 2 --auto-update >"$WORK/bad.out" 2>&1 &
BAD_PID=$!
for _ in $(seq 1 120); do grep -q "Update fehlgeschlagen" "$WORK/home-bad/logs/app.log" 2>/dev/null && break; sleep 0.5; done
grep -qE "Prüfsumme|checksum" "$WORK/home-bad/logs/app.log" && ok "Update wegen Prüfsumme verworfen" || fail "falsches Paket nicht erkannt"
sleep 2
[ -f "$WORK/shots-bad/update-info-$OLD.png" ] && cp "$WORK/shots-bad/update-info-$OLD.png" "$SHOTS/update-pruefsumme-falsch.png"
installed="$($PLIST -c 'Print :CFBundleShortVersionString' "$WORK/Programme-bad/Ægis.app/Contents/Info.plist")"
[ "$installed" = "$OLD" ] && ok "installierte App bleibt bei $OLD" || fail "App wurde trotzdem ersetzt ($installed)"
kill -0 "$BAD_PID" 2>/dev/null && ok "App läuft weiter" || fail "App hat sich beendet"
kill -TERM "$BAD_PID" 2>/dev/null || true
sleep 2

[ "$FAILED" = 0 ] && echo "✓ Updater: alle Prüfungen bestanden" || { echo "✗ Updater: Prüfungen fehlgeschlagen"; exit 1; }
