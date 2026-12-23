#!/usr/bin/env bash
# shellcheck disable=SC1111  # the typographic quotes are intended
# Installs or updates Ægis on a Raspberry Pi. Works the same on any other computer with
# Debian or Ubuntu (64-bit). Guide: docs/raspberry-pi.md
#
#   sudo ./deploy/install.sh                          HTTPS in your own network with its own certificate (default)
#   sudo ./deploy/install.sh --domain ai.example.com  HTTPS with Let's Encrypt for a public domain
#   sudo ./deploy/install.sh --tailscale              HTTPS over Tailscale, reachable only in your own tailnet (recommended)
#   sudo ./deploy/install.sh --http-only              without HTTPS (Ægis can't be installed as an app then)
#   sudo ./deploy/install.sh --no-ocr                 without local text recognition for scans (saves ~60 MB)
#   sudo ./deploy/install.sh --transfer               new transfer code to bring over the data from the Mac (again)
#   sudo ./deploy/install.sh --no-auto-update         no automatic updates (default: Ægis updates itself)
#   sudo ./deploy/install.sh --backup-disk /dev/sda1  connect an external disk for encrypted backups (docs/backups.md)
#   sudo ./deploy/install.sh --uninstall              remove service and program, data and keys stay
#
# Running it again updates Ægis. Data, master key and settings stay, and so does the HTTPS variant chosen last.
# Installed from a Git clone, Ægis then fetches new versions by itself (every 15 minutes, with a backup and a
# return to the old version if something goes wrong). The former German option names keep working.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${AEGIS_PREFIX:-/opt/aegis}"
DATA="${AEGIS_DATA:-/var/lib/aegis}"
CONF="${AEGIS_CONF:-/etc/aegis}"
PORT="${AEGIS_PORT:-}"
SERVICE_USER=aegis
CADDY_CA_DIR=/var/lib/caddy/.local/share/caddy/pki/authorities/local
MARK="Set up by Ægis"
OLD_MARK="Von Ægis eingerichtet"  # up to 0.153; files with it are ours as well

MODE=""
DOMAIN=""
OCR=1
ACTION=install
BACKUP_DISK=""
UEBERNAHME=0
AUTO=0          # --auto: started by the self-update (no questions, packages only when needed)
AUTOUPDATE=""   # 1 = Ægis updates itself (default), 0 = only by hand

say() { printf '\033[1;36m▸\033[0m %s\n' "$*"; }
ok() { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }
has_systemd() { [ -d /run/systemd/system ]; }

usage() {
  sed -n '3,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --domain) [ $# -ge 2 ] || die "--domain needs a name, e.g. --domain ai.example.com"
              MODE=domain; DOMAIN="$2"; shift ;;
    --domain=*) MODE=domain; DOMAIN="${1#*=}" ;;
    --tailscale) MODE=tailscale ;;
    --local|--lokal) MODE=lokal ;;
    --http-only|--nur-http) MODE=http ;;
    --no-ocr|--ohne-ocr) OCR=0 ;;
    --transfer|--uebernahme) UEBERNAHME=1 ;;
    --auto) AUTO=1 ;;
    --auto-update) AUTOUPDATE=1 ;;
    --no-auto-update|--ohne-auto-update) AUTOUPDATE=0 ;;
    --port) [ $# -ge 2 ] || die "--port needs a number"; PORT="$2"; shift ;;
    --backup-disk|--sicherung)
                 [ $# -ge 2 ] || die "--backup-disk needs a disk, e.g. --backup-disk /dev/sda1 (overview: lsblk -f)"
                 ACTION=backup; BACKUP_DISK="$2"; shift ;;
    --backup-disk=*|--sicherung=*) ACTION=backup; BACKUP_DISK="${1#*=}" ;;
    --uninstall|--deinstallieren) ACTION=remove ;;
    -h|--hilfe|--help) usage 0 ;;
    *) warn "Unknown option: $1"; usage 1 ;;
  esac
  shift
done

