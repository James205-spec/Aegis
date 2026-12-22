#!/usr/bin/env bash
# Kompiliert die Mac-App (ohne Python) und führt die Tests der Update-Logik und des Ægis-Ordners aus. Braucht nur swiftc.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mktemp -d "${TMPDIR:-/tmp}/aegis-swift.XXXXXX")"
trap 'rm -rf "$OUT"' EXIT
ARCH="$(uname -m)"
swiftc -swift-version 5 -target "${ARCH}-apple-macos13.0" -warnings-as-errors \
  -o "$OUT/Aegis" "$HERE"/Sources/*.swift -framework AppKit -framework WebKit -framework UserNotifications
echo "✓ App kompiliert ohne Warnungen"
swiftc -swift-version 5 -target "${ARCH}-apple-macos13.0" \
  -o "$OUT/update-tests" "$HERE/Sources/Language.swift" "$HERE/Sources/UpdateCore.swift" "$HERE/Sources/DropFolder.swift" "$HERE/Sources/ServerAddress.swift" "$HERE/Tests/main.swift"
"$OUT/update-tests"
