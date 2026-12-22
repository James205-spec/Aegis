"""Mac and PC without a server: the newest state comes straight from GitHub (aegis/github_stand.py).

GitHub is simulated from its documented answers; the source archive is a real ``git archive`` of a small repository,
in the shape GitHub serves it (one outer folder, the commit in the header)."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from aegis import geraete_update as gu
from aegis import github_stand as gs
from aegis import servertext

ROOT = Path(__file__).resolve().parents[1]
OLD = "a" * 40
BUILD = """#!/bin/bash
echo "Ægis $AEGIS_VERSION"
[ -n "${BAU_SCHEITERT:-}" ] && { echo "FEHLER: kaputt" >&2; exit 1; }
mkdir -p "$AEGIS_MAC_OUT/Ægis.app/Contents/MacOS"
"""


def git(root: Path, *args: str, when: float | None = None) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    if when:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = f"{int(when)} +0000"
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True, env=env).stdout.strip()


class Github:
    """A repository and the three addresses Ægis asks."""

    def __init__(self, root: Path):
        self.root, self.asked, self.status = root, [], 200
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        for name, text in {"desktop/macos/build.sh": BUILD, "desktop/windows/build-app.ps1": "param($Version)\n",
                           "requirements.txt": "fastapi\n", "CHANGELOG.md": "# Notes\n", "docs/big.md": "x\n",
                           ".gitignore": "aegis/STAND\n"}.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        self.push("1.0.0", time.time() - 3 * 86400)

    def push(self, version: str, when: float) -> str:
        (self.root / "aegis").mkdir(exist_ok=True)
        (self.root / "aegis" / "__init__.py").write_text(f'"""x"""\n__version__ = "{version}"\n')
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", version, when=when)
        self.version, self.when, self.commit = version, float(int(when)), git(self.root, "rev-parse", "HEAD")
        return self.commit

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        assert "authorization" not in request.headers
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "no"})
        path = request.url.path
        if path == f"/repos/{gs.REPOSITORY}/commits/main":
            date = datetime.fromtimestamp(self.when, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return httpx.Response(200, json={"sha": self.commit, "commit": {"committer": {"date": date}}})
        if path == f"/{gs.REPOSITORY}/{self.commit}/aegis/__init__.py":
            return httpx.Response(200, text=(self.root / "aegis" / "__init__.py").read_text())
        if path == f"/{gs.REPOSITORY}/tar.gz/{self.commit}":
            return httpx.Response(200, content=self.archive(self.commit))
        return httpx.Response(404)

    def archive(self, commit: str) -> bytes:
        return subprocess.run(["git", "-C", str(self.root), "archive", "--format=tar.gz", f"--prefix=Aegis-{commit}/", commit],
                              capture_output=True, check=True).stdout


def run_now(args, cwd, env=None):
    subprocess.run(args, cwd=cwd, env={**os.environ, **(env or {})}, check=False, timeout=60)
    return 4242


@pytest.fixture
def device(admin, tmp_path, monkeypatch):
    """A Mac on its own – never paired with anything."""
    hub = Github(tmp_path / "hub")
    monkeypatch.setattr(gs, "_client", lambda transport=None: httpx.Client(transport=httpx.MockTransport(hub)))
    monkeypatch.setattr(gu, "_pid_alive", lambda pid: True)
    app = tmp_path / "Applications" / "Ægis.app"
    (app / "Contents" / "Resources" / "python" / "bin").mkdir(parents=True)
    core = admin.app.state.core
    assert not core.sync.is_client()

    class D:
        pass

    d = D()
    d.hub, d.core, d.swaps, d.here = hub, core, [], {"commit": OLD, "zeit": time.time() - 9 * 86400}
    d.own, d.tools = False, ""

    def spawn(args, cwd, env=None):
        return d.swaps.append(args) or 1 if args[-1].endswith("tauschen.sh") else run_now(args, cwd, env)

    d.worker = gu.DeviceUpdater(core, kind="mac", spawn=spawn, executable=str(app / "Contents/Resources/python/bin/python3"),
                                stand=lambda: (d.here["commit"], d.here["zeit"]), own=lambda: d.own, tools=lambda: d.tools)
    d.later = lambda seconds: later(d.worker, seconds)
    return d


def later(worker, seconds: float) -> None:
    """Let time pass for everything the device remembers."""
    for name, keys in {gu.GITHUB_FILE: ("am",), gu.STATUS_FILE: ("zuletzt_aktualisiert", "geprueft_am")}.items():
        data = worker._read(name)
        for key in keys:
            if data.get(key):
                data[key] -= seconds
        if data.get("fehlgeschlagen"):
            data["fehlgeschlagen"]["am"] -= seconds
        worker._write(name, data)


def finish(device) -> None:
    """The swap script put the new app in place and started it."""
    device.here = {"commit": device.hub.commit, "zeit": device.hub.when}
    device.worker._write(gu.RESULT_FILE, {"zustand": "getauscht", "commit": device.hub.commit})
    device.worker.after_start()


# --- The whole way ------------------------------------------------------------------------------------------------------
def test_a_mac_without_a_server_updates_itself_from_github(device):
    worker = device.worker
    state = worker.tick()
    assert state["zustand"] == "baut" and state["quelle"] == "github" and state["gekoppelt"] is False
    src = worker.base / f"stand-{device.hub.commit[:7]}" / "src"
    assert (src / "aegis" / "STAND").read_text() == f"{device.hub.commit} {int(device.hub.when)}\n"
    assert (src / "desktop/macos/build.sh").stat().st_mode & 0o100 and not (src / "docs").exists()
    assert "Ægis 1.0.0" in (src.parent / "bau.log").read_text(encoding="utf-8")
    assert worker.tick()["zustand"] == "bereit"
    assert worker.tick()["zustand"] == "tauscht" and len(device.swaps) == 1
    finish(device)
    state = worker.tick()
    assert state["zustand"] == "aktuell" and "neuesten Stand" in state["meldung"]
    note = device.core.db.one("SELECT text FROM notifications ORDER BY id DESC LIMIT 1")["text"]
    assert "auf den neuesten Stand gebracht" in note and "Pi" not in note


def test_by_itself_at_most_once_a_day_and_never_a_fresh_commit(device):
    worker = device.worker
    worker.tick(), worker.tick(), worker.tick()
    finish(device)
    device.hub.push("1.1.0", time.time() - 3600)
    device.later(3600)
    state = worker.tick()
    assert state["zustand"] == "verfuegbar" and "Von selbst" in state["meldung"]  # visible, but waits
    device.later(24 * 3600)
    device.hub.push("1.2.0", time.time() - 60)
    assert worker.tick()["zustand"] == "verfuegbar"  # a minute old: more may follow
    device.hub.push("1.3.0", time.time() - 700)
    device.later(3600)
    assert worker.tick()["zustand"] == "baut" and worker.state["ziel"]["version"] == "1.3.0"


def test_the_button_does_not_wait(device):
    device.hub.push("1.1.0", time.time() - 30)
    assert device.worker.tick()["zustand"] == "verfuegbar"
    assert device.worker.start(requested=True)["zustand"] == "baut"


def test_on_request_only_mode_stays_on_request(device):
    device.worker.set_mode("von_hand")
    state = device.worker.tick()
    assert state["zustand"] == "verfuegbar" and "Von selbst" not in state["meldung"]


def test_an_app_with_changes_of_its_own_is_not_replaced_unasked(device):
    device.own = True
    state = device.worker.tick()
    assert state["zustand"] == "verfuegbar" and "nur auf Knopfdruck" in state["meldung"]
    assert device.worker.start(requested=True)["zustand"] == "baut"


def test_never_back_to_an_older_state(device):
    device.here = {"commit": "c" * 40, "zeit": time.time()}
    state = device.worker.tick()
    assert state["zustand"] == "aktuell" and "neueren Stand als auf GitHub" in state["meldung"]


# --- GitHub ---------------------------------------------------------------------------------------------------------------
def test_github_is_not_asked_all_the_time(device):
    device.worker.set_mode("von_hand")
    for _ in range(5):
        device.worker.refresh()
    assert len(device.hub.asked) == 2  # the commit and its version
    device.later(60)
    device.worker.refresh(fresh=True)  # "Jetzt nachsehen"
    assert len(device.hub.asked) == 4


@pytest.mark.parametrize("status,words", [(404, "nicht öffentlich"), (403, "keine weiteren Anfragen"), (500, "Fehler 500")])
def test_without_an_answer_it_does_not_claim_to_be_up_to_date(device, status, words):
    device.hub.status = status
    state = device.worker.tick()
    assert state["zustand"] == "unbekannt" and words in state["meldung"]
    assert not set("äöüß") & set(servertext.translate(state["meldung"], "en"))
    device.worker.tick()
    assert len(device.hub.asked) == 1  # a refusal is remembered as well
    device.hub.status = 200
    device.later(3600)
    assert device.worker.tick()["zustand"] == "baut"


def test_a_state_from_before_heals_itself(device):
    device.worker._write(gu.STATUS_FILE, {"zustand": "nicht_gekoppelt", "meldung": "… Updates kommen über den Pi."})
    assert device.worker.status()["zustand"] == "unbekannt" and device.worker.status()["meldung"] == ""
    assert device.worker.tick()["zustand"] == "baut"


def test_an_archive_of_another_commit_is_thrown_away(device, monkeypatch):
    first = device.hub.commit
    device.hub.push("1.1.0", time.time() - 3600)
    real = device.hub.archive
    monkeypatch.setattr(device.hub, "archive", lambda commit: real(first))
    state = device.worker.tick()
    assert state["zustand"] == "fehler" and "nicht zum erwarteten Commit" in state["meldung"]
    assert not list(device.worker.base.glob("stand-*/src"))


def test_a_cut_off_download_changes_nothing(device, monkeypatch):
    real = device.hub.archive
    monkeypatch.setattr(device.hub, "archive", lambda commit: real(commit)[:-200])
    assert device.worker.tick()["zustand"] == "fehler"


# --- Missing tools, failures ------------------------------------------------------------------------------------------------
def test_missing_build_tools_are_named_and_reported_once(device):
    device.tools = "Zum Bauen fehlen die Xcode Command Line Tools."
    state = device.worker.tick()
    assert state["zustand"] == "fehler" and "Xcode" in state["meldung"] and state["naechster_versuch"]
    assert not any("tar.gz" in url for url in device.hub.asked)  # nothing is downloaded in vain
    for number in range(3):  # main moves on, the cause stays
        device.hub.push(f"1.{number + 1}.0", time.time() - 3600)
        device.later(2 * 86400)
        assert device.worker.tick()["zustand"] == "fehler"
    assert device.worker.state["fehlgeschlagen"]["versuche"] == 4
    assert device.core.db.val("SELECT count(*) FROM notifications WHERE text LIKE '%Xcode%'") == 1
    device.tools = ""
    device.later(2 * 86400)
    assert device.worker.tick()["zustand"] == "baut"


def test_a_new_commit_does_not_restart_a_failing_build_at_once(device, monkeypatch):
    monkeypatch.setenv("BAU_SCHEITERT", "1")
    device.worker.tick()
    assert device.worker.tick()["zustand"] == "fehler"
    device.hub.push("1.1.0", time.time() - 660)
    data = device.worker._read(gu.GITHUB_FILE)
    device.worker._write(gu.GITHUB_FILE, {**data, "am": data["am"] - 3600})
    assert device.worker.tick()["zustand"] == "verfuegbar"  # first retry after ten minutes
    device.later(660)
    assert device.worker.tick()["zustand"] == "baut"


# --- With a server ------------------------------------------------------------------------------------------------------------
def test_a_server_comes_first_and_github_only_if_it_has_no_source(device, monkeypatch):
    from aegis.sync import SyncError

    answer = {"freigabe": {"commit": "d" * 40, "stand": "ddddddd", "zeit": time.time() - 60, "version": "2.0.0"}}
    monkeypatch.setattr(type(device.core.sync), "is_client", lambda self: True)
    monkeypatch.setattr(type(device.core.sync), "remote", lambda self, *a, **k: answer)
    device.worker.set_mode("von_hand")
    state = device.worker.check()
    assert state["quelle"] == "pi" and state["freigabe"]["version"] == "2.0.0" and not device.hub.asked

    def down(self, *a, **k):
        raise SyncError("aus", 503)

    monkeypatch.setattr(type(device.core.sync), "remote", down)
    assert "Pi nicht erreichbar" in device.worker.check()["meldung"] and not device.hub.asked  # only away for a moment
    monkeypatch.setattr(type(device.core.sync), "remote", lambda self, *a, **k: {"freigabe": None})  # Docker server
    state = device.worker.check()
    assert state["quelle"] == "github" and state["freigabe"]["commit"] == device.hub.commit


# --- What an app built from a clone knows about itself ------------------------------------------------------------------------
def test_stand_py_records_the_clone_and_marks_changes(tmp_path):
    hub = Github(tmp_path / "hub")
    clone, target = tmp_path / "clone", tmp_path / "STAND"
    git(tmp_path, "clone", "-q", str(hub.root), str(clone))

    def stand() -> list[str]:
        target.unlink(missing_ok=True)
        subprocess.run([sys.executable, "-I", str(ROOT / "desktop" / "stand.py"), str(clone), str(target)], check=True,
                       capture_output=True)
        return target.read_text().split()

    assert stand() == [hub.commit, str(int(hub.when))]
    (clone / "docs" / "big.md").write_text("other\n")
    assert len(stand()) == 2  # not part of the app
    (clone / "aegis" / "__init__.py").write_text('__version__ = "1.0.0"  # mine\n')
    assert stand()[2] == gu.OWN_BUILD
    git(clone, "commit", "-qam", "mine")
    assert stand()[2] == gu.OWN_BUILD  # clean, but not on GitHub's main
    target.write_text("kept\n")
    subprocess.run([sys.executable, "-I", str(ROOT / "desktop" / "stand.py"), str(clone), str(target)], check=True)
    assert target.read_text() == "kept\n"


def test_own_build_reads_the_third_word(tmp_path, monkeypatch):
    monkeypatch.setattr(gu, "STAND_FILE", tmp_path / "STAND")
    for text, own in {f"{OLD} 1700000000": False, f"{OLD} 1700000000 eigenbau": True, "": False}.items():
        (tmp_path / "STAND").write_text(text)
        assert gu.own_build() is own
    (tmp_path / "STAND").write_text(f"{OLD} 1700000000 eigenbau")
    assert gu.own_stand() == OLD and gu.own_stand_time() == 1700000000.0


def test_both_build_scripts_record_the_state_and_find_their_tools():
    mac = (ROOT / "desktop/macos/build.sh").read_text()
    windows = (ROOT / "desktop/windows/build-app.ps1").read_text(encoding="utf-8")
    assert "desktop/stand.py" in mac and "desktop\\stand.py" in windows
    assert "ERROR: The Xcode Command Line Tools are missing" in mac
    assert "$InnoSha256 = '" in windows and "/CURRENTUSER" in windows


def test_the_mac_app_does_not_ask_new_users_for_a_token():
    source = (ROOT / "desktop/macos/Sources/AppDelegate.swift").read_text()
    assert "if options.updateAPI != nil { updater.scheduleAutomaticChecks() }" in source
    assert "Update-Zugang" not in source


def test_the_source_archive_stays_small():
    """Pictures, videos and tests stay out of what GitHub packs – every update downloads it."""
    rules = (ROOT / ".gitattributes").read_text()
    for folder in ("/docs/screenshots", "/docs/media", "/tests", "/e2e"):
        assert any(line.split() == [folder, "export-ignore"] for line in rules.splitlines()), folder
    # … but nothing the build or the Docker installation needs
    assert not any(line.startswith(("/aegis", "/desktop", "/deploy", "/requirements", "/Dockerfile")) for line in rules.splitlines())