[ "$(id -u)" -eq 0 ] || die "Please start with sudo:  sudo $0 $*"
case "$PORT" in *[!0-9]*) die "Invalid port: $PORT" ;; esac
if [ -n "$DOMAIN" ] && ! grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$' <<<"$DOMAIN"; then
  die "Invalid domain: $DOMAIN"
fi

# Take back the Caddy configuration made by Ægis (uninstalling, switching to Tailscale)
remove_caddy_config() {
  if [ -f /etc/caddy/Caddyfile ] && grep -q -e "$MARK" -e "$OLD_MARK" /etc/caddy/Caddyfile; then
    if [ -f /etc/caddy/Caddyfile.vor-aegis ]; then mv /etc/caddy/Caddyfile.vor-aegis /etc/caddy/Caddyfile
    else rm -f /etc/caddy/Caddyfile; fi
    if has_systemd; then systemctl reload-or-restart caddy 2>/dev/null || true; fi
    return 0
  fi
  return 1
}

# --- Disk for the backups ---------------------------------------------------------------------
if [ "$ACTION" = backup ]; then exec bash "$SRC/deploy/backup-disk.sh" "$BACKUP_DISK"; fi

# --- Uninstall --------------------------------------------------------------------------------
if [ "$ACTION" = remove ]; then
  say "Removing Ægis (data and keys stay)"
  if has_systemd; then systemctl disable --now aegis.service aegis-update.timer aegis-update.path 2>/dev/null || true; fi
  rm -f /etc/systemd/system/aegis.service /etc/systemd/system/aegis-update.service \
    /etc/systemd/system/aegis-update.timer /etc/systemd/system/aegis-update.path "$CONF/update.conf"
  if has_systemd; then systemctl daemon-reload; fi
  bash "$SRC/deploy/backup-disk.sh" --remove || true  # the backups on the disk stay
  remove_caddy_config || true
  if command -v tailscale >/dev/null 2>&1 && grep -qs '^MODE=tailscale' "$CONF/install.conf"; then
    tailscale serve --https=443 off 2>/dev/null || true
  fi
  rm -rf "$PREFIX"
  ok "Ægis is removed."
  echo "  Data:           $DATA"
  echo "  Key:            $CONF/master.key"
  echo "  Delete for good (cannot be undone):  sudo rm -rf $DATA $CONF && sudo userdel $SERVICE_USER"
  exit 0
fi

# --- Checks -------------------------------------------------------------------------------
ARCH="$(uname -m)"
case "$ARCH" in
  aarch64|arm64|x86_64|amd64) ;;
  armv6l|armv7l|armhf|arm*)
    die "This is a 32-bit system ($ARCH). Ægis needs a 64-bit operating system. Raspberry Pi 3, 4, 5 and Zero 2 W
  can run one: choose “Raspberry Pi OS (64-bit)” or “Raspberry Pi OS Lite (64-bit)” in the Raspberry Pi Imager." ;;
  *) die "Unsupported architecture: $ARCH" ;;
esac
command -v apt-get >/dev/null || die "This script needs Debian, Ubuntu or Raspberry Pi OS (apt)."

MEM_MB=$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
if [ "$MEM_MB" -lt 900 ]; then
  warn "Only ${MEM_MB} MB of memory. Ægis runs, but large uploads get slow. Recommended: 2 GB or more."
fi

# Keep the earlier choice if nothing is given this time
if [ -z "$MODE" ] && [ -f "$CONF/install.conf" ]; then
  MODE="$(sed -n 's/^MODE=//p' "$CONF/install.conf")"
  DOMAIN="$(sed -n 's/^DOMAIN=//p' "$CONF/install.conf")"
  if grep -q '^OCR=0' "$CONF/install.conf"; then OCR=0; fi
fi
if [ -f "$CONF/install.conf" ]; then
  [ -n "$PORT" ] || PORT="$(sed -n 's/^PORT=//p' "$CONF/install.conf")"
  [ -n "$AUTOUPDATE" ] || AUTOUPDATE="$(sed -n 's/^AUTOUPDATE=//p' "$CONF/install.conf")"
