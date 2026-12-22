"""Writes ``aegis/STAND`` for an app built from a Git clone: ``<commit> <commit time>``, so that Ægis knows what it is
made of and which newer state to look for. Called by desktop/macos/build.sh and desktop/windows/build-app.ps1.

A third word ``eigenbau`` marks what is not on GitHub's ``main`` (edited files, commits of one's own): Ægis then never
replaces the app without being asked, because the changes would be gone (aegis/geraete_update.py).

    python desktop/stand.py <folder of the clone> <file to write>
"""
import subprocess
import sys
from pathlib import Path

PARTS = ("aegis", "desktop", "requirements.txt")


def git(root: Path, *args: str) -> "str | None":
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def stand(root: Path) -> str:
    # Only the clone itself counts, not a repository somewhere above it (a home folder kept in Git)
    line = git(root, "log", "-1", "--format=%H %ct") if (root / ".git").exists() else None
    if not line:
        return ""
    published = git(root, "merge-base", "--is-ancestor", "HEAD", "refs/remotes/origin/main") is not None
    clean = git(root, "status", "--porcelain", "--", *PARTS) == ""
    return line if published and clean else f"{line} eigenbau"


def main(root: str, target: str) -> None:
    file = Path(target)
    if file.exists():  # built from a source archive, which brings its own
        return
    line = stand(Path(root))
    if line:
        file.write_text(line + "\n", encoding="utf-8")
    print(f"  {line or 'unbekannt (kein Git-Klon)'}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
