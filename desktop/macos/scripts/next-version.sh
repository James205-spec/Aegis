#!/usr/bin/env bash
# Bestimmt die Version für das nächste Release der Mac-App.
#
#   git tag --list 'v*' | desktop/macos/scripts/next-version.sh 0.3.0
#
# Liest die vorhandenen Tags (v1.2.3, eines je Zeile) von stdin. Ist die Version aus aegis/__init__.py neuer
# als jedes Tag, wird sie veröffentlicht. Sonst die nächste Patch-Version nach dem höchsten Tag – so entsteht
# bei jedem Push auf main ein Release, auch wenn niemand die Versionsnummer von Hand erhöht hat.
set -euo pipefail

FILE_VERSION="${1:?Version aus aegis/__init__.py fehlt}"
[[ "$FILE_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Keine gültige Version: $FILE_VERSION" >&2; exit 1; }

highest="$(grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sed 's/^v//' | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1 || true)"
if [ -z "$highest" ]; then
  echo "$FILE_VERSION"
  exit 0
fi

newest="$(printf '%s\n%s\n' "$highest" "$FILE_VERSION" | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)"
if [ "$newest" = "$FILE_VERSION" ] && [ "$FILE_VERSION" != "$highest" ]; then
  echo "$FILE_VERSION"
else
  IFS=. read -r major minor patch <<<"$highest"
  echo "$major.$minor.$((patch + 1))"
fi