fi
MODE="${MODE:-lokal}"
PORT="${PORT:-8000}"
AUTOUPDATE="${AUTOUPDATE:-1}"
GIT_SRC=0
git -c safe.directory="$SRC" -C "$SRC" rev-parse --git-dir >/dev/null 2>&1 && GIT_SRC=1

if [ -f /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  say "Installing Ægis on ${PRETTY_NAME:-Linux} ($ARCH, ${MEM_MB} MB RAM) – HTTPS: $MODE"
fi

# --- Packages -------------------------------------------------------------------------------
# ffmpeg: voice messages of any kind and the sound of videos for speech recognition (Voxtral)
PACKAGES=(python3 python3-venv ca-certificates ffmpeg)
[ "$MODE" = tailscale ] && PACKAGES+=(curl)
[ "$OCR" = 1 ] && PACKAGES+=(tesseract-ocr tesseract-ocr-deu poppler-utils)
case "$MODE" in lokal|domain) PACKAGES+=(caddy) ;; esac
[ "$AUTOUPDATE" = 1 ] && [ "$GIT_SRC" = 1 ] && PACKAGES+=(git)
export DEBIAN_FRONTEND=noninteractive
MISSING=()
for pkg in "${PACKAGES[@]}"; do
  grep -q "install ok installed" <<<"$(dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null)" || MISSING+=("$pkg")
