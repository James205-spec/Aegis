#!/usr/bin/env python3
"""„Build machen“: aus den gesammelten Commits auf main eine Freigabe machen – ohne GitHub Actions.

Nur ausführen, wenn ausdrücklich ein Build gewünscht ist. Bis dahin sammeln sich Commits auf main, ohne Version
und ohne dass sich ein Gerät verändert (docs/builds.md).

Was passiert:
1. Neue Version bestimmen: standardmäßig die nächste Minor-Version (0.49.2 → 0.50.0), mit ``--patch`` die nächste
   Patch-Version, mit ``--version X.Y.Z`` genau diese.
2. CHANGELOG.md: Der Abschnitt „## Unveröffentlicht“ (dort sammeln Threads ihre Punkte) wird zu „## X.Y.Z – Datum“.
   Fehlt er, listet der neue Abschnitt die Commits seit der letzten Version.
3. ``__version__`` in aegis/__init__.py setzen, committen, Tag ``vX.Y.Z`` anlegen, main und Tag pushen.

Danach (ohne weiteres Zutun, ohne GitHub-Kosten):
- Der Pi sieht den Tag beim nächsten Selbst-Update (alle 15 Minuten) und installiert die Freigabe.
- Mac und PC sehen beim Pi die neue Freigabe, holen den Quellstand und bauen sich selbst (aegis/geraete_update.py).

    python3 scripts/build-machen.py               # Minor-Version
    python3 scripts/build-machen.py --patch       # nur Fehlerbehebungen
    python3 scripts/build-machen.py --trocken     # nur anzeigen, nichts ändern
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

VERSION_RE = re.compile(r'^__version__ = "(\d+)\.(\d+)\.(\d+)"$', re.M)
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
UNRELEASED_RE = re.compile(r"^## Unver(?:ö|oe)ffentlicht\s*$", re.M)


class BuildError(Exception):
    pass


def git(root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise BuildError(f"git {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def parse(version: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version.strip())
    if not match:
        raise BuildError(f"Ungültige Version „{version}“ (erwartet X.Y.Z).")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def fmt(version: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


def file_version(root: Path) -> tuple[int, int, int]:
    match = VERSION_RE.search((root / "aegis" / "__init__.py").read_text(encoding="utf-8"))
    if not match:
        raise BuildError("__version__ in aegis/__init__.py nicht gefunden.")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def tag_versions(root: Path) -> list[tuple[int, int, int]]:
    found = []
    for line in git(root, "tag", "--list", "v*").splitlines():
        match = TAG_RE.match(line.strip())
        if match:
            found.append((int(match.group(1)), int(match.group(2)), int(match.group(3))))
    return sorted(found)


def next_version(current: tuple[int, int, int], tags: list[tuple[int, int, int]], patch: bool,
                 explicit: str | None) -> tuple[int, int, int]:
    base = max([current, *tags])
    if explicit:
        wanted = parse(explicit)
        if wanted in tags:
            raise BuildError(f"Version {fmt(wanted)} ist schon freigegeben.")
        if wanted <= max(tags, default=(0, 0, 0)):
            raise BuildError(f"Version {fmt(wanted)} ist nicht neuer als die letzte Freigabe {fmt(max(tags))}.")
        return wanted
    if patch:
        return base[0], base[1], base[2] + 1
    return base[0], base[1] + 1, 0


def commits_since_last_version(root: Path) -> list[str]:
    """Commit-Betreffs seit der letzten Änderung an __version__ (Freigaben und frühere Versionssprünge)."""
    last = git(root, "log", "-1", "--format=%H", "-G", r"^__version__ = ", "--", "aegis/__init__.py", check=False)
    span = [f"{last}..HEAD"] if last else ["-n", "40"]
    lines = git(root, "log", "--no-merges", "--format=%s", *span).splitlines()
    return [line for line in lines if line.strip()][:40]


def update_changelog(text: str, version: str, today: str, fallback: list[str]) -> str:
    heading = f"## {version} – {today}"
    if re.search(rf"^## {re.escape(version)}\b", text, re.M):
        return text  # Abschnitt gibt es schon (von Hand geschrieben)
    if UNRELEASED_RE.search(text):
        return UNRELEASED_RE.sub(heading, text, count=1)
    body = "\n".join(f"- {line}" for line in fallback) or "- Kleinere Verbesserungen."
    section = f"{heading}\n\n{body}\n\n"
    match = re.search(r"^## ", text, re.M)
    if match:
        return text[:match.start()] + section + text[match.start():]
    return text.rstrip() + "\n\n" + section


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freigabe aus den gesammelten Commits auf main machen")
    parser.add_argument("--patch", action="store_true", help="nur die Patch-Version erhöhen (0.50.0 → 0.50.1)")
    parser.add_argument("--version", help="genau diese Version freigeben, z. B. 0.50.0")
    parser.add_argument("--trocken", action="store_true", help="nur anzeigen, was passieren würde")
    parser.add_argument("--ohne-push", action="store_true", help="Commit und Tag nur lokal anlegen")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--remote", default="origin")
    args = parser.parse_args(argv)
    root = Path(args.root)

    try:
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        if branch != "main":
            raise BuildError(f"Freigaben entstehen nur auf main (aktuell: {branch}).")
        if git(root, "status", "--porcelain", "--untracked-files=no"):
            raise BuildError("Es gibt nicht committete Änderungen – erst committen.")
        if not args.ohne_push:
            git(root, "fetch", "--quiet", "--tags", args.remote, "main")
            behind = git(root, "rev-list", "--count", f"HEAD..{args.remote}/main")
            if behind != "0":
                raise BuildError(f"main ist {behind} Commit(s) hinter {args.remote}/main – erst holen (git pull).")
        tags = tag_versions(root)
        current = file_version(root)
        version = fmt(next_version(current, tags, args.patch, args.version))
        head_tags = [t for t in git(root, "tag", "--points-at", "HEAD").splitlines() if TAG_RE.match(t)]
        if head_tags:
            raise BuildError(f"Dieser Stand ist schon als {head_tags[0]} freigegeben – seitdem gibt es nichts Neues.")
        today = dt.date.today().isoformat()
        changelog = root / "CHANGELOG.md"
        old_text = changelog.read_text(encoding="utf-8")
        new_text = update_changelog(old_text, version, today, commits_since_last_version(root))

        print(f"Freigabe {version} (bisher {fmt(current)}, letzte Freigabe "
              f"{fmt(max(tags)) if tags else 'keine'}).")
        if args.trocken:
            print("Trocken – nichts geändert.")
            return 0

        init = root / "aegis" / "__init__.py"
        init.write_text(VERSION_RE.sub(f'__version__ = "{version}"', init.read_text(encoding="utf-8"), count=1),
                        encoding="utf-8")
        changelog.write_text(new_text, encoding="utf-8")
        git(root, "add", "aegis/__init__.py", "CHANGELOG.md")
        git(root, "commit", "-q", "-m", f"Build {version}: Freigabe für Pi, Mac und PC")
        git(root, "tag", "-a", f"v{version}", "-m", f"Ægis {version}")
        if not args.ohne_push:
            git(root, "push", "--quiet", args.remote, "main")
            git(root, "push", "--quiet", args.remote, f"v{version}")
        print(f"Fertig: v{version}{'' if args.ohne_push else ' ist auf GitHub'}. Der Pi installiert die Freigabe "
              "beim nächsten Selbst-Update (spätestens in 15 Minuten), danach bauen sich Mac und PC selbst.")
        return 0
    except BuildError as exc:
        print(f"Abgebrochen: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
