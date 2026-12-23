#!/usr/bin/env bash
# shellcheck disable=SC1111  # deutsche Anführungszeichen „…“ sind Absicht
# Prüft deploy/install.sh in einem frischen Debian-Container: Installation, HTTPS über Caddy mit
# eigenem Zertifikat, Übernahme der Daten von einem zweiten Ægis („Mac“), Update mit gleichem Schlüssel,
# Deinstallation.
#
#   deploy/test-install.sh                                   # debian:trixie (wie Raspberry Pi OS)
#   deploy/test-install.sh debian:bookworm                   # älteres Raspberry Pi OS (Python 3.11)
#   deploy/test-install.sh ubuntu:24.04                      # Ubuntu (läuft ebenfalls auf dem Pi)
#   AEGIS_TEST_PLATFORM=linux/arm64 deploy/test-install.sh   # als ARM64 (braucht QEMU/binfmt)
set -euo pipefail

if [ "${1:-}" != "--innen" ]; then
  IMAGE="${1:-debian:trixie}"
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  ARGS=(--rm -v "$ROOT:/src:ro")
  [ -n "${AEGIS_TEST_PLATFORM:-}" ] && ARGS+=(--platform "$AEGIS_TEST_PLATFORM")
  # z. B. AEGIS_TEST_NETWORK=host, wenn der Container sonst keinen Namensdienst hat
  [ -n "${AEGIS_TEST_NETWORK:-}" ] && ARGS+=(--network "$AEGIS_TEST_NETWORK")
  # Firmen-Proxy mit eigenem Zertifikat: pip soll ihm vertrauen
  [ -n "${AEGIS_TEST_CA:-}" ] && ARGS+=(-v "$AEGIS_TEST_CA:/etc/aegis-test-ca.crt:ro" -e PIP_CERT=/etc/aegis-test-ca.crt)
  echo "Installer-Test in $IMAGE ${AEGIS_TEST_PLATFORM:-}"
  exec docker run "${ARGS[@]}" "$IMAGE" bash /src/deploy/test-install.sh --innen
fi

# --- ab hier im Container -------------------------------------------------------------------
pass=0
check() { echo "  ✓ $*"; pass=$((pass + 1)); }
fail() { echo "  ✗ $*" >&2; exit 1; }
# expect "Beschreibung" Befehl … – bricht ab, wenn der Befehl scheitert
expect() { local what="$1"; shift; if "$@"; then check "$what"; else fail "$what"; fi; }
mode_of() { stat -c '%a %U' "$1"; }
has() { grep -q -- "$2" "$1"; }
lacks() { ! grep -q -- "$2" "$1"; }
https_get() { curl -fsS --cacert /tmp/ca.crt "$@"; }
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends curl openssl procps >/dev/null
# shellcheck disable=SC1091  # gibt es erst im Container
echo "$(uname -m), $(. /etc/os-release && echo "$PRETTY_NAME")"

# Der Container hat kein systemd: Dienste startet der Test selbst – so, wie es die Units täten.
start_aegis() {
  cred="$(mktemp -d)" && chown aegis "$cred"
  install -m 600 -o aegis /etc/aegis/master.key "$cred/master.key"
  # Umgebung wie in der Unit: EnvironmentFile, MALLOC_ARENA_MAX, LoadCredential
  cd /opt/aegis/app  # WorkingDirectory der Unit
  # shellcheck disable=SC2046  # Wortaufteilung ist hier gewollt (eine Variable je Zeile)
  env $(grep -v '^#' /etc/aegis/aegis.env | xargs) MALLOC_ARENA_MAX=2 CREDENTIALS_DIRECTORY="$cred" \
    runuser -u aegis -- /opt/aegis/venv/bin/python -m aegis >/tmp/aegis.log 2>&1 &
  for _ in $(seq 1 120); do curl -fs http://127.0.0.1:8000/api/health >/dev/null && return 0; sleep 1; done
  cat /tmp/aegis.log; fail "Ægis startet nicht"
}
stop_aegis() { pkill -f "python -m aegis" || true; sleep 1; }

echo "1) Erstinstallation (HTTPS im eigenen Netz, ohne OCR)"
bash /src/deploy/install.sh --no-ocr > /tmp/install.log 2>&1 || { cat /tmp/install.log; fail "Installation"; }
UNIT=/etc/systemd/system/aegis.service
expect "Installer läuft durch" has /tmp/install.log "Ægis is installed"
expect "weist auf die Sicherung des Hauptschlüssels hin" has /tmp/install.log "New master key"
expect "Hauptschlüssel: nur root (600)" test "$(mode_of /etc/aegis/master.key)" = "600 root"
expect "Einstellungen: root, lesbar für aegis (640)" test "$(stat -c '%a %U %G' /etc/aegis/aegis.env)" = "640 root aegis"
expect "Datenverzeichnis: nur aegis (700)" test "$(mode_of /var/lib/aegis)" = "700 aegis"
expect "Programm gehört root" test "$(stat -c '%U' /opt/aegis/app)" = root
expect "Ægis lauscht nur lokal" has /etc/aegis/aegis.env "^AEGIS_HOST=127.0.0.1$"
expect "Cookies nur über HTTPS" has /etc/aegis/aegis.env "^AEGIS_SECURE_COOKIES=1$"
expect "setup code for the first account is set and printed" \
  grep -q "$(sed -n 's/^AEGIS_SETUP_CODE=//p' /etc/aegis/aegis.env | grep -E '^([A-Z2-9]{4}-){2}[A-Z2-9]{4}$')" /tmp/install.log
