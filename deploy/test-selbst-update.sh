#!/usr/bin/env bash
# shellcheck disable=SC1111  # deutsche Anführungszeichen „…“ sind Absicht
# Prüft das Selbst-Update wie auf dem Pi: Container mit echtem systemd, „GitHub“ als lokales Repo, flacher Klon
# eines normalen Benutzers (wie /mnt/ssd/aegis mit Deploy-Key), echte Installation mit deploy/install.sh. Dann:
# neue Version erkennen und installieren (über den Timer-Dienst und über „Jetzt suchen“ aus Ægis), eine kaputte
# Version zurückrollen, pausieren – die Daten bleiben dabei erhalten.
#
#   deploy/test-selbst-update.sh                        # ubuntu:24.04
#   deploy/test-selbst-update.sh debian:trixie          # wie Raspberry Pi OS
#   AEGIS_TEST_PLATFORM=linux/arm64 deploy/test-selbst-update.sh   # als ARM64 (braucht QEMU/binfmt)
set -euo pipefail

if [ "${1:-}" != "--innen" ]; then
  IMAGE="${1:-ubuntu:24.04}"
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  TAG="aegis-systemd-test:$(printf '%s' "$IMAGE" | tr -c 'a-zA-Z0-9.' '-')"
  PLATFORM=()
  [ -n "${AEGIS_TEST_PLATFORM:-}" ] && PLATFORM=(--platform "$AEGIS_TEST_PLATFORM")
  NET=()
  [ -n "${AEGIS_TEST_NETWORK:-}" ] && NET=(--network "$AEGIS_TEST_NETWORK")
  echo "Selbst-Update-Test in $IMAGE (mit systemd)"
  docker build -q "${PLATFORM[@]}" "${NET[@]}" -t "$TAG" - >/dev/null <<EOF
FROM $IMAGE
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends systemd systemd-sysv dbus git python3 \
      python3-venv ca-certificates ffmpeg curl procps >/dev/null && rm -rf /var/lib/apt/lists/*
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
EOF
  NAME="aegis-selbst-update-$$"
  ARGS=(-d --name "$NAME" --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock
        -v "$ROOT:/src:ro")
  [ -n "${AEGIS_TEST_CA:-}" ] && ARGS+=(-v "$AEGIS_TEST_CA:/etc/aegis-test-ca.crt:ro")
  docker run "${ARGS[@]}" "${PLATFORM[@]}" "${NET[@]}" "$TAG" >/dev/null
  trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
  for _ in $(seq 1 30); do
    state="$(docker exec "$NAME" systemctl is-system-running 2>/dev/null || true)"
    case "$state" in running|degraded) break ;; esac
    sleep 1
  done
  docker exec "$NAME" bash /src/deploy/test-selbst-update.sh --innen
  exit $?
fi

# --- ab hier im Container (systemd läuft) ---------------------------------------------------------------------------
pass=0
check() { echo "  ✓ $*"; pass=$((pass + 1)); }
fail() { echo "  ✗ $*" >&2; journalctl -u aegis-update -n 60 --no-pager >&2 || true; exit 1; }
expect() { local what="$1"; shift; if "$@"; then check "$what"; else fail "$what"; fi; }
PORT=8765
STATUS=/var/lib/aegis/selbst-update/status.json
zustand() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("zustand", ""))' "$STATUS" 2>/dev/null || true; }
feld() { python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); exec("for k in sys.argv[2].split(\".\"): d = d[k]"); print(d)' "$STATUS" "$1"; }
running_version() { curl -fsS "http://127.0.0.1:$PORT/api/health" | python3 -c 'import json, sys; print(json.load(sys.stdin)["version"])'; }
# Wartet, bis das Update den gewünschten Zustand meldet (der Pfad-/Timer-Dienst läuft im Hintergrund)
wait_for() {
  for _ in $(seq 1 240); do
    if [ "$(zustand)" = "$1" ] && ! systemctl is-active --quiet aegis-update.service; then return 0; fi
    sleep 1
  done
  echo "Zustand: $(zustand)" >&2; cat "$STATUS" >&2 || true; return 1
}
as_pi() { runuser -u pi -- env HOME=/home/pi "$@"; }
gitc() {
  git -c user.name=Robin -c user.email=robin@example.org -C /home/pi/arbeit "$@"
}
release() {  # release <version> [syntaxfehler|absturz]
  as_pi git -C /home/pi/arbeit checkout -q "$ORIG" -- aegis/__main__.py aegis/config.py
  as_pi sed -i "s/^__version__ = .*/__version__ = \"$1\"/" /home/pi/arbeit/aegis/__init__.py
  case "${2:-}" in
    # lässt sich nicht übersetzen: install.sh bricht vor dem Tausch ab
    syntaxfehler) as_pi sed -i '1i raise SystemExit("absichtlich kaputt")' /home/pi/arbeit/aegis/__main__.py ;;
    # startet nicht: fällt erst nach dem Tausch und Neustart auf
    absturz) as_pi bash -c 'printf "\nraise RuntimeError(\"absichtlich kaputt\")\n" >> /home/pi/arbeit/aegis/config.py' ;;
  esac
  # eine Stunde alt: sonst wartet das Update die Abkühlzeit für frische Commits ab
  as_pi env GIT_COMMITTER_DATE="@$(( $(date +%s) - 3600 )) +0000" GIT_AUTHOR_DATE="@$(( $(date +%s) - 3600 )) +0000" \
    git -c user.name=Robin -c user.email=robin@example.org -C /home/pi/arbeit commit -q -am "Version $1"
  as_pi git -C /home/pi/arbeit push -q origin main
}
api() { curl -fsS -b /tmp/cookies -c /tmp/cookies -H 'Content-Type: application/json' "$@"; }

