#!/usr/bin/env bash
# Checks deploy/docker.sh with real Docker: build, start, setup code, first account, update with the same key, stop.
# Uses the state of this folder. Needs Docker and no other Ægis with the project name "aegis" on this computer.
#
#   deploy/test-docker.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
PORT="${AEGIS_TEST_PORT:-8123}"
URL="http://127.0.0.1:$PORT"
if docker volume inspect aegis_aegis-data >/dev/null 2>&1; then
  echo "There is already an Ægis with data on this computer (volume aegis_aegis-data). This test would touch it, so it stops here." >&2
  exit 1
fi

pass=0
expect() { local what="$1"; shift; if "$@"; then echo "  ✓ $what"; pass=$((pass + 1)); else echo "  ✗ $what" >&2; tail -40 "$WORK/log" >&2; exit 1; fi; }
has() { grep -qF -- "$2" <<<"$1"; }
# As with "curl … | sh": the script arrives on standard input, the source as a download
install_aegis() { AEGIS_HOME="$WORK/aegis" AEGIS_SOURCE_URL="file://$WORK/source.tar.gz" sh -s -- --slim --port "$PORT" "$@" < "$ROOT/deploy/docker.sh" > "$WORK/log" 2>&1; }
setup() { curl -s -o "$WORK/answer" -w '%{http_code}' -c "$WORK/cookies" -H 'Content-Type: application/json' -H "Origin: $URL" "$URL/api/auth/setup" \
  -d "{\"name\":\"Ada\",\"email\":\"ada@example.com\",\"password\":\"Test-Password-2026\",\"code\":\"$1\"}"; }
cleanup() {
  docker compose -p aegis --env-file "$WORK/aegis/.env" -f "$WORK/aegis/source/docker-compose.yml" down -v >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

mkdir "$WORK/Aegis-main"
cp -R "$ROOT/aegis" "$ROOT/Dockerfile" "$ROOT/.dockerignore" "$ROOT/docker-compose.yml" "$ROOT/requirements.txt" "$ROOT/deploy" "$WORK/Aegis-main/"
tar -czf "$WORK/source.tar.gz" -C "$WORK" Aegis-main

echo "Ægis with Docker in one line"
expect "installs and starts" install_aegis
code="$(sed -n 's/^AEGIS_SETUP_CODE=//p' "$WORK/aegis/.env")"
key="$(sed -n 's/^AEGIS_MASTER_KEY=//p' "$WORK/aegis/.env")"
expect "prints the link with the setup code" has "$(cat "$WORK/log")" "http://localhost:$PORT/#/?code=$code"
expect "never prints the master key" test -z "$(grep -F "$key" "$WORK/log" || true)"
expect "answers only on this computer" has "$(docker port aegis-aegis-1)" "127.0.0.1:$PORT"
expect "runs without extra rights" has "$(docker inspect aegis-aegis-1 --format '{{.Config.User}} {{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}}')" "aegis [ALL] [no-new-privileges:true]"
expect "refuses a wrong setup code" test "$(setup XXXX-XXXX-XXXX)" = 403
expect "creates the first account with the right one" test "$(setup "$code")" = 200
expect "opens the guided start" has "$(curl -s -b "$WORK/cookies" "$URL/api/einrichtung")" '"offen":true'
expect "runs again as an update" install_aegis
expect "says that it is up to date" has "$(cat "$WORK/log")" "up to date"
expect "keeps account and key" has "$(curl -s -b "$WORK/cookies" "$URL/api/auth/status")" '"email":"ada@example.com"'
expect "stops and keeps the data" install_aegis --stop
expect "the data is still there" docker volume inspect aegis_aegis-data --format ok
echo "$pass checks passed."