expect "systemd-Dienst bekommt den Schlüssel als Credential" has "$UNIT" "^LoadCredential=master.key:/etc/aegis/master.key$"
expect "systemd-Dienst startet die installierte Fassung" has "$UNIT" "^ExecStart=/opt/aegis/venv/bin/python -m aegis$"
expect "keine Platzhalter mehr in der Unit" lacks "$UNIT" "@"
expect "Programm ist vorübersetzt" test -n "$(find /opt/aegis/app -name '*.pyc' -print -quit)"
expect "Caddy: eigenes Zertifikat, Weiterleitung an Ægis" has /etc/caddy/Caddyfile "reverse_proxy 127.0.0.1:8000"

start_aegis
check "Ægis startet als Benutzer aegis mit dem Schlüssel als Credential"
expect "kein Schlüssel im Datenverzeichnis" test ! -e /var/lib/aegis/master.key
expect "Datenbank gehört aegis" test "$(stat -c '%U' /var/lib/aegis/aegis.db)" = aegis
expect "Datenbank ist verschlüsselt (kein Klartext)" lacks /var/lib/aegis/aegis.db "CREATE TABLE"
CODE="$(sed 's/\x1b\[[0-9;]*m//g' /tmp/install.log | sed -n 's/.*Transfer code: *\([A-Z0-9-]\{24\}\).*/\1/p')"
expect "Erstinstallation zeigt einen Übernahme-Code" test -n "$CODE"
expect "Übernahme-Code nur für aegis lesbar (600)" test "$(mode_of /var/lib/aegis/uebernahme.json)" = "600 aegis"
expect "Server meldet: wartet auf Daten" grep -Eq '"uebernahme_bereit": ?true' <(curl -fsS http://127.0.0.1:8000/api/server-info)

HOME=/var/lib/caddy XDG_DATA_HOME=/var/lib/caddy/.local/share caddy start --config /etc/caddy/Caddyfile >/tmp/caddy.log 2>&1
for _ in $(seq 1 30); do [ -s /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt ] && break; sleep 1; done
curl -fsS -D /tmp/h -o /tmp/ca.crt http://localhost/zertifikat || fail "Zertifikat nicht abrufbar"
expect "Stammzertifikat per HTTP unter /zertifikat" openssl x509 -in /tmp/ca.crt -noout
expect "… mit Medientyp für Handys (application/x-x509-ca-cert)" grep -qi "content-type: application/x-x509-ca-cert" /tmp/h
expect "alles andere leitet auf HTTPS um" \
  test "$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' http://localhost/chat)" = "308 https://localhost/chat"
https_get https://localhost/api/health > /tmp/health.json
expect "HTTPS mit dem eigenen Zertifikat" has /tmp/health.json '"ok"'
https_get https://localhost/manifest.webmanifest > /tmp/manifest.json
expect "App-Manifest über HTTPS" has /tmp/manifest.json '"standalone"'
https_get -D /tmp/h -o /dev/null https://localhost/sw.js
expect "Service Worker über HTTPS" grep -qi "service-worker-allowed: /" /tmp/h

# Die Mac-App nachstellen: zweites Ægis mit eigenem Schlüssel, Konto, Einstellungen und Wissen – dann Umzug über
# HTTPS. Dem eigenen Zertifikat des Pi vertraut die „Mac“-Seite nicht; der Umzug ist trotzdem Ende-zu-Ende verschlüsselt.
cat > /tmp/mac.py <<'PY'
import sys, tempfile
from pathlib import Path
from aegis import migration
from aegis.config import Config
from aegis.core import Core
from aegis.db import now
from aegis.rag.store import KnowledgeStore
from aegis.security import hash_password
core = Core(Config(data_dir=Path(tempfile.mkdtemp()) / "mac", background=False))
core.kb = KnowledgeStore(core)
core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
          ("ada@firma.example", "Ada Lorenz", hash_password("Pi-Test-Passwort-2026"), "admin", now()))
core.set("company_name", "Nordlicht vom Mac")
core.set("mistral_api_key", "sk-umzug-test")
kb = core.kb.create("Handbuch", "", ["admin"], 1)
core.kb.add_document(kb["id"], "urlaub.txt", "text/plain", "Urlaub: 30 Tage".encode(), 1)
result = migration.push(core, sys.argv[1], sys.argv[2])
print("zertifikat_geprueft=%s konten=%s wissen=%s" % (result["certificate_verified"], result["summary"]["users"],
                                                      result["summary"]["knowledge_bases"]))