done
if [ "$AUTO" = 1 ] && [ ${#MISSING[@]} -eq 0 ]; then
  # Self-update: load the package lists only if something is really missing (saves time and data)
  ok "System packages are complete."
else
  say "System packages: ${PACKAGES[*]}"
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends "${PACKAGES[@]}" >/dev/null
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || die "Ægis needs Python 3.11 or newer (found: $(python3 --version 2>&1)). Please update the system."

# --- Account and folders ----------------------------------------------------------------------
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER"
fi
install -d -m 755 "$PREFIX"
install -d -m 700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA"
install -d -m 750 -o root -g "$SERVICE_USER" "$CONF"
# First installation? Then Ægis waits for the data from the Mac afterwards (transfer code)
FIRST_INSTALL=0
[ -e "$DATA/aegis.db" ] || FIRST_INSTALL=1

# --- Program ----------------------------------------------------------------------------------
say "Copying the program to $PREFIX"
NEW="$PREFIX/app.neu"
rm -rf "$NEW"
mkdir -p "$NEW"
cp -R "$SRC/aegis" "$SRC/requirements.txt" "$NEW/"
find "$NEW" -name __pycache__ -type d -prune -exec rm -rf {} +
git -c safe.directory="$SRC" -C "$SRC" rev-parse --short HEAD > "$NEW/VERSION" 2>/dev/null || rm -f "$NEW/VERSION"
git -c safe.directory="$SRC" -C "$SRC" rev-parse HEAD > "$NEW/COMMIT" 2>/dev/null || rm -f "$NEW/COMMIT"
# Source archive for Mac and PC: they fetch it from the Pi and build themselves from it (aegis/geraete_update.py).
# The commit identifies it – aegis/STAND carries it into the built apps, so they know which state they run.
# FREIGABE is only a hint in case HEAD also has a tag vX.Y.Z.
rm -f "$NEW/FREIGABE" "$NEW/quellstand.tar.gz" "$NEW/quellstand.sha256" "$NEW/STAND_ZEIT"
if [ "$GIT_SRC" = 1 ] && [ -s "$NEW/COMMIT" ]; then
  STAND_TMP="$(mktemp -d)"
  STAND_WHEN="$(git -c safe.directory="$SRC" -C "$SRC" log -1 --format=%ct HEAD 2>/dev/null || date +%s)"
  if git -c safe.directory="$SRC" -C "$SRC" archive --format=tar HEAD aegis desktop requirements.txt CHANGELOG.md \
       2>/dev/null | tar -x -C "$STAND_TMP" 2>/dev/null; then
    printf '%s %s\n' "$(cat "$NEW/COMMIT")" "$STAND_WHEN" > "$STAND_TMP/aegis/STAND"
    cp "$STAND_TMP/aegis/STAND" "$NEW/aegis/STAND"
    printf '%s\n' "$STAND_WHEN" > "$NEW/STAND_ZEIT"
    if tar -czf "$NEW/quellstand.tar.gz" -C "$STAND_TMP" aegis desktop requirements.txt CHANGELOG.md; then
      sha256sum "$NEW/quellstand.tar.gz" | cut -d' ' -f1 > "$NEW/quellstand.sha256"
    else
      rm -f "$NEW/quellstand.tar.gz"
    fi
  fi
  rm -rf "$STAND_TMP"
  TAG="$(git -c safe.directory="$SRC" -C "$SRC" tag --points-at HEAD --list 'v[0-9]*' 2>/dev/null | sort -V | tail -n 1)"
  if [ -n "$TAG" ]; then printf '%s\n' "$TAG" > "$NEW/FREIGABE"; fi
fi

PY_SYS="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
PY_VENV="$("$PREFIX/venv/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
if [ "$PY_SYS" != "$PY_VENV" ]; then
  say "Creating the Python environment (Python $PY_SYS)"
  rm -rf "$PREFIX/venv"
  python3 -m venv "$PREFIX/venv"
fi
if [ "$AUTO" = 1 ] && [ -x "$PREFIX/venv/bin/pip" ] && cmp -s "$NEW/requirements.txt" "$PREFIX/app/requirements.txt"; then
  ok "Python packages unchanged."
else
  say "Installing Python packages (ready-made on ARM64 too, nothing is compiled)"
  # Earlier versions used sqlcipher3-binary (no ARM packages); both provide the same module
  "$PREFIX/venv/bin/pip" uninstall -y -q sqlcipher3-binary >/dev/null 2>&1 || true
  "$PREFIX/venv/bin/pip" install -q --disable-pip-version-check --prefer-binary -r "$NEW/requirements.txt"
fi
"$PREFIX/venv/bin/python" -m compileall -q "$NEW/aegis"
"$PREFIX/venv/bin/python" -c 'import sqlcipher3, sys; sqlcipher3.connect(":memory:").execute("PRAGMA cipher_version").fetchone()[0] or sys.exit(1)' \
  || die "SQLCipher (AES-256) cannot be loaded."

# Backup right before the restart (requested by the self-update): stop the service so that the databases are
# consistent, then copy databases, unit and settings. If the update goes wrong, deploy/selbst_update.py puts them
# back. Large files (models, media) stay untouched.
if [ -n "${AEGIS_SICHERUNG:-}" ] && [ -d "$PREFIX/app" ]; then
  say "Backing up the databases"
  rm -rf "$AEGIS_SICHERUNG"
  install -d -m 700 "$AEGIS_SICHERUNG/daten"
  KB_DIR=""; [ -d "$DATA/kb" ] && KB_DIR=./kb
  db_files() {
    # shellcheck disable=SC2086  # KB_DIR is empty or ./kb
    (cd "$DATA" && find . $KB_DIR -maxdepth 1 -type f \( -name '*.db' -o -name '*.db-wal' -o -name '*.db-shm' \) "$@")
  }
  NEED_KB=$(( $(db_files -printf '%s\n' | awk '{s += $1} END {print int(s / 1024)}') + 51200 ))
  FREE_KB=$(df -Pk "$AEGIS_SICHERUNG" | awk 'NR == 2 {print $4}')
  [ "$FREE_KB" -gt "$NEED_KB" ] \
    || die "Not enough space to back up the databases (free: $((FREE_KB / 1024)) MB, needed: $((NEED_KB / 1024)) MB)."
  if has_systemd; then systemctl stop aegis.service 2>/dev/null || true; fi
  db_files -exec cp -p --parents -t "$AEGIS_SICHERUNG/daten/" {} + || die "Backing up the databases failed."
  cp -p /etc/systemd/system/aegis.service "$CONF/aegis.env" "$AEGIS_SICHERUNG/" 2>/dev/null || true
  touch "$AEGIS_SICHERUNG/fertig"
fi

# The previous version stays as app.alt – the self-update returns to it if something fails
rm -rf "$PREFIX/app.alt" "$PREFIX/app.fehlerhaft"
if [ -d "$PREFIX/app" ]; then mv "$PREFIX/app" "$PREFIX/app.alt"; fi
mv "$NEW" "$PREFIX/app"
chown -R root:root "$PREFIX"
chmod -R go-w "$PREFIX"

# --- Master key -------------------------------------------------------------------------------
NEW_KEY=0
if [ ! -s "$CONF/master.key" ]; then
  if [ -s "$DATA/master.key" ]; then
    # Take over the key of an earlier installation from the data folder
    install -m 600 -o root -g root "$DATA/master.key" "$CONF/master.key"
    rm -f "$DATA/master.key"
  else
    (umask 077; python3 -c 'import secrets; print(secrets.token_hex(32))' > "$CONF/master.key")
    NEW_KEY=1
  fi
fi
chown root:root "$CONF/master.key"
chmod 600 "$CONF/master.key"

# --- Settings ---------------------------------------------------------------------------------
HOST=127.0.0.1
SECURE=1
if [ "$MODE" = http ]; then HOST=0.0.0.0; SECURE=0; fi
# Whoever opens a fresh Ægis first becomes its administrator. The setup code makes sure that this is you and not somebody
# else in the network. It has no meaning once an account exists.
SETUP_CODE="$(sed -n 's/^AEGIS_SETUP_CODE=//p' "$CONF/aegis.env" 2>/dev/null | tail -n 1 || true)"
if [ -z "$SETUP_CODE" ] && [ "$FIRST_INSTALL" = 1 ]; then
  SETUP_CODE="$(python3 -c 'import secrets; print("-".join("".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4)) for _ in range(3)))')"
fi
cat > "$CONF/aegis.env" <<EOF
# $MARK (deploy/install.sh) – rewritten on every update.
# Your own additions belong in $CONF/aegis.local.env
AEGIS_DATA_DIR=$DATA
AEGIS_HOST=$HOST
AEGIS_PORT=$PORT
AEGIS_SECURE_COOKIES=$SECURE
EOF
if [ -n "$SETUP_CODE" ]; then printf 'AEGIS_SETUP_CODE=%s\n' "$SETUP_CODE" >> "$CONF/aegis.env"; fi
chown root:"$SERVICE_USER" "$CONF/aegis.env"
chmod 640 "$CONF/aegis.env"
printf 'MODE=%s\nDOMAIN=%s\nOCR=%s\nPORT=%s\nAUTOUPDATE=%s\n' "$MODE" "$DOMAIN" "$OCR" "$PORT" "$AUTOUPDATE" > "$CONF/install.conf"
chmod 640 "$CONF/install.conf"

# --- Service ----------------------------------------------------------------------------------
sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@CONF@|$CONF|g" -e "s|@DATA@|$DATA|g" \
  "$SRC/deploy/aegis.service" > /etc/systemd/system/aegis.service
if has_systemd; then
  systemctl daemon-reload
  systemctl enable aegis.service >/dev/null 2>&1
  systemctl restart aegis.service
  say "Waiting for Ægis to start"
  for _ in $(seq 1 90); do
    if python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=2)' \
        "http://127.0.0.1:$PORT/api/health" 2>/dev/null; then
      ok "Ægis is running."
      break
    fi
    sleep 1
  done
  systemctl is-active --quiet aegis.service || die "Ægis does not start. Details:  journalctl -u aegis -n 50"
else
  warn "No systemd found (e.g. in a container): the service is set up but not started."
fi

# --- Automatic updates ------------------------------------------------------------------------
# Ægis fetches new versions by itself from the clone it was installed from (deploy/selbst_update.py).
UPDATE_UNITS=(aegis-update.service aegis-update.timer aegis-update.path)
AUTO_ACTIVE=0
BRANCH=main
# Installed by hand from a folder without Git (e.g. an unpacked archive)? Up to 0.64 that silently switched the
# automatic updates off. Now they go on from the previous clone; only --no-auto-update switches them off.
UPDATE_SRC="$SRC"
if [ "$AUTOUPDATE" = 1 ] && [ "$GIT_SRC" != 1 ] && [ -f "$CONF/update.conf" ]; then
  OLD_SRC="$(sed -n 's/^SRC=//p' "$CONF/update.conf" | tail -n 1)"
  if [ -n "$OLD_SRC" ] && git -c safe.directory="$OLD_SRC" -C "$OLD_SRC" rev-parse --git-dir >/dev/null 2>&1; then
    UPDATE_SRC="$OLD_SRC"
    warn "Installed from a folder without Git – automatic updates go on from $OLD_SRC."
  fi
fi
UPDATE_GIT=0
git -c safe.directory="$UPDATE_SRC" -C "$UPDATE_SRC" rev-parse --git-dir >/dev/null 2>&1 && UPDATE_GIT=1
if [ "$AUTOUPDATE" = 1 ] && [ "$UPDATE_GIT" = 1 ]; then
  install -d -m 755 "$PREFIX/bin"
  install -m 755 -o root -g root "$SRC/deploy/selbst_update.py" "$PREFIX/bin/aegis-selbst-update"
  install -d -m 750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA/selbst-update"
  install -d -m 700 /var/lib/aegis-update
  BRANCH="$(git -c safe.directory="$UPDATE_SRC" -C "$UPDATE_SRC" symbolic-ref --short -q HEAD 2>/dev/null || echo main)"
  # A source set by hand (QUELLE=freigabe: only tags vX.Y.Z) stays, the default is the branch
  OLD_QUELLE="$(sed -n 's/^QUELLE=\([a-z]*\)$/\1/p' "$CONF/update.conf" 2>/dev/null | tail -n 1 || true)"
  cat > "$CONF/update.conf" <<EOF
# $MARK (deploy/install.sh) – rewritten on every update.
AUTO_UPDATE=1
SRC=$UPDATE_SRC
BRANCH=$BRANCH
REMOTE=origin
PREFIX=$PREFIX
DATA=$DATA
CONF_DIR=$CONF
PORT=$PORT
INTERVAL_MIN=15
EOF
  if [ -n "$OLD_QUELLE" ]; then echo "QUELLE=$OLD_QUELLE" >> "$CONF/update.conf"; fi
  chmod 644 "$CONF/update.conf"
  for unit in "${UPDATE_UNITS[@]}"; do
    sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@CONF@|$CONF|g" -e "s|@DATA@|$DATA|g" \
      "$SRC/deploy/$unit" > "/etc/systemd/system/$unit"
  done
  if has_systemd; then
    systemctl daemon-reload
    systemctl enable aegis-update.timer aegis-update.path >/dev/null 2>&1
    # Restart so that changed times apply – an update that is running right now (and calls us) is not affected
    systemctl restart aegis-update.timer aegis-update.path
    AUTO_ACTIVE=1
  fi
else
  if has_systemd; then systemctl disable --now aegis-update.timer aegis-update.path >/dev/null 2>&1 || true; fi
  for unit in "${UPDATE_UNITS[@]}"; do rm -f "/etc/systemd/system/$unit"; done
  rm -f "$CONF/update.conf" "$PREFIX/bin/aegis-selbst-update"
  if has_systemd; then systemctl daemon-reload; fi
  if [ "$AUTOUPDATE" = 1 ]; then
    warn "Automatic updates need a Git clone (git clone …). This folder is not one: $SRC"
  fi
fi

# --- HTTPS ------------------------------------------------------------------------------------
write_caddyfile() {
  local template="$1" hosts="$2"
  if [ -s /etc/caddy/Caddyfile ] && ! grep -q -e "$MARK" -e "$OLD_MARK" /etc/caddy/Caddyfile && [ ! -f /etc/caddy/Caddyfile.vor-aegis ]; then
    cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.vor-aegis
    warn "Previous Caddy configuration saved: /etc/caddy/Caddyfile.vor-aegis"
  fi
  mkdir -p /etc/caddy
  sed -e "s|@HOSTS@|$hosts|g" -e "s|@PORT@|$PORT|g" -e "s|@ROOT_CA_DIR@|$CADDY_CA_DIR|g" \
    "$SRC/deploy/caddy/$template" > /etc/caddy/Caddyfile
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 \
    || die "The Caddy configuration is invalid:  caddy validate --config /etc/caddy/Caddyfile"
  if has_systemd; then
    systemctl enable caddy >/dev/null 2>&1
    systemctl reload-or-restart caddy
  fi
}

URLS=()
SHORT="$(hostname -s 2>/dev/null || hostname)"
IPS="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+(\.[0-9]+){3}$' | grep -v '^127\.' || true)"
case "$MODE" in
  lokal)
    HOSTS="$SHORT.local, localhost"
    for ip in $IPS; do HOSTS="$HOSTS, $ip"; done
    write_caddyfile Caddyfile.lokal "$HOSTS"
    URLS+=("https://$SHORT.local")
    for ip in $IPS; do URLS+=("https://$ip"); done
    ;;
  domain)
    [ -n "$DOMAIN" ] || die "--domain is missing the name."
    write_caddyfile Caddyfile.domain "$DOMAIN"
    URLS+=("https://$DOMAIN")
    ;;
  tailscale)
    # Reachable only in your own tailnet: Ægis listens on 127.0.0.1, “tailscale serve” (no Funnel) only passes on
    # requests from devices in the tailnet. An earlier Caddy configuration for the home network is switched off.
    if remove_caddy_config; then ok "Access from the home network (Caddy) switched off – Ægis is now reachable only over Tailscale."; fi
    if ! command -v tailscale >/dev/null 2>&1 && [ -t 0 ]; then
      printf 'Tailscale is not installed. Install it now with the official script from tailscale.com? [Y/n] '
      read -r answer || answer=n
      case "$answer" in [nN]*) ;; *) curl -fsSL https://tailscale.com/install.sh | sh ;; esac
    fi
    if ! command -v tailscale >/dev/null 2>&1; then
      warn "Tailscale is not installed. Set it up:  curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up"
      warn "Then start this script again with --tailscale."
    else
      if ! tailscale status >/dev/null 2>&1; then
        if [ -t 0 ]; then
          say "Signing the Pi in to your tailnet – open the link shown on a device that already uses Tailscale"
          tailscale up || warn "Signing in to Tailscale did not work."
        else
          warn "The Pi is not signed in to Tailscale yet:  sudo tailscale up"
        fi
      fi
      TS_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
      if timeout 60 tailscale serve --bg "$PORT" >/dev/null 2>&1; then
        TS_NAME="$(tailscale status --json 2>/dev/null | python3 -c 'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)"
        URLS+=("https://${TS_NAME:-<name>.<tailnet>.ts.net}")
      else
        warn "“tailscale serve” did not work. Switch on MagicDNS and HTTPS certificates in the Tailscale admin console, then:  sudo tailscale serve --bg $PORT"
      fi
    fi
    ;;
  http)
    remove_caddy_config || true
    URLS+=("http://$SHORT.local:$PORT")
    for ip in $IPS; do URLS+=("http://$ip:$PORT"); done
    ;;
  *) die "Unknown HTTPS variant: $MODE" ;;