[ -f /etc/aegis-test-ca.crt ] && export PIP_CERT=/etc/aegis-test-ca.crt
echo "$(uname -m), $(. /etc/os-release && echo "$PRETTY_NAME"), systemd $(systemctl --version | head -n 1 | cut -d' ' -f2)"

echo "1) „GitHub“ und der Klon auf dem Pi"
useradd -m -s /bin/bash pi
mkdir -p /srv/github /tmp/stand
git config --global --add safe.directory /src
# Aktueller Stand des Arbeitsverzeichnisses (auch noch nicht eingecheckte Dateien)
(cd /src && git ls-files -co --exclude-standard -z | xargs -0 -I{} sh -c '[ -e "{}" ] && printf "%s\0" "{}"' \
  | tar --null -cf - -T -) | tar -xf - -C /tmp/stand
git init -q --bare -b main /srv/github/aegis.git
chown -R pi:pi /srv/github /tmp/stand
as_pi git -C /tmp/stand init -q -b main
as_pi git -C /tmp/stand add -A
as_pi git -c user.name=Robin -c user.email=robin@example.org -C /tmp/stand commit -q -m "Ausgangsstand" \
  --date="@$(( $(date +%s) - 7200 ))"
as_pi git -C /tmp/stand push -q /srv/github/aegis.git main
as_pi git clone -q --depth=1 file:///srv/github/aegis.git /home/pi/aegis      # wie /mnt/ssd/aegis
as_pi git clone -q file:///srv/github/aegis.git /home/pi/arbeit               # hier entstehen neue Versionen
ORIG="$(as_pi git -C /home/pi/arbeit rev-parse HEAD)"
expect "flacher Klon gehört dem Benutzer pi" test "$(stat -c %U /home/pi/aegis/.git)" = pi
START_VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' /home/pi/aegis/aegis/__init__.py)"

echo "2) Installation mit systemd"
bash /home/pi/aegis/deploy/install.sh --http-only --no-ocr --port "$PORT" > /tmp/install.log 2>&1 \
  || { cat /tmp/install.log; fail "Installation"; }
