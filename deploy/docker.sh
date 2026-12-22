#!/bin/sh
# Ægis with Docker in one line, for macOS, Linux and Windows (inside WSL):
#
#   curl -fsSL https://raw.githubusercontent.com/jamiefrenzel05-spec/Aegis/main/deploy/docker.sh | sh
#   curl -fsSL …/deploy/docker.sh | sh -s -- --ollama          # with options
#   ./deploy/docker.sh                                         # from a clone: uses exactly this state
#
# Downloads Ægis to ~/aegis, creates the master key and a setup code, builds the image, starts it and prints the address.
# Run it again to update. Data and keys are never deleted or overwritten.
#
#   --ollama          also run Ollama for local models (in its own container, without a graphics card)
#   --network         reachable from the whole home network, unencrypted (default: only from this computer)
#   --domain NAME     with HTTPS under this name; own certificate, or Let's Encrypt together with --mail ADDRESS
#   --port NUMBER     other port than 8000
#   --slim            smaller image without text recognition for scans (Tesseract) and without ffmpeg
#   --stop            stop Ægis; data and keys stay
#
# AEGIS_HOME: other folder than ~/aegis. The options are remembered in $AEGIS_HOME/.env.
set -eu

SOURCE_URL="${AEGIS_SOURCE_URL:-https://codeload.github.com/jamiefrenzel05-spec/Aegis/tar.gz/refs/heads/main}"
WAIT_SECONDS="${AEGIS_WAIT_SECONDS:-180}"

say() { for line in "$@"; do printf '%s\n' "$line"; done; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }

random_hex() { od -An -tx1 -N32 /dev/urandom | tr -d ' \n'; }
# 12 characters without look-alikes, e.g. KM4T-9XWE-RH2C
random_code() { od -An -tu1 -N12 /dev/urandom | awk '{ for (i = 1; i <= NF; i++) { n++; printf "%s%s", substr("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", $i % 32 + 1, 1), (n % 4 == 0 && n < 12) ? "-" : "" } }'; }

get_env() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }
set_env() {
  grep -v "^$1=" "$ENV_FILE" > "$ENV_FILE.new" || true
  printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE.new"
  mv "$ENV_FILE.new" "$ENV_FILE"
}
add_profile() {
  now="$(get_env COMPOSE_PROFILES)"
  case ",$now," in *",$1,"*) ;; *) set_env COMPOSE_PROFILES "${now:+$now,}$1" ;; esac
}
compose() { docker compose --project-name aegis --env-file "$ENV_FILE" -f "$SOURCE/docker-compose.yml" "$@"; }

download() {
  say "Downloading Ægis …"
  umask 022  # the program inside the container runs under its own account and has to read these files
  rm -rf "$AEGIS_DIR/source.new"
  mkdir -p "$AEGIS_DIR/source.new"
  curl -fsSL "$SOURCE_URL" -o "$AEGIS_DIR/source.tar.gz" || fail "The download failed. Is this computer online?"
  tar -xzf "$AEGIS_DIR/source.tar.gz" --no-same-permissions --strip-components=1 -C "$AEGIS_DIR/source.new" || fail "The download is damaged. Please run the command again."
  rm -f "$AEGIS_DIR/source.tar.gz"
  [ -f "$AEGIS_DIR/source.new/docker-compose.yml" ] || fail "The download is incomplete. Please run the command again."
  rm -rf "$AEGIS_DIR/source"
  mv "$AEGIS_DIR/source.new" "$AEGIS_DIR/source"
  umask 077
}