esac

# --- Transfer code --------------------------------------------------------------------------
# Brings the databases from the Mac to the Pi: enter the code in the Mac app (Settings → Server).
# Only someone who knows the code can send data; it is valid for 24 hours and for one transfer.
CODE=""
if [ "$FIRST_INSTALL" = 1 ] || [ "$UEBERNAHME" = 1 ]; then
  CODE_ARGS=(code)
  [ "$UEBERNAHME" = 1 ] && CODE_ARGS+=(--ersetzen)
  CODE="$(cd "$PREFIX/app" && runuser -u "$SERVICE_USER" -- env AEGIS_DATA_DIR="$DATA" \
    "$PREFIX/venv/bin/python" -m aegis.migration "${CODE_ARGS[@]}" 2>/dev/null || true)"
  [ -n "$CODE" ] || warn "The transfer code could not be created. Later:  sudo $0 --transfer"
fi

# --- Summary ----------------------------------------------------------------------------------
echo
ok "Ægis is installed$( [ -f "$PREFIX/app/VERSION" ] && printf ' (state %s)' "$(cat "$PREFIX/app/VERSION")" )."
echo
echo "  Open in your browser:"
for url in "${URLS[@]}"; do echo "    $url"; done
echo
if [ "$FIRST_INSTALL" = 1 ]; then
  printf '  Setup code for your account: \033[1;36m%s\033[0m\n' "$SETUP_CODE"
  echo "    The first account (administrator) can only be created with this code."
  echo