expect "Ægis läuft als Dienst" systemctl is-active --quiet aegis.service
expect "Update-Timer ist aktiv" systemctl is-active --quiet aegis-update.timer
expect "Update-Pfad („Jetzt suchen“) ist aktiv" systemctl is-active --quiet aegis-update.path
expect "Timer startet auch nach einem Neustart" test "$(systemctl is-enabled aegis-update.timer)" = enabled
expect "Installer nennt die automatischen Updates" grep -q "Updates:     automatic" /tmp/install.log
expect "update.conf zeigt auf den Klon" grep -q "^SRC=/home/pi/aegis$" /etc/aegis/update.conf
expect "Port wird für spätere Updates gemerkt" grep -q "^PORT=$PORT$" /etc/aegis/install.conf
expect "nächste Prüfung ist geplant" test -n "$(systemctl show -p NextElapseUSecRealtime --value aegis-update.timer)"
expect "Status-Ordner gehört dem Dienstkonto" test "$(stat -c '%U %a' /var/lib/aegis/selbst-update)" = "aegis 750"
expect "läuft mit $START_VERSION" test "$(running_version)" = "$START_VERSION"
api -X POST "http://127.0.0.1:$PORT/api/auth/setup" -o /dev/null \
  -d '{"name":"Robin","email":"robin@firma.example","password":"Selbst-Update-2026"}' || fail "Konto anlegen"
check "Administrator angelegt"

echo "3) Nichts Neues"
systemctl start aegis-update.service
expect "meldet „aktuell“" test "$(zustand)" = aktuell
expect "Status für Ægis lesbar (640, aegis)" test "$(stat -c '%U %a' "$STATUS")" = "aegis 640"
api "http://127.0.0.1:$PORT/api/server-update" > /tmp/ui.json
expect "Ægis zeigt den Stand in den Einstellungen" grep -q '"zustand": *"aktuell"' /tmp/ui.json

echo "4) Neue Version – angestoßen über „Jetzt nach Updates suchen“ in Ægis"
release 9.0.0
BYTES_BEFORE="$(du -sb /home/pi/aegis/.git | cut -f1)"
api -X POST "http://127.0.0.1:$PORT/api/server-update/pruefen" -o /dev/null || fail "Prüfung anfordern"
expect "Update läuft durch" wait_for aktualisiert
expect "neue Version läuft" test "$(running_version)" = 9.0.0
expect "Klon steht auf dem neuen Stand" test "$(as_pi git -C /home/pi/aegis log -1 --format=%s)" = "Version 9.0.0"
expect "Klon bleibt flach (nur Neues geladen)" test "$(as_pi git -C /home/pi/aegis rev-parse --is-shallow-repository)" = true
check "Klon wuchs nur um $(( ($(du -sb /home/pi/aegis/.git | cut -f1) - BYTES_BEFORE) / 1024 )) KB"
expect "alte Fassung liegt als app.alt bereit" grep -q "__version__ = \"$START_VERSION\"" /opt/aegis/app.alt/aegis/__init__.py
expect "Datenbanken vor dem Neustart gesichert" test -s /var/lib/aegis-update/sicherung/daten/aegis.db
expect "Sicherung nur für root" test "$(stat -c '%U %a' /var/lib/aegis-update)" = "root 700"
expect "Pakete wurden nicht neu geladen" journalctl -u aegis-update --no-pager -q -g "Python packages unchanged"
expect "Verlauf: $START_VERSION → 9.0.0" grep -q "$START_VERSION → 9.0.0" "$STATUS"
for _ in $(seq 1 45); do [ -s /var/lib/aegis/selbst-update/gemeldet ] && break; sleep 1; done
api "http://127.0.0.1:$PORT/api/notifications" > /tmp/n.json
expect "Administrator bekommt eine Mitteilung" grep -q "automatisch auf Version 9.0.0 aktualisiert" /tmp/n.json
api "http://127.0.0.1:$PORT/api/me" > /tmp/me.json || cat /tmp/me.json
expect "Anmeldung und Daten überstehen das Update" grep -q "robin@firma.example" /tmp/me.json

