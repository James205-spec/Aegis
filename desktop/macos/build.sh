#!/usr/bin/env bash
# Builds Ægis as a Mac app: dist/mac/Ægis.app and dist/mac/Aegis-macOS-<arch>.zip (for GitHub releases).
#
#   desktop/macos/build.sh             # version from aegis/__init__.py
#   desktop/macos/build.sh --install   # then copy it to /Applications
#
# The app contains everything it needs: a Python runtime of its own (python-build-standalone), the packages
# from requirements.txt (among them SQLCipher with AES-256) and the Ægis backend. Nothing has to be installed
# on the Mac. The Command Line Tools (swiftc, codesign, iconutil) are enough to build it.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="${AEGIS_MAC_OUT:-$ROOT/dist/mac}"
CACHE="${AEGIS_MAC_CACHE:-$HERE/.cache}"
APP_NAME="Ægis"
APP="$OUT/$APP_NAME.app"
ARCH="$(uname -m)"
REPOSITORY="${AEGIS_UPDATE_REPOSITORY:-jamiefrenzel05-spec/Aegis}"
INSTALL=0

# Standalone Python (CPython 3.12) – pinned and checked by SHA-256
PYTHON_RELEASE="20261026"
PYTHON_VERSION="3.12.16"
case "$ARCH" in
  arm64)
    PYTHON_TRIPLE="aarch64-apple-darwin"
    PYTHON_SHA256="353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e" ;;
  x86_64)
    PYTHON_TRIPLE="x86_64-apple-darwin"
    PYTHON_SHA256="${AEGIS_PYTHON_SHA256_X86_64:-}" ;;
  *) echo "Unsupported processor: $ARCH" >&2; exit 1 ;;
esac
PYTHON_TARBALL="cpython-${PYTHON_VERSION}+${PYTHON_RELEASE}-${PYTHON_TRIPLE}-install_only_stripped.tar.gz"
PYTHON_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PYTHON_RELEASE}/${PYTHON_TARBALL//+/%2B}"

for arg in "$@"; do
  case "$arg" in
    --install) INSTALL=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

VERSION="${AEGIS_VERSION:-$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/aegis/__init__.py")}"
[ -n "$VERSION" ] || { echo "Version not found" >&2; exit 1; }
# Without these tools swiftc is only a stub that opens a dialog. The last line starting with ERROR: is what Ægis shows
if ! xcode-select -p >/dev/null 2>&1; then
  echo "ERROR: The Xcode Command Line Tools are missing – install them in the terminal with: xcode-select --install" >&2
  exit 1
fi
# Without Git (built from the source archive of the Pi or of GitHub): commit and time from aegis/STAND, the time is the
# build number
STAND_LINE="$(cat "$ROOT/aegis/STAND" 2>/dev/null || true)"
STAND_COMMIT="$(printf '%s' "$STAND_LINE" | cut -d' ' -f1 | cut -c1-7)"
STAND_TIME="$(printf '%s' "$STAND_LINE" | cut -s -d' ' -f2 | cut -d. -f1)"
COMMIT="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "${STAND_COMMIT:-unknown}")"
BUILD="$(git -C "$ROOT" rev-list --count HEAD 2>/dev/null || echo "${STAND_TIME:-1}")"
step() { printf '\n\033[1m▸ %s\033[0m\n' "$*"; }

step "Ægis $VERSION ($COMMIT) for $ARCH"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$CACHE"