fi
if [ "$MODE" = lokal ]; then
  echo "  Phone and PC trust the certificate only after installing it once:"
  echo "    http://$SHORT.local/certificate  download it and mark it as trusted"
  echo "    (step by step for iPhone and Android: docs/raspberry-pi.md)"
  if [ -s "$CADDY_CA_DIR/root.crt" ] && command -v openssl >/dev/null 2>&1; then
    echo "    Fingerprint to compare: $(openssl x509 -noout -fingerprint -sha256 -in "$CADDY_CA_DIR/root.crt" | cut -d= -f2)"
  fi
  echo
fi
if [ "$MODE" = tailscale ]; then
  echo "  Reachable only in your own tailnet – Mac, iPhone and other devices need Tailscale."
  [ -n "${TS_IP:-}" ] && echo "  Tailscale IP of the Pi: $TS_IP (for HTTPS and notifications on the iPhone use the name above)"
  echo
fi
if [ -n "$CODE" ]; then
  printf '  \033[1mBring over the data from your Mac\033[0m – in the Mac app: Settings → Server → “Move to the Raspberry Pi”\n'
  echo "    Address:          ${URLS[0]:-https://$SHORT.local}"
  printf '    Transfer code:    \033[1;36m%s\033[0m   (valid for 24 hours, can be used once)\n' "$CODE"
  [ "$UEBERNAHME" = 1 ] && echo "    This replaces the data already on the Pi; it stays as a backup in $DATA/vor-uebernahme-…"
  echo "    Without data from a Mac just open the address and start fresh."
  echo
fi
echo "  Connect devices: Mac app → “Connect to an Ægis server …” and enter the address,"
echo "  iPhone → open the address in Safari → Share → “Add to Home Screen”."
echo
if [ "$MODE" = http ]; then
  warn "Without HTTPS Ægis can't be installed as an app on the phone. Add it later: sudo $0 --local"
  echo
fi
if [ "$NEW_KEY" = 1 ]; then
  warn "New master key: $CONF/master.key – back it up now, separately from the data (e.g. in a password manager):"
  echo "      sudo cat $CONF/master.key"
  echo "    Without this key the encrypted databases cannot be recovered."
  echo
fi
echo "  Data:        $DATA        Settings: $CONF"
echo "  Log:         journalctl -u aegis -f"
if [ "$AUTO_ACTIVE" = 1 ]; then
  echo "  Updates:     automatic – Ægis looks for a new version every 15 minutes (branch $BRANCH)"
  echo "               now:  sudo systemctl start aegis-update   ·   log:  journalctl -u aegis-update"
else
  echo "  Update:      git pull && sudo ./deploy/install.sh"
fi