echo "5) Kaputte Versionen – über den Timer-Dienst"
release 9.0.1 syntaxfehler
systemctl start aegis-update.service || true
expect "Version mit Syntaxfehler wird abgelehnt" test "$(zustand)" = zurueckgerollt
expect "… Ægis lief dabei ununterbrochen weiter" test "$(running_version)" = 9.0.0
grep -q "SyntaxError" "$STATUS" && check "… Grund steht im Status (SyntaxError)" || fail "Grund fehlt"
release 9.0.2 absturz
DB_BEFORE="$(sha256sum /var/lib/aegis/aegis.db | cut -d' ' -f1)"
systemctl start aegis-update.service || true
expect "abstürzende Version wird zurückgenommen" test "$(zustand)" = zurueckgerollt
expect "bisherige Version läuft weiter" test "$(running_version)" = 9.0.0
expect "Dienst läuft" systemctl is-active --quiet aegis.service
expect "Fehler steht im Status" grep -q '"version": *"9.0.2"' "$STATUS"
expect "Protokoll der abgestürzten Version im Status" grep -q "absichtlich kaputt" "$STATUS"
expect "Programm aus app.alt zurückgeholt" test -d /opt/aegis/app.fehlerhaft
# Verglichen mit der Sicherung, die install.sh bei gestopptem Dienst anlegte: Der Stand vorher (DB_BEFORE) kann noch Daten
# im Schreibprotokoll (-wal) haben oder die laufende Fassung schreibt gerade eine Mitteilung – dann wich er zufällig ab
DB_SAVED="$(sha256sum /var/lib/aegis-update/sicherung/daten/aegis.db | cut -d' ' -f1)"
expect "Datenbank unverändert bzw. aus der Sicherung" test "$(sha256sum /var/lib/aegis/aegis.db | cut -d' ' -f1)" = "$DB_BEFORE" -o "$(sha256sum /var/lib/aegis/aegis.db | cut -d' ' -f1)" = "$DB_SAVED"
expect "Klon zurück auf dem guten Stand" test "$(as_pi git -C /home/pi/aegis log -1 --format=%s)" = "Version 9.0.0"
systemctl start aegis-update.service || true
expect "kaputte Version wird nicht erneut versucht" test "$(zustand)" = zurueckgerollt
expect "… und nicht erneut installiert" test "$(journalctl -u aegis-update --no-pager -q -g 'wird auf 9.0.2 aktualisiert' | wc -l)" = 1
for _ in $(seq 1 45); do grep -q zurueckgerollt /var/lib/aegis/selbst-update/gemeldet 2>/dev/null && break; sleep 1; done
api "http://127.0.0.1:$PORT/api/notifications" > /tmp/n.json
expect "Mitteilung über das gescheiterte Update" grep -q "9.0.2 ist gescheitert" /tmp/n.json

echo "6) Pausieren in Ægis, reparierte Version"
api -X POST "http://127.0.0.1:$PORT/api/server-update/pause" -d '{"pausiert": true}' -o /dev/null || fail "Pausieren"
release 9.0.3
systemctl start aegis-update.service
expect "pausiert: nichts installiert" test "$(zustand)" = pausiert
expect "weiter 9.0.0" test "$(running_version)" = 9.0.0
api -X POST "http://127.0.0.1:$PORT/api/server-update/pause" -d '{"pausiert": false}' -o /dev/null || fail "Fortsetzen"
systemctl start aegis-update.service
expect "reparierte Version wird installiert" test "$(zustand)" = aktualisiert
expect "9.0.3 läuft" test "$(running_version)" = 9.0.3
expect "Fehlermarke gelöscht" test "$(feld fehlgeschlagen)" = None

echo "7) Abschalten und Deinstallation"
bash /home/pi/aegis/deploy/install.sh --ohne-auto-update > /tmp/aus.log 2>&1 || { cat /tmp/aus.log; fail "ohne Auto-Update"; }
expect "Timer entfernt" test ! -e /etc/systemd/system/aegis-update.timer
expect "Ægis läuft weiter" test "$(running_version)" = 9.0.3
bash /home/pi/aegis/deploy/install.sh --deinstallieren > /tmp/weg.log 2>&1 || { cat /tmp/weg.log; fail "Deinstallation"; }
expect "Update-Dienst entfernt" test ! -e /etc/systemd/system/aegis-update.service
expect "Daten bleiben" test -s /var/lib/aegis/aegis.db

echo "$pass Prüfungen bestanden."