PY
(cd /opt/aegis/app && PYTHONPATH=/opt/aegis/app /opt/aegis/venv/bin/python /tmp/mac.py https://localhost "$CODE") > /tmp/umzug.log 2>&1 \
  || { cat /tmp/umzug.log /tmp/aegis.log; fail "Umzug vom „Mac“"; }
expect "Umzug vom „Mac“ auf den Pi über HTTPS" has /tmp/umzug.log "konten=1 wissen=1"
expect "… auch ohne vertrautes Zertifikat (Ende-zu-Ende verschlüsselt)" has /tmp/umzug.log "zertifikat_geprueft=False"
curl -fsS http://127.0.0.1:8000/api/server-info > /tmp/info.json
expect "Pi übernimmt die Daten ohne Neustart" grep -q '"name": \?"Nordlicht vom Mac"' /tmp/info.json
expect "Übernahme-Code ist verbraucht" test ! -e /var/lib/aegis/uebernahme.json
expect "übernommene Wissensdatenbank gehört aegis und ist verschlüsselt" \
  test "$(stat -c '%U' /var/lib/aegis/kb/"$(ls /var/lib/aegis/kb)")" = aegis
expect "kein Klartext in den übernommenen Daten" bash -c '! grep -rq "sk-umzug-test\|Urlaub: 30" /var/lib/aegis'
code=$(curl -s --cacert /tmp/ca.crt -o /tmp/setup.json -w '%{http_code}' -c /tmp/cookies \
  -H 'Origin: https://localhost' -H 'Content-Type: application/json' \
  -d '{"email":"ada@firma.example","password":"Pi-Test-Passwort-2026"}' https://localhost/api/auth/login)
[ "$code" = 200 ] || { cat /tmp/setup.json; fail "Anmeldung über HTTPS: $code"; }
# shellcheck disable=SC2016  # $4 gehört awk
expect "Anmeldung mit dem Konto vom Mac über HTTPS, Sitzungs-Cookie nur für HTTPS" \
  awk -F'\t' 'NF >= 7 && $4 == "TRUE" {found = 1} END {exit !found}' /tmp/cookies
code=$(curl -s --cacert /tmp/ca.crt -o /dev/null -w '%{http_code}' \
  -H 'Origin: https://boese.example' -H 'Content-Type: application/json' -d '{}' https://localhost/api/auth/logout)
expect "fremder Ursprung wird auch hinter dem Proxy abgelehnt" test "$code" = 403
KEY_BEFORE="$(cat /etc/aegis/master.key)"
stop_aegis

echo "2) Update (erneut ausführen)"
bash /src/deploy/install.sh > /tmp/update.log 2>&1 || { cat /tmp/update.log; fail "Update"; }
expect "Hauptschlüssel bleibt gleich" test "$(cat /etc/aegis/master.key)" = "$KEY_BEFORE"
expect "kein neuer Schlüssel angelegt" lacks /tmp/update.log "New master key"
expect "no transfer code on an update" lacks /tmp/update.log "Transfer code:"
expect "frühere HTTPS-Wahl bleibt erhalten" has /etc/aegis/install.conf "^MODE=lokal$"
expect "„ohne OCR“ bleibt erhalten" has /etc/aegis/install.conf "^OCR=0$"
start_aegis
curl -fsS http://127.0.0.1:8000/api/auth/status > /tmp/status.json
expect "Daten sind nach dem Update noch da" grep -Eq '"setup_required": ?false' /tmp/status.json
(cd /opt/aegis/app && runuser -u aegis -- env AEGIS_DATA_DIR=/var/lib/aegis /opt/aegis/venv/bin/python -m aegis.migration code --ersetzen) >/dev/null
expect "neuer Code zum Ersetzen vorhandener Daten" grep -Eq '"uebernahme_bereit": ?true' <(curl -fsS http://127.0.0.1:8000/api/server-info)
stop_aegis

echo "3) Deinstallation"
bash /src/deploy/install.sh --uninstall > /tmp/remove.log 2>&1 || { cat /tmp/remove.log; fail "Deinstallation"; }
expect "Programm entfernt" test ! -e /opt/aegis
expect "Dienst entfernt" test ! -e "$UNIT"
expect "Daten bleiben" test -s /var/lib/aegis/aegis.db
expect "Schlüssel bleibt" test -s /etc/aegis/master.key

echo "4) 32-Bit-Systeme werden mit Hinweis abgelehnt"
mkdir -p /tmp/fake && printf '#!/bin/sh\necho armv7l\n' > /tmp/fake/uname && chmod +x /tmp/fake/uname
PATH=/tmp/fake:$PATH bash /src/deploy/install.sh > /tmp/arm32.log 2>&1 && fail "32 Bit wurde nicht abgelehnt"
expect "klare Meldung für 32 Bit" has /tmp/arm32.log "64-bit operating system"

echo "$pass Prüfungen bestanden."