main() {
  OLLAMA="" NETWORK="" DOMAIN="" MAIL="" PORT="" SLIM="" STOP=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --ollama) OLLAMA=1 ;;
      --network) NETWORK=1 ;;
      --slim) SLIM=1 ;;
      --stop) STOP=1 ;;
      --domain | --mail | --port)
        [ $# -ge 2 ] || fail "$1 needs a value."
        case "$1" in --domain) DOMAIN="$2" ;; --mail) MAIL="$2" ;; --port) PORT="$2" ;; esac
        shift ;;
      -h | --help) say "Options: --ollama --network --domain NAME --mail ADDRESS --port NUMBER --slim --stop"; exit 0 ;;
      *) fail "Unknown option: $1 (--help lists them)" ;;
    esac
    shift
  done
  case "$PORT" in *[!0-9]*) fail "--port needs a number." ;; esac
  case "$DOMAIN$MAIL" in *[!A-Za-z0-9.@_+-]*) fail "Please check the name after --domain and the address after --mail." ;; esac

  for tool in curl tar docker; do
    command -v "$tool" >/dev/null 2>&1 || {
      [ "$tool" = docker ] && fail "Docker is missing. Install it from https://docs.docker.com/get-docker/ and run this command again."
      fail "$tool is missing. Please install it and run this command again."
    }
  done
  docker compose version >/dev/null 2>&1 || fail "Docker Compose is missing. It comes with Docker Desktop; on Linux install the package docker-compose-plugin."
  docker info >/dev/null 2>&1 || fail "Docker isn't running, or this account may not use it. Start Docker Desktop, or on Linux: sudo systemctl start docker"

  AEGIS_DIR="${AEGIS_HOME:-$HOME/aegis}"
  ENV_FILE="$AEGIS_DIR/.env"
  umask 077
  mkdir -p "$AEGIS_DIR"
  chmod 700 "$AEGIS_DIR"

  here="$(cd "$(dirname "$0")" 2>/dev/null && pwd || true)"
  if [ -f "$0" ] && [ "$(basename "$0")" = docker.sh ] && [ -f "$here/../docker-compose.yml" ]; then
    SOURCE="$(cd "$here/.." && pwd)"
  else
    SOURCE="$AEGIS_DIR/source"
  fi

  if [ -n "$STOP" ]; then
    [ -f "$ENV_FILE" ] && [ -f "$SOURCE/docker-compose.yml" ] || fail "No Ægis found in $AEGIS_DIR."
    compose down
    say "" "Ægis is stopped. Data and keys are still there; run the installation again to start it."
    exit 0
  fi

  if [ ! -f "$ENV_FILE" ]; then
    # Existing data without its key would stay locked forever – never hide that behind a new key
    if docker volume inspect aegis_aegis-data >/dev/null 2>&1; then
      fail "There is already data from an earlier Ægis, but its key is missing in $ENV_FILE.
Put the old .env file back there (it contains AEGIS_MASTER_KEY) and run this command again.
Only if the old data may be lost: docker volume rm aegis_aegis-data"
    fi
    {
      say "# Ægis. AEGIS_MASTER_KEY opens all data: keep a copy of this file in a safe place."
      say "AEGIS_MASTER_KEY=$(random_hex)"
      say "AEGIS_SETUP_CODE=$(random_code)"
      say "AEGIS_BIND=127.0.0.1"
      say "AEGIS_PORT=8000"
    } > "$ENV_FILE"
    NEW_KEY=1
  else
    NEW_KEY=""
  fi
  [ "$(get_env AEGIS_MASTER_KEY | wc -c)" -gt 32 ] || fail "AEGIS_MASTER_KEY is missing in $ENV_FILE. Nothing was changed."

  [ -z "$PORT" ] || set_env AEGIS_PORT "$PORT"
  [ -z "$NETWORK" ] || set_env AEGIS_BIND 0.0.0.0
  [ -z "$OLLAMA" ] || add_profile ollama
  if [ -n "$SLIM" ]; then set_env AEGIS_OCR 0; set_env AEGIS_VOICE 0; fi
  if [ -n "$DOMAIN" ]; then
    set_env AEGIS_DOMAIN "$DOMAIN"
    set_env AEGIS_TLS "${MAIL:-internal}"
    set_env AEGIS_SECURE_COOKIES 1
    add_profile https
  fi

  [ "$SOURCE" != "$AEGIS_DIR/source" ] || download

  say "Building and starting (a few minutes the first time) …"
  compose up -d --build || fail "Starting failed. The reason is in the lines above."

  port="$(get_env AEGIS_PORT)"
  local_url="http://127.0.0.1:${port:-8000}"
  waited=0
  until curl -fsS "$local_url/api/health" >/dev/null 2>&1; do
    waited=$((waited + 2))
    if [ "$waited" -gt "$WAIT_SECONDS" ]; then
      compose logs --tail 40 aegis >&2 || true
      fail "Ægis doesn't answer yet. The last lines of its log are above."
    fi
    sleep 2
  done

  name="$(get_env AEGIS_DOMAIN)"
  if [ -n "$name" ]; then url="https://$name"
  elif [ "$(get_env AEGIS_BIND)" = 0.0.0.0 ]; then
    address="$(hostname -I 2>/dev/null | awk '{ print $1 }' || true)"
    url="http://${address:-localhost}:${port:-8000}"
  else url="http://localhost:${port:-8000}"; fi

  say ""
  if curl -fsS "$local_url/api/auth/status" | grep '"setup_required":true' >/dev/null; then
    say "Ægis is running. Open this address to create your account:" "" "  $url/#/?code=$(get_env AEGIS_SETUP_CODE)" ""
    say "Setup code, if you are asked for it: $(get_env AEGIS_SETUP_CODE)"
  else
    say "Ægis is up to date and running: $url"
  fi
  if [ -n "$NEW_KEY" ]; then
    say "" "Keep a copy of $ENV_FILE in a safe place. Without the key in it nobody can open your data, including you."
  fi
}

# Everything is in main, so a download that breaks off halfway runs nothing
main "$@"