step "Compiling the app (Swift)"
swiftc -swift-version 5 -O -whole-module-optimization \
  -target "${ARCH}-apple-macos13.0" \
  -o "$APP/Contents/MacOS/Aegis" "$HERE"/Sources/*.swift \
  -framework AppKit -framework WebKit -framework CryptoKit -framework UserNotifications

sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD/" -e "s#__REPOSITORY__#$REPOSITORY#" -e "s/__COMMIT__/$COMMIT/" \
  "$HERE/Resources/Info.plist" > "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null
printf 'APPL????' > "$APP/Contents/PkgInfo"
cp -R "$HERE/Resources/en.lproj" "$HERE/Resources/de.lproj" "$APP/Contents/Resources/"   # permission questions in both languages

step "App icon"
ICONSET="$CACHE/AppIcon.iconset"
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$HERE/Resources/AppIcon-1024.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double" "$HERE/Resources/AppIcon-1024.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
cp "$HERE/Resources/AppIcon-1024.png" "$APP/Contents/Resources/AppIcon.png"

step "Embedding Python $PYTHON_VERSION"
if [ ! -f "$CACHE/$PYTHON_TARBALL" ]; then
  curl -fL --retry 3 -o "$CACHE/$PYTHON_TARBALL.part" "$PYTHON_URL"
  mv "$CACHE/$PYTHON_TARBALL.part" "$CACHE/$PYTHON_TARBALL"
fi
if [ -n "$PYTHON_SHA256" ]; then
  echo "$PYTHON_SHA256  $CACHE/$PYTHON_TARBALL" | shasum -a 256 -c - >/dev/null \
    || { echo "The checksum of the Python runtime is wrong – stopping." >&2; rm -f "$CACHE/$PYTHON_TARBALL"; exit 1; }
else
  echo "Warning: no checksum known for $ARCH" >&2
fi
tar -xzf "$CACHE/$PYTHON_TARBALL" -C "$APP/Contents/Resources"   # → Resources/python
PY="$APP/Contents/Resources/python/bin/python3"
SITE="$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
STDLIB="$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["stdlib"])')"

step "Installing dependencies"
"$PY" -m pip install --quiet --disable-pip-version-check --no-cache-dir --only-binary=:all: --no-compile \
  -r "$ROOT/requirements.txt"

step "Embedding the Ægis backend"
rsync -a --exclude '__pycache__' --exclude '*.pyc' "$ROOT/aegis" "$SITE/"
"$PY" -I -B "$ROOT/desktop/stand.py" "$ROOT" "$SITE/aegis/STAND"

step "Tidying up and precompiling"
"$PY" -m pip uninstall --quiet --yes pip >/dev/null 2>&1 || true
# ensurepip stays: fine-tuning uses it to set up an environment of its own with mlx-lm on request (aegis/finetune).
rm -rf "$STDLIB"/{test,idlelib,tkinter,turtledemo,lib2to3,pydoc_data} \
       "$STDLIB"/../{tcl*,tk*,itcl*,thread*} \
       "$APP/Contents/Resources/python"/{include,share} \
       "$SITE"/watchfiles "$SITE"/watchfiles-*
find "$APP/Contents/Resources/python/bin" -mindepth 1 ! -name python3 ! -name 'python3.[0-9]*' -delete
find "$APP/Contents/Resources/python/bin" -name '*-config' -delete
rm -rf "$APP/Contents/Resources/python/lib/pkgconfig"
find "$APP/Contents/Resources/python" -type l ! -exec test -e {} \; -delete   # dangling links
find "$APP/Contents/Resources/python" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$APP/Contents/Resources/python" \( -name 'tests' -o -name 'test' \) -path '*/site-packages/*' -type d -prune -exec rm -rf {} +
# Fixed checksums instead of timestamps: the .pyc files stay valid after unpacking an update
"$PY" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$STDLIB" >/dev/null || true
"$PY" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash "$SITE" >/dev/null || true

step "Self-test of the embedded runtime"
"$PY" -I -B - <<'PY'
import sqlcipher3, aegis, aegis.desktop
from aegis.app import create_app  # noqa: F401 – all modules can be imported
connection = sqlcipher3.connect(":memory:")
version = connection.execute("PRAGMA cipher_version").fetchone()[0]
assert version.startswith("4."), version
connection.execute("PRAGMA key = \"x'" + "ab" * 32 + "'\"")
print(f"  Ægis {aegis.__version__}, SQLCipher {version} (AES-256), provider {connection.execute('PRAGMA cipher_provider').fetchone()[0]}")
PY

step "Signing (ad hoc)"
codesign --force --sign - --timestamp=none --identifier de.aegis.desktop "$APP"
codesign --verify --deep --strict "$APP"

step "Package for GitHub releases"
ZIP="$OUT/Aegis-macOS-$ARCH.zip"
rm -f "$ZIP" "$ZIP.sha256"
(cd "$OUT" && ditto -c -k --sequesterRsrc --keepParent "$APP_NAME.app" "$(basename "$ZIP")")
(cd "$OUT" && shasum -a 256 "$(basename "$ZIP")" > "$(basename "$ZIP").sha256")
du -sh "$APP" "$ZIP" | sed 's/^/  /'
echo "  $(cat "$ZIP.sha256")"

if [ "$INSTALL" = 1 ]; then
  step "Installing to /Applications"
  if pgrep -f "/Applications/$APP_NAME.app/Contents/MacOS/Aegis" >/dev/null; then
    echo "Ægis is running – please quit it first." >&2
    exit 1
  fi
  rm -rf "/Applications/$APP_NAME.app"
  ditto "$APP" "/Applications/$APP_NAME.app"
  echo "  /Applications/$APP_NAME.app"
fi
echo
echo "Done: $APP"
