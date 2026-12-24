"""Selbst-Update auf dem Pi (deploy/selbst_update.py): echtes Git (Ursprung, Klon – auch flach), nachgestellter
Installer und Dienst. Den kompletten Weg mit systemd und echtem install.sh prüft deploy/test-selbst-update.sh."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("selbst_update", ROOT / "deploy" / "selbst_update.py")
su = importlib.util.module_from_spec(spec)
sys.modules["selbst_update"] = su
spec.loader.exec_module(su)

HOUR = 3600


def git(cwd: Path, *args: str, when: float | None = None) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "Test",
           "GIT_COMMITTER_EMAIL": "t@example.org"}
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"@{int(when)} +0000"
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


class Repo:
    """Ursprung (wie GitHub) und ein Arbeitsklon, aus dem neue Versionen gepusht werden."""

    def __init__(self, tmp: Path):
        self.origin = tmp / "origin.git"
        self.work = tmp / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.work)], check=True)
        git(self.work, "remote", "add", "origin", str(self.origin))
        (self.work / "deploy").mkdir()
        (self.work / "deploy" / "install.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        (self.work / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
        (self.work / "docs").mkdir()
        self.release("0.33.1", when=time.time() - 5 * HOUR)

    def tag(self, version: str) -> None:
        """„Build machen“: Freigabe-Tag auf den aktuellen Stand."""
        git(self.work, "tag", "-a", f"v{version}", "-m", f"Ægis {version}")
        git(self.work, "push", "-q", "origin", f"v{version}")

    def release(self, version: str, when: float | None = None, broken: bool = False, extra: str = "") -> str:
        pkg = self.work / "aegis"
        pkg.mkdir(exist_ok=True)
        (pkg / "__init__.py").write_text(f'"""Ægis."""\n\n__version__ = "{version}"\n', encoding="utf-8")
        marker = pkg / "KAPUTT"
        if broken:
            marker.write_text("startet nicht", encoding="utf-8")
        else:
            marker.unlink(missing_ok=True)
        if extra:
            (self.work / "docs" / f"{version}.md").write_text(extra, encoding="utf-8")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", f"Version {version}", when=when or time.time() - HOUR)
        git(self.work, "push", "-q", "origin", "main")
        return git(self.work, "rev-parse", "HEAD")


class FakeHost(su.Host):
    """Dienst, Installer und Uhr nachgestellt; Git echt."""

    def __init__(self, conf, prefix: Path, data: Path):
        super().__init__(conf)
        self.prefix, self.data = prefix, data
        self.clock = time.time()
        self.busy_reasons: list[str] = []
        self.installs = 0
        self.calls: list[tuple] = []
        self.active = True
        self.crash_restarts = 0

    def now(self):
        return self.clock

    def sleep(self, seconds):
        self.clock += seconds

    def systemctl(self, *args):
        self.calls.append(args)
        if args[0] == "stop":
            self.active = False
        if args[0] in ("start", "restart"):
            self.active = True
        return subprocess.CompletedProcess(args, 0, "", "")

    def is_active(self):
        return self.active and not self._broken()

    def restarts(self):
        return self.crash_restarts

    def next_check(self):
        return self.clock + 900

    def _broken(self):
        return (self.prefix / "app" / "aegis" / "KAPUTT").exists()

    def health(self):
        if not self.active or self._broken():
            return None
        text = (self.prefix / "app" / "aegis" / "__init__.py").read_text(encoding="utf-8")
        return {"status": "ok", "version": su.parse_version(text)}

    def busy(self):
        return list(self.busy_reasons)

    def journal(self, lines=25):
        return "Traceback (most recent call last):\nRuntimeError: kaputt"

    def install(self, src, env, timeout):
        """Macht, was install.sh --auto tut: Sicherung, Programm tauschen (alte Fassung bleibt als app.alt),
        Dienst neu starten. Die neue Fassung „migriert“ dabei die Datenbank."""
        self.installs += 1
        backup = Path(env["AEGIS_SICHERUNG"])
        shutil.rmtree(backup, ignore_errors=True)
        (backup / "daten" / "kb").mkdir(parents=True)
        self.systemctl("stop", "aegis.service")
        shutil.copy2(self.data / "aegis.db", backup / "daten" / "aegis.db")
        shutil.copy2(self.data / "kb" / "k1.db", backup / "daten" / "kb" / "k1.db")
        (backup / "fertig").touch()
        app, old = self.prefix / "app", self.prefix / "app.alt"
        shutil.rmtree(old, ignore_errors=True)
        app.rename(old)
        shutil.copytree(Path(src) / "aegis", app / "aegis")
        shutil.copy2(Path(src) / "requirements.txt", app / "requirements.txt")
        (app / "COMMIT").write_text(git(Path(src), "rev-parse", "HEAD") + "\n", encoding="utf-8")
        (self.data / "aegis.db").write_text("migriert von der neuen Version", encoding="utf-8")
        self.systemctl("restart", "aegis.service")
        return subprocess.CompletedProcess(["install.sh"], 0, "✓ Ægis läuft.\n", "")


@pytest.fixture
def pi(tmp_path):
    repo = Repo(tmp_path)
    src = tmp_path / "klon"
    subprocess.run(["git", "clone", "-q", str(repo.origin), str(src)], check=True)
    prefix, data = tmp_path / "opt", tmp_path / "data"
    (data / "kb").mkdir(parents=True)
    (data / "aegis.db").write_text("Datenbank 0.33.1", encoding="utf-8")
    (data / "kb" / "k1.db").write_text("Wissen", encoding="utf-8")
    shutil.copytree(src / "aegis", prefix / "app" / "aegis")
    shutil.copy2(src / "requirements.txt", prefix / "app" / "requirements.txt")
    (prefix / "app" / "COMMIT").write_text(git(src, "rev-parse", "HEAD"), encoding="utf-8")
    (data / "selbst-update").mkdir()

    class Pi:
        pass

    p = Pi()
    p.repo, p.src, p.prefix, p.data, p.tmp = repo, src, prefix, data, tmp_path
    p.conf = {**su.DEFAULTS, "SRC": str(src), "PREFIX": str(prefix), "DATA": str(data),
              "STATE_DIR": str(tmp_path / "state"), "CONF_DIR": str(tmp_path / "etc"), "SETTLE_SEC": "5",
              "QUELLE": "zweig"}  # Standard: jedem Commit folgen; Freigaben (QUELLE=freigabe) siehe unten
    p.host = FakeHost(p.conf, prefix, data)

    def run(requested=False, **conf):
        p.conf.update(conf)
        return su.Updater(p.conf, p.host).run(requested=requested)

    p.run = run
    p.status = lambda: json.loads((data / "selbst-update" / "status.json").read_text(encoding="utf-8"))
    p.running = lambda: su.parse_version((prefix / "app" / "aegis" / "__init__.py").read_text(encoding="utf-8"))
    return p


def test_nothing_to_do_when_up_to_date(pi):
    result = pi.run()
    assert result["zustand"] == "aktuell"
    assert pi.host.installs == 0
    status = pi.status()
    assert status["installiert"]["version"] == "0.33.1"
    assert status["naechste_pruefung"] and status["zweig"] == "main"
    mode = stat.S_IMODE((pi.data / "selbst-update" / "status.json").stat().st_mode)
    assert mode == 0o640


def test_new_version_is_installed_and_recorded(pi):
    new = pi.repo.release("0.34.0")
    result = pi.run()
    assert result["zustand"] == "aktualisiert", result
    assert pi.running() == "0.34.0"
    assert git(pi.src, "rev-parse", "HEAD") == new  # Klon auf neuem Stand: ein „install.sh“ von Hand passt dazu
    status = pi.status()
    assert status["letztes_update"]["von"] == "0.33.1" and status["letztes_update"]["auf"] == "0.34.0"
    assert status["verlauf"][0]["art"] == "aktualisiert" and "0.33.1 → 0.34.0" in status["verlauf"][0]["text"]
    assert ("restart", "aegis.service") in pi.host.calls
    assert pi.run()["zustand"] == "aktuell"  # beim nächsten Mal nichts zu tun
    assert pi.host.installs == 1


def test_fresh_commits_get_time_to_settle(pi):
    pi.repo.release("0.34.0", when=pi.host.clock - 60)
    assert pi.run()["zustand"] == "wartet"
    assert "ganz frisch" in pi.status()["meldung"]
    assert pi.host.installs == 0
    pi.host.clock += 11 * 60
    assert pi.run()["zustand"] == "aktualisiert"


def test_check_now_skips_the_waiting_time(pi):
    pi.repo.release("0.34.0", when=pi.host.clock - 60)
    (pi.data / "selbst-update" / "anfordern").write_text("1", encoding="utf-8")
    assert pi.run()["zustand"] == "aktualisiert"
    assert not (pi.data / "selbst-update" / "anfordern").exists()  # Anforderung verbraucht


def test_waits_while_aegis_is_busy_but_not_forever(pi):
    pi.repo.release("0.34.0")
    pi.host.busy_reasons = ["eine Antwort wird geschrieben"]
    assert pi.run()["zustand"] == "wartet"
    assert "eine Antwort wird geschrieben" in pi.status()["meldung"]
    pi.host.clock += 2 * HOUR
    assert pi.run()["zustand"] == "wartet"
    pi.host.clock += 5 * HOUR  # länger als MAX_DELAY_H: dann trotzdem
    assert pi.run()["zustand"] == "aktualisiert"


def test_broken_version_is_rolled_back_and_skipped(pi):
    old_head = git(pi.src, "rev-parse", "HEAD")
    bad = pi.repo.release("0.34.0", broken=True)
    result = pi.run()
    assert result["zustand"] == "zurueckgerollt", result
    assert pi.running() == "0.33.1"
    assert (pi.data / "aegis.db").read_text(encoding="utf-8") == "Datenbank 0.33.1"  # Sicherung zurückgespielt
    assert git(pi.src, "rev-parse", "HEAD") == old_head  # Klon wieder auf dem guten Stand
    assert pi.host.active
    status = pi.status()
    assert status["fehlgeschlagen"]["version"] == "0.34.0"
    assert "antwortet nach dem Neustart nicht" in status["fehlgeschlagen"]["fehler"]
    assert "RuntimeError" in status["fehlgeschlagen"]["protokoll"]
    assert status["verlauf"][0]["art"] == "zurueckgerollt"
    # Die fehlerhafte Version wird nicht ständig versucht – aber nach einer und nach sechs Stunden noch einmal
    # (oft war nur das Netz beim Laden der Pakete weg), danach erst wieder mit einem neueren Stand
    pi.host.clock += HOUR / 2
    result = pi.run()
    assert result["zustand"] == "zurueckgerollt" and "noch einmal" in result["meldung"]
    assert result["naechster_versuch"] and pi.host.installs == 1
    pi.host.clock += HOUR
    assert pi.run()["zustand"] == "zurueckgerollt" and pi.host.installs == 2
    assert pi.status()["fehlgeschlagen"]["versuche"] == 2
    pi.host.clock += 2 * HOUR
    assert pi.run()["zustand"] == "zurueckgerollt" and pi.host.installs == 2
    pi.host.clock += 5 * HOUR
    assert pi.run()["zustand"] == "zurueckgerollt" and pi.host.installs == 3
    pi.host.clock += 48 * HOUR
    result = pi.run()
    assert result["zustand"] == "zurueckgerollt" and "bis eine neuere Version" in result["meldung"]
    assert pi.host.installs == 3
    assert git(pi.src, "rev-parse", "HEAD") == old_head and bad
    # … eine reparierte, neuere schon
    pi.repo.release("0.34.1", when=pi.host.clock - HOUR)
    assert pi.run()["zustand"] == "aktualisiert"
    assert pi.running() == "0.34.1"
    assert pi.status()["fehlgeschlagen"] is None


def test_crash_loop_after_start_counts_as_failure(pi):
    pi.repo.release("0.34.0")
    original = pi.host.health

    def health_then_crash():
        result = original()
        if result and result["version"] == "0.34.0" and pi.host.clock > pi.host.started + 3:
            pi.host.crash_restarts = 3  # systemd startet den Dienst immer wieder neu
        return result

    pi.host.started = pi.host.clock
    pi.host.health = health_then_crash
    pi.host.sleep = lambda s: setattr(pi.host, "clock", pi.host.clock + s) or health_then_crash()
    result = pi.run()
    assert result["zustand"] == "zurueckgerollt"
    assert "immer wieder neu" in pi.status()["fehlgeschlagen"]["fehler"]
    assert pi.running() == "0.33.1"


def test_failed_installer_keeps_the_old_version_running(pi):
    pi.repo.release("0.34.0")

    def failing_install(src, env, timeout):
        pi.host.installs += 1
        pi.host.systemctl("stop", "aegis.service")  # wie nach der Sicherung
        return subprocess.CompletedProcess(["install.sh"], 1, "", "✗ Zu wenig Platz für die Sicherung der Datenbanken")

    pi.host.install = failing_install
    result = pi.run()
    assert result["zustand"] == "zurueckgerollt"
    assert "Zu wenig Platz" in pi.status()["fehlgeschlagen"]["fehler"]
    assert pi.running() == "0.33.1" and pi.host.active  # Dienst läuft wieder


def test_local_changes_in_the_clone_are_set_aside(pi):
    """Bis 0.64 hielten lokale Änderungen im Klon das Selbst-Update für immer an. Jetzt kommen sie in git stash."""
    pi.repo.release("0.34.0")
    (pi.src / "requirements.txt").write_text("von Hand geändert\n", encoding="utf-8")
    result = pi.run()
    assert result["zustand"] == "aktualisiert", result
    assert pi.running() == "0.34.0" and pi.host.installs == 1
    assert "beiseitegelegt" in git(pi.src, "stash", "list")  # nichts geht verloren
    assert any("beiseitegelegt" in item["text"] for item in pi.status()["verlauf"])


def test_stale_git_lock_does_not_stop_updates(pi):
    """Ein abgebrochener Git-Aufruf hinterlässt index.lock – danach scheiterte jedes Update an „File exists“."""
    pi.repo.release("0.34.0")
    lock = pi.src / ".git" / "index.lock"
    lock.write_text("", encoding="utf-8")
    old = time.time() - 3600
    os.utime(lock, (old, old))
    assert pi.run()["zustand"] == "aktualisiert"
    assert not lock.exists()
    fresh = pi.src / ".git" / "index.lock"  # eine frische Sperre (Git läuft gerade) bleibt unangetastet
    fresh.write_text("", encoding="utf-8")
    pi.run()
    assert fresh.exists()


class Killed(Exception):
    """Der Lauf endet mittendrin – wie bei Stromausfall oder Zeitüberschreitung von systemd."""


def _interrupt_install(pi, after_swap=True):
    original = pi.host.install

    def install(src, env, timeout):
        if after_swap:
            original(src, env, timeout)
        raise Killed("mitten im Update beendet")

    pi.host.install = install
    return original


def test_interrupted_update_that_runs_fine_counts_as_success(pi):
    pi.repo.release("0.34.0")
    original = _interrupt_install(pi)
    result = pi.run()
    assert result["zustand"] == "fehler" and "Killed" in result["meldung"]  # nicht still verschluckt
    pi.host.install = original
    result = pi.run()
    assert result["zustand"] == "aktualisiert" and pi.running() == "0.34.0"
    assert "unterbrochen" in pi.status()["verlauf"][0]["text"]
    assert pi.run()["zustand"] == "aktuell"


def test_interrupted_broken_update_is_rolled_back(pi):
    pi.repo.release("0.34.0", broken=True)
    original = _interrupt_install(pi)
    pi.run()
    assert not pi.host.health()  # die kaputte Fassung liegt schon an ihrem Platz
    pi.host.install = original
    result = pi.run()
    assert result["zustand"] == "zurueckgerollt" and "unterbrochen" in result["meldung"]
    assert pi.running() == "0.33.1" and pi.host.health()
    assert (pi.data / "aegis.db").read_text(encoding="utf-8") == "Datenbank 0.33.1"


def test_missing_app_dir_is_restored(pi):
    """Stromausfall genau zwischen den beiden mv in install.sh: app fehlt, app.alt ist da."""
    (pi.prefix / "app").rename(pi.prefix / "app.alt")
    result = pi.run()
    assert (pi.prefix / "app" / "aegis").is_dir() and result["zustand"] == "aktuell"
    assert ("start", "aegis.service") in pi.host.calls


def test_unknown_installed_stand_installs_from_the_clone(pi):
    """Von Hand aus einem Archiv installiert (kein COMMIT): früher hielt sich der Pi für aktuell."""
    (pi.prefix / "app" / "COMMIT").unlink()
    assert pi.run()["zustand"] == "aktualisiert"
    assert (pi.prefix / "app" / "COMMIT").exists()


def test_unexpected_errors_end_up_in_the_status(pi, monkeypatch):
    monkeypatch.setattr(su.Updater, "installed", lambda self: (_ for _ in ()).throw(ValueError("kaputte Datei")))
    result = pi.run()
    assert result["zustand"] == "fehler" and "ValueError" in result["meldung"]
    assert pi.status()["fehler_seit"]


def test_unreachable_github_changes_nothing(pi):
    git(pi.src, "remote", "set-url", "origin", str(pi.tmp / "gibt-es-nicht.git"))
    result = pi.run()
    assert result["zustand"] == "fehler"
    assert "GitHub nicht erreichbar" in result["meldung"]
    assert pi.running() == "0.33.1" and pi.host.installs == 0


def test_pause_and_explicit_request(pi):
    pi.repo.release("0.34.0")
    (pi.data / "selbst-update" / "pausiert").write_text("1", encoding="utf-8")
    assert pi.run()["zustand"] == "pausiert"
    assert pi.host.installs == 0
    assert pi.run(requested=True)["zustand"] == "aktualisiert"  # „Jetzt suchen“ gilt auch im Pausenmodus


def test_switched_off(pi):
    pi.repo.release("0.34.0")
    assert pi.run(AUTO_UPDATE="0")["zustand"] == "aus"
    assert pi.host.installs == 0


def test_status_never_follows_planted_links(pi):
    victim = pi.tmp / "wichtig.txt"
    victim.write_text("unverändert", encoding="utf-8")
    (pi.data / "selbst-update" / "status.json").symlink_to(victim)
    pi.run()
    assert victim.read_text(encoding="utf-8") == "unverändert"
    assert not (pi.data / "selbst-update" / "status.json").is_symlink()
    # Auch ein als Link untergeschobener Ordner wird ersetzt statt beschrieben
    shutil.rmtree(pi.data / "selbst-update")
    elsewhere = pi.tmp / "anderswo"
    elsewhere.mkdir()
    (pi.data / "selbst-update").symlink_to(elsewhere)
    pi.run()
    assert not list(elsewhere.iterdir())
    assert (pi.data / "selbst-update").is_dir() and not (pi.data / "selbst-update").is_symlink()


def test_shallow_clone_fetches_only_what_is_new(pi):
    shutil.rmtree(pi.src)
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{pi.repo.origin}", str(pi.src)], check=True)
    assert git(pi.src, "rev-parse", "--is-shallow-repository") == "true"
    new = pi.repo.release("0.34.0", extra="neue Doku")
    assert pi.run()["zustand"] == "aktualisiert"
    assert git(pi.src, "rev-parse", "HEAD") == new
    assert git(pi.src, "rev-parse", "--is-shallow-repository") == "true"  # bleibt flach
    assert git(pi.src, "rev-list", "--count", "HEAD") == "1"
    assert pi.running() == "0.34.0"
    assert (pi.src / "docs" / "0.34.0.md").exists()


def test_a_second_run_waits_for_the_first(pi):
    import fcntl

    state = Path(pi.conf["STATE_DIR"])
    state.mkdir(parents=True, exist_ok=True)
    with open(state / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert pi.run()["zustand"] == "laeuft"
    assert pi.host.installs == 0


def test_conf_file_is_read(tmp_path):
    path = tmp_path / "update.conf"
    path.write_text("# Kommentar\nSRC=/mnt/ssd/aegis\nBRANCH=main\nPORT=8000\n", encoding="utf-8")
    conf = su.read_conf(path)
    assert conf["SRC"] == "/mnt/ssd/aegis" and conf["BRANCH"] == "main" and conf["COOLDOWN_MIN"] == "10"


# --- Freigaben (QUELLE=freigabe, nur auf Wunsch) -----------------------------------------------------------------------
def test_default_source_follows_branch():
    assert su.DEFAULTS["QUELLE"] == "zweig"


def test_release_mode_ignores_plain_commits(pi):
    pi.repo.release("0.34.0")  # nur auf main, kein Tag
    result = pi.run(QUELLE="freigabe")
    assert result["zustand"] == "aktuell", result
    assert pi.host.installs == 0 and pi.running() == "0.33.1"
    assert "Build machen" in pi.status()["meldung"] and pi.status()["quelle"] == "freigabe"


def test_release_mode_installs_a_new_tag_without_waiting(pi):
    pi.repo.release("0.34.0", when=pi.host.clock - 30)
    pi.repo.tag("0.34.0")
    later = pi.repo.release("0.34.1-entwurf", when=pi.host.clock - 20)  # danach weitergearbeitet: bleibt draußen
    result = pi.run(QUELLE="freigabe")
    assert result["zustand"] == "aktualisiert", result  # keine 10 Minuten Abkühlzeit für Freigaben
    assert pi.running() == "0.34.0"
    assert git(pi.src, "rev-parse", "HEAD") != later
    assert git(pi.src, "tag", "--points-at", "HEAD") == "v0.34.0"  # install.sh erkennt daran die Freigabe
    assert pi.run(QUELLE="freigabe")["zustand"] == "aktuell"
    assert pi.host.installs == 1


def test_release_mode_never_goes_back_to_an_older_tag(pi):
    pi.repo.tag("0.33.1")
    pi.repo.release("0.40.0")
    pi.repo.tag("0.40.0")
    assert pi.run(QUELLE="freigabe")["zustand"] == "aktualisiert"
    # Ein alter Tag (z. B. v0.33.1) ist nie neuer als das Installierte
    assert pi.run(QUELLE="freigabe")["zustand"] == "aktuell"
    assert pi.running() == "0.40.0"


def test_release_mode_waits_while_busy(pi):
    pi.repo.release("0.34.0")
    pi.repo.tag("0.34.0")
    pi.host.busy_reasons = ["ein Training läuft auf diesem Gerät"]
    assert pi.run(QUELLE="freigabe")["zustand"] == "wartet"
    pi.host.busy_reasons = []
    assert pi.run(QUELLE="freigabe")["zustand"] == "aktualisiert"


def test_release_mode_skips_a_broken_release(pi):
    pi.repo.release("0.34.0", broken=True)
    pi.repo.tag("0.34.0")
    assert pi.run(QUELLE="freigabe")["zustand"] == "zurueckgerollt"
    assert pi.run(QUELLE="freigabe")["zustand"] == "zurueckgerollt"
    assert pi.host.installs == 1
    pi.repo.release("0.34.1")
    pi.repo.tag("0.34.1")
    assert pi.run(QUELLE="freigabe")["zustand"] == "aktualisiert"
    assert pi.running() == "0.34.1"


def test_release_mode_with_a_shallow_clone(pi, tmp_path):
    shallow = tmp_path / "flach"
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{pi.repo.origin}", str(shallow)], check=True)
    pi.repo.release("0.34.0")
    pi.repo.tag("0.34.0")
    assert pi.run(QUELLE="freigabe", SRC=str(shallow))["zustand"] == "aktualisiert"
    assert git(shallow, "rev-parse", "--is-shallow-repository") == "true"
    assert git(shallow, "tag", "--points-at", "HEAD") == "v0.34.0"


def test_version_key():
    assert su.version_key("0.50.0") > su.version_key("0.49.12")
    assert su.version_key("") < su.version_key("0.0.1")


def _update_src_block(tmp_path: Path, src: Path, conf: Path, autoupdate: str = "1") -> dict[str, str]:
    """Der Block aus install.sh, der entscheidet, aus welchem Klon sich der Pi aktualisiert."""
    text = (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
    block = text[text.index('UPDATE_SRC="$SRC"'):text.index('if [ "$AUTOUPDATE" = 1 ] && [ "$UPDATE_GIT" = 1 ]; then')]
    script = ("warn() { echo \"WARN: $*\"; }\nGIT_SRC=0\n"
              "git -c safe.directory=\"$SRC\" -C \"$SRC\" rev-parse --git-dir >/dev/null 2>&1 && GIT_SRC=1\n"
              + block + 'echo "UPDATE_SRC=$UPDATE_SRC"; echo "UPDATE_GIT=$UPDATE_GIT"\n')
    out = subprocess.run(["bash", "-e", "-c", script], check=True, capture_output=True, text=True,
                         env={**os.environ, "SRC": str(src), "CONF": str(conf), "AUTOUPDATE": autoupdate}).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line and not line.startswith("WARN"))


def test_install_from_an_archive_keeps_automatic_updates(pi, tmp_path):
    """Befund: Wer am Pi „sudo ./deploy/install.sh“ aus einem entpackten Archiv (ohne Git) startete, schaltete damit
    still die automatischen Updates ab – sie „flogen raus“. Jetzt laufen sie aus dem bisherigen Klon weiter."""
    conf = tmp_path / "etc-aegis"
    conf.mkdir()
    (conf / "update.conf").write_text(f"AUTO_UPDATE=1\nSRC={pi.src}\nBRANCH=main\n", encoding="utf-8")
    archive = tmp_path / "entpackt"
    archive.mkdir()
    assert _update_src_block(tmp_path, archive, conf) == {"UPDATE_SRC": str(pi.src), "UPDATE_GIT": "1"}
    # Aus dem Klon: wie bisher
    assert _update_src_block(tmp_path, pi.src, conf)["UPDATE_SRC"] == str(pi.src)
    # Ausdrücklich abgeschaltet (--ohne-auto-update) oder nie ein Klon: dann eben nicht
    assert _update_src_block(tmp_path, archive, conf, autoupdate="0")["UPDATE_GIT"] == "0"
    (conf / "update.conf").unlink()
    assert _update_src_block(tmp_path, archive, conf)["UPDATE_GIT"] == "0"


@pytest.mark.parametrize("old,new", [
    ("https://github.com/jamiefrenzel05-spec/Aegis.git", "https://github.com/James205-spec/Aegis.git"),
    ("https://github.com/jamiefrenzel05-spec/aegis", "https://github.com/James205-spec/aegis"),
    ("https://robin:geheim@github.com/jamiefrenzel05-spec/Aegis.git", "https://robin:geheim@github.com/James205-spec/Aegis.git"),
    ("git@github.com:jamiefrenzel05-spec/Aegis.git", "git@github.com:James205-spec/Aegis.git"),
    ("ssh://git@github.com/jamiefrenzel05-spec/Aegis.git", "ssh://git@github.com/James205-spec/Aegis.git"),
    ("https://github.com/jamiefrenzel05-spec/Aegis-archiv.git", None),
    ("https://github.com/robin/Aegis.git", None),
    ("https://github.com.example.org/jamiefrenzel05-spec/Aegis.git", None),
])
def test_clone_moves_to_the_new_github_address(pi, capsys, old, new):
    """The GitHub account was renamed: only a clone of exactly this repository is pointed to the new address."""
    git(pi.src, "remote", "set-url", "origin", old)
    git(pi.src, "config", f"url.{pi.repo.origin}.insteadOf", new or old)  # "GitHub" is the local origin
    pi.repo.release("0.34.0")
    assert pi.run()["zustand"] == "aktualisiert"
    assert pi.running() == "0.34.0"
    assert git(pi.src, "config", "--get", "remote.origin.url") == (new or old)
    out = capsys.readouterr()
    assert "geheim" not in out.out + out.err
