"""„Build machen“ (scripts/build-machen.py): Version, Changelog, Freigabe-Tag und Push – mit echtem Git."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_machen", ROOT / "scripts" / "build-machen.py")
bm = importlib.util.module_from_spec(spec)
sys.modules["build_machen"] = bm
spec.loader.exec_module(bm)

ENV = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "Test",
       "GIT_COMMITTER_EMAIL": "t@example.org"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env=ENV).stdout.strip()


def commit(work: Path, message: str, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, ENV[key])
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "remote", "add", "origin", str(origin))
    commit(work, "Version 0.49.2", {
        "aegis/__init__.py": '"""Ægis."""\n\n__version__ = "0.49.2"\n',
        "CHANGELOG.md": "# Versionshinweise\n\nEinleitung.\n\n## 0.49.2 – 2026-11-21\n\n- Alt.\n",
    })
    git(work, "tag", "-a", "v0.40.0", "-m", "alt")
    git(work, "push", "-q", "origin", "main", "--tags")
    return origin, work


def run(work: Path, *args: str) -> int:
    return bm.main(["--root", str(work), *args])


def test_collected_commits_become_a_minor_release_with_tag(repo, capsys):
    origin, work = repo
    commit(work, "Agenten-Team erweitert", {"aegis/team.py": "x = 1\n"})
    commit(work, "OSINT fragt nach dem Ort", {"aegis/osint.py": "y = 2\n"})
    git(work, "push", "-q", "origin", "main")
    assert run(work) == 0, capsys.readouterr().err
    assert '__version__ = "0.50.0"' in (work / "aegis" / "__init__.py").read_text(encoding="utf-8")
    changelog = (work / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## 0.50.0 – " in changelog
    new_section = changelog.split("## 0.50.0")[1].split("## 0.49.2")[0]
    assert "Agenten-Team erweitert" in new_section and "OSINT fragt nach dem Ort" in new_section
    assert "Version 0.49.2" not in new_section  # nur, was seit der letzten Version dazukam
    # Commit und Tag liegen auf GitHub (hier: dem Ursprung)
    assert git(origin, "rev-parse", "v0.50.0^{commit}") == git(work, "rev-parse", "HEAD")
    assert git(origin, "log", "-1", "--format=%s", "main").startswith("Build 0.50.0")
    assert "Fertig: v0.50.0" in capsys.readouterr().out


def test_unreleased_section_becomes_the_version(repo):
    origin, work = repo
    text = (work / "CHANGELOG.md").read_text(encoding="utf-8").replace(
        "## 0.49.2", "## Unveröffentlicht\n\n- **Neu:** Coding-Agent.\n\n## 0.49.2")
    commit(work, "Coding-Agent", {"CHANGELOG.md": text})
    git(work, "push", "-q", "origin", "main")
    assert run(work, "--patch") == 0
    changelog = (work / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "Unveröffentlicht" not in changelog
    assert "## 0.49.3 – " in changelog and "- **Neu:** Coding-Agent." in changelog.split("## 0.49.2")[0]
    assert git(origin, "tag", "--list", "v0.49.3") == "v0.49.3"


def test_dry_run_changes_nothing(repo, capsys):
    _, work = repo
    commit(work, "Kleinigkeit", {"a.txt": "1"})
    git(work, "push", "-q", "origin", "main")
    head = git(work, "rev-parse", "HEAD")
    assert run(work, "--trocken") == 0
    assert "Freigabe 0.50.0" in capsys.readouterr().out
    assert git(work, "rev-parse", "HEAD") == head and git(work, "tag", "--list", "v0.50.0") == ""


def test_refuses_without_new_commits_or_with_local_changes(repo, capsys):
    origin, work = repo
    commit(work, "Neu", {"a.txt": "1"})
    git(work, "push", "-q", "origin", "main")
    assert run(work) == 0
    assert run(work) == 1  # derselbe Stand ist schon freigegeben
    assert "schon als v0.50.0 freigegeben" in capsys.readouterr().err
    (work / "a.txt").write_text("geändert", encoding="utf-8")
    assert run(work) == 1
    assert "nicht committete Änderungen" in capsys.readouterr().err


def test_refuses_when_behind_github(repo, tmp_path, capsys):
    origin, work = repo
    other = tmp_path / "anderer"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    commit(other, "Anderer Thread", {"b.txt": "2"})
    git(other, "push", "-q", "origin", "main")
    assert run(work) == 1
    assert "hinter origin/main" in capsys.readouterr().err


def test_explicit_version_must_be_new(repo, capsys):
    _, work = repo
    commit(work, "Neu", {"a.txt": "1"})
    git(work, "push", "-q", "origin", "main")
    assert run(work, "--version", "0.40.0") == 1
    assert "schon freigegeben" in capsys.readouterr().err
    assert run(work, "--version", "1.0.0") == 0
    assert git(work, "tag", "--points-at", "HEAD") == "v1.0.0"


def test_next_version_rules():
    assert bm.next_version((0, 49, 2), [(0, 40, 0)], False, None) == (0, 50, 0)
    assert bm.next_version((0, 49, 2), [(0, 40, 0)], True, None) == (0, 49, 3)
    assert bm.next_version((0, 50, 0), [(0, 50, 0)], True, None) == (0, 50, 1)
