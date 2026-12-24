#!/usr/bin/env python3
"""Ægis aktualisiert sich auf dem Raspberry Pi selbst.

Läuft als root über `aegis-update.timer` (alle 15 Minuten) und `aegis-update.path` („Jetzt nach Updates suchen“ in
Einstellungen → Server). Ablauf:

1. Den neuesten Stand des Zweigs (`main`) holen – flach (`--depth=1`) und nur, was fehlt, als Besitzer des Klons
   (dessen Deploy-Key, `~/.ssh/config` usw. gelten weiter). Ohne GitHub-Build: `install.sh` legt den Quellstand
   daneben, Mac und PC holen ihn beim Pi ab und bauen sich selbst (aegis/geraete_update.py). Mit `QUELLE=freigabe`
   in update.conf folgt der Pi stattdessen nur Tags `vX.Y.Z` (`scripts/build-machen.py`, „Build machen“).
2. Warten, solange Ægis gerade beschäftigt ist (Antwort wird geschrieben, Training läuft …) – höchstens einige
   Stunden – und, solange der neueste Commit jünger als ein paar Minuten ist, damit zusammenhängende Pushes
   gemeinsam ankommen.
3. Klon auf den neuen Stand bringen und `deploy/install.sh --auto` ausführen: Pakete nur, wenn sich etwas geändert
   hat, vor dem Neustart Sicherung der Datenbanken, Programm tauschen (die alte Fassung bleibt als `app.alt`),
   Dienst neu starten. Datenbank-Migrationen erledigt Ægis selbst beim Start.
4. Prüfen: meldet `/api/health` die neue Version und läuft der Dienst danach stabil weiter?
5. Wenn nicht: alte Fassung, Datenbanken, Unit und Einstellungen zurück, Dienst starten, Commit als fehlerhaft merken
   – und Ægis meldet es den Administratoren. Derselbe Commit wird nach einer und nach sechs Stunden noch einmal
   versucht (oft war nur das Netz beim Laden der Pakete weg), danach erst wieder mit einem neueren Stand.

Selbstheilung (0.70.0): Nichts darf das Selbst-Update dauerhaft anhalten. Hängengebliebene Git-Sperren werden
entfernt, lokale Änderungen im Klon beiseitegelegt (``git stash``), ein durch Stromausfall oder Zeitüberschreitung
abgebrochenes Update wird beim nächsten Lauf geprüft und notfalls zurückgerollt, ein fehlendes ``app`` aus
``app.alt`` wiederhergestellt, und jeder unerwartete Fehler landet als Meldung im Status statt im Nichts.

Nur Python-Standardbibliothek, damit es unabhängig von der installierten Ægis-Fassung läuft.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HISTORY = 12
VERSION_RE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.M)
RELEASE_TAG_RE = re.compile(r"^refs/tags/(v(\d+)\.(\d+)\.(\d+))$")
STATUS_DIR = "selbst-update"   # im Datenverzeichnis, gehört dem Dienstkonto: Status lesen, Prüfung anfordern, pausieren
REQUEST_FILE = "anfordern"
PAUSE_FILE = "pausiert"
STATUS_FILE = "status.json"

DEFAULTS = {
    "AUTO_UPDATE": "1",
    "SRC": "",
    "BRANCH": "",
    "QUELLE": "zweig",  # zweig: jeder neue Commit auf BRANCH (Standard) · freigabe: nur Tags vX.Y.Z
    "REMOTE": "origin",
    "PREFIX": "/opt/aegis",
    "DATA": "/var/lib/aegis",
    "CONF_DIR": "/etc/aegis",
    "PORT": "8000",
    "SERVICE": "aegis.service",
    "STATE_DIR": "/var/lib/aegis-update",
    "INTERVAL_MIN": "15",
    "COOLDOWN_MIN": "10",
    "MAX_DELAY_H": "6",
    "FETCH_TIMEOUT": "3600",
    "INSTALL_TIMEOUT": "3600",
    "START_TIMEOUT": "120",
    "SETTLE_SEC": "20",
}
RETRY_AFTER = (3600, 6 * 3600)   # gescheiterter Commit: nach einer und nach sechs Stunden noch einmal versuchen
# The GitHub account was renamed. GitHub forwards the old address only until somebody else takes the old name,
# so a clone that still points there is moved to the new one. Exactly this repository, nothing else.
RENAMED = re.compile(r"^((?:https://(?:[^/@\s]+@)?|ssh://git@|git@)github\.com[/:])jamiefrenzel05-spec(/aegis(?:\.git)?/?)$", re.I)
NEW_OWNER = "James205-spec"
STALE_LOCK_SEC = 600             # Git-Sperrdateien, die älter sind, stammen von einem abgebrochenen Git-Aufruf


def log(message: str) -> None:
    print(message, flush=True)


def read_conf(path: Path | None) -> dict[str, str]:
    conf = dict(DEFAULTS)
    if path and path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            conf[key.strip()] = value.strip().strip('"')
    return conf


def short(commit: str | None) -> str:
    return (commit or "")[:7]


def parse_version(text: str | None) -> str:
    match = VERSION_RE.search(text or "")
    return match.group(1) if match else ""


def version_key(version: str | None) -> tuple[int, ...]:
    """„0.49.2“ → (0, 49, 2); Unlesbares zählt als ältester Stand."""
    parts = re.findall(r"\d+", (version or "").split("+")[0].split("-")[0])
    return tuple(int(p) for p in parts[:3]) if parts else (-1,)


class UpdateError(Exception):
    pass


# --- Alles, was das System verändert oder fragt (in den Tests ersetzt) ---------------------------------------------
class Host:
    def __init__(self, conf: dict[str, str]):
        self.conf = conf
        self.port = int(conf["PORT"])
        self.service = conf["SERVICE"]

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def run(self, args: list[str], timeout: float | None = None, env: dict | None = None,
            cwd: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)

    # Git läuft als Besitzer des Klons: Dessen SSH-Schlüssel (Deploy-Key) und Git-Einstellungen gelten,
    # und Git meldet keine „dubious ownership“.
    def git(self, src: str, *args: str, timeout: float = 300) -> subprocess.CompletedProcess:
        owner = os.stat(src).st_uid
        cmd = ["git", "-C", src, *args]
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        if owner != os.geteuid():
            # setpriv statt runuser/sudo: kein PAM, also keine zwei Journal-Zeilen je Git-Aufruf
            entry = pwd.getpwuid(owner)
            cmd = ["setpriv", f"--reuid={entry.pw_uid}", f"--regid={entry.pw_gid}", "--init-groups", "--",
                   "env", f"HOME={entry.pw_dir}", f"USER={entry.pw_name}", "GIT_TERMINAL_PROMPT=0", "LC_ALL=C", *cmd]
        return self.run(cmd, timeout=timeout, env=env)

    def systemctl(self, *args: str) -> subprocess.CompletedProcess:
        return self.run(["systemctl", *args], timeout=120)

    def is_active(self) -> bool:
        return self.systemctl("is-active", "--quiet", self.service).returncode == 0

    def restarts(self) -> int:
        out = self.systemctl("show", "-p", "NRestarts", "--value", self.service).stdout.strip()
        return int(out) if out.isdigit() else 0

    def next_check(self) -> float | None:
        out = self.systemctl("show", "-p", "NextElapseUSecRealtime", "--value", "aegis-update.timer").stdout.strip()
        if not out or out == "n/a":
            return None
        result = self.run(["date", "-d", out, "+%s"])
        return float(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip().isdigit() else None

    def _get(self, path: str, timeout: float = 5) -> dict | None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception:  # noqa: BLE001 – nicht erreichbar, alte Fassung ohne Endpunkt …
            return None

    def health(self) -> dict | None:
        return self._get("/api/health")

    def busy(self) -> list[str]:
        data = self._get("/api/server-update/beschaeftigt")
        if not data:
            return []
        return [str(r) for r in data.get("gruende", [])][:5] if data.get("beschaeftigt") else []

    def install(self, src: str, env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
        return self.run(["bash", f"{src}/deploy/install.sh", "--auto"], timeout=timeout, env={**os.environ, **env},
                        cwd=src)

    def journal(self, lines: int = 25) -> str:
        result = self.run(["journalctl", "-u", self.service, "-n", str(lines), "--no-pager", "-o", "cat"])
        return result.stdout.strip() if result.returncode == 0 else ""


# --- Das Update ---------------------------------------------------------------------------------------------------
class Updater:
    def __init__(self, conf: dict[str, str], host: Host | None = None):
        self.conf = conf
        self.host = host or Host(conf)
        self.src = conf["SRC"]
        self.prefix = Path(conf["PREFIX"])
        self.data = Path(conf["DATA"])
        self.share = self.data / STATUS_DIR
        self.state_dir = Path(conf["STATE_DIR"])
        self.backup = self.state_dir / "sicherung"
        self.state = self._load_state()

    # --- Zustand (nur root) und Status (lesbar für Ægis) ------------------------------------------------------------
    def _load_state(self) -> dict:
        try:
            return json.loads((self.state_dir / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        _atomic_write(self.state_dir / "state.json", json.dumps(self.state, ensure_ascii=False, indent=1), None, 0o600)

    def _ensure_share(self) -> int | None:
        """Ordner für Status/Anforderung im Datenverzeichnis. Gehört dem Dienstkonto; root folgt dort keinen
        symbolischen Links."""
        try:
            owner = self.data.stat().st_uid
        except OSError:
            return None
        if self.share.is_symlink():
            self.share.unlink()
        if not self.share.is_dir():
            self.share.mkdir(mode=0o750)
            os.chown(self.share, owner, owner_gid(self.data))
        return owner

    def history(self, kind: str, text: str) -> None:
        items = self.state.setdefault("verlauf", [])
        items.insert(0, {"am": self.host.now(), "art": kind, "text": text})
        del items[HISTORY:]

    def write_status(self, zustand: str, meldung: str, **extra) -> dict:
        if zustand == "fehler":
            self.state.setdefault("fehler_seit", self.host.now())  # Ægis meldet es, wenn es länger so bleibt
        elif zustand not in ("laeuft", "wartet"):
            self.state.pop("fehler_seit", None)
        status = {
            "aktiv": self.conf["AUTO_UPDATE"] == "1",
            "zustand": zustand,
            "meldung": meldung,
            "geprueft_am": self.host.now(),
            "zweig": self.state.get("zweig", ""),
            "quelle": self.state.get("quelle", "zweig"),
            "installiert": self.state.get("installiert"),
            "verfuegbar": self.state.get("verfuegbar"),
            "letztes_update": self.state.get("letztes_update"),
            "fehlgeschlagen": self.state.get("fehlgeschlagen"),
            "wartet_seit": self.state.get("wartet_seit"),
            "fehler_seit": self.state.get("fehler_seit"),
            "verlauf": self.state.get("verlauf", []),
            "intervall_min": int(self.conf["INTERVAL_MIN"]),
            "naechste_pruefung": None if zustand == "laeuft" else self.host.next_check(),
            **extra,
        }
        self._save_state()
        owner = self._ensure_share()
        if owner is not None:
            _atomic_write(self.share / STATUS_FILE, json.dumps(status, ensure_ascii=False, indent=1),
                          (owner, owner_gid(self.data)), 0o640)
        log(f"[{zustand}] {meldung}")
        return status

    def _take_request(self) -> bool:
        path = self.share / REQUEST_FILE
        try:
            os.unlink(path)  # folgt keinem Link
            return True
        except FileNotFoundError:
            return False

    def paused(self) -> bool:
        return (self.share / PAUSE_FILE).exists() or (self.share / PAUSE_FILE).is_symlink()

    # --- Git -----------------------------------------------------------------------------------------------------
    def git(self, *args: str, timeout: float = 300, check: bool = True) -> str:
        result = self.host.git(self.src, *args, timeout=timeout)
        if check and result.returncode != 0:
            lines = [line for line in (result.stderr or result.stdout or "").splitlines() if line.strip()]
            raise UpdateError(lines[-1].strip() if lines else f"git {args[0]} scheitert")
        return result.stdout.strip()

    def branch(self) -> str:
        if self.conf["BRANCH"]:
            return self.conf["BRANCH"]
        current = self.git("symbolic-ref", "--short", "-q", "HEAD", check=False)
        return current or "main"

    def shallow(self) -> bool:
        return self.git("rev-parse", "--is-shallow-repository", check=False) == "true"

    def releases(self) -> list[tuple[tuple[int, ...], str]]:
        """Alle Freigaben (Tags vX.Y.Z) auf GitHub, neueste zuerst."""
        out = self.git("ls-remote", "--tags", "--refs", self.conf["REMOTE"],
                       timeout=float(self.conf["FETCH_TIMEOUT"]))
        found = []
        for line in out.splitlines():
            parts = line.split()
            match = RELEASE_TAG_RE.match(parts[-1]) if len(parts) == 2 else None
            if match:
                found.append(((int(match.group(2)), int(match.group(3)), int(match.group(4))), match.group(1)))
        return sorted(found, reverse=True)

    def follow_rename(self) -> None:
        """Point a clone with the old GitHub address to the new one (never logs the address: it may hold a token)."""
        remote = self.conf["REMOTE"]
        url = self.git("config", "--get", f"remote.{remote}.url", check=False)
        if RENAMED.match(url):
            self.git("remote", "set-url", remote, RENAMED.sub(rf"\g<1>{NEW_OWNER}\g<2>", url), check=False)
            log("The clone now uses the new GitHub address of Ægis")

    def fetch_tag(self, tag: str) -> str:
        args = ["fetch", "--no-tags", "--quiet", "--force"]
        if self.shallow():
            args.append("--depth=1")
        args += [self.conf["REMOTE"], f"+refs/tags/{tag}:refs/tags/{tag}"]
        self.git(*args, timeout=float(self.conf["FETCH_TIMEOUT"]))
        return self.git("rev-parse", f"refs/tags/{tag}^{{commit}}")

    def fetch(self, branch: str) -> str:
        args = ["fetch", "--no-tags", "--quiet"]
        if self.shallow():
            args.append("--depth=1")  # nur der neue Stand, vorhandene Dateien werden nicht erneut geladen
        args += [self.conf["REMOTE"], branch]
        self.git(*args, timeout=float(self.conf["FETCH_TIMEOUT"]))
        return self.git("rev-parse", "FETCH_HEAD")

    def checkout(self, commit: str) -> None:
        if not self.shallow():
            self.git("merge", "--ff-only", "--quiet", commit, check=False)
            if self.git("rev-parse", "HEAD") == commit:
                return
            # Weicht der Klon ab (lokale Commits): diese als Zweig sichern, dann auf den neuen Stand
            self.git("branch", "-f", "aegis-vor-update", "HEAD", check=False)
        self.git("reset", "--hard", "--quiet", commit)

    # --- Installierte Fassung --------------------------------------------------------------------------------------
    def installed(self) -> tuple[str, str]:
        app = self.prefix / "app"
        commit = ""
        with contextlib.suppress(OSError):
            commit = (app / "COMMIT").read_text(encoding="utf-8").strip()
        # Ohne COMMIT (z. B. von Hand aus einem entpackten Archiv installiert) ist der Stand unbekannt – dann einmal
        # aus dem Klon installieren. Früher galt hier HEAD des Klons, und der Pi hielt sich für aktuell, obwohl er
        # einen älteren Stand fuhr.
        version = ""
        with contextlib.suppress(OSError):
            version = parse_version((app / "aegis" / "__init__.py").read_text(encoding="utf-8"))
        return commit, version

    # --- Selbstheilung ---------------------------------------------------------------------------------------------
    def retry_due(self, failed: dict) -> float | None:
        """Wann ein gescheiterter Commit noch einmal versucht wird – ``None``: gar nicht mehr (erst ein neuerer)."""
        tries = int(failed.get("versuche") or 1)
        if tries > len(RETRY_AFTER):
            return None
        return float(failed.get("am") or 0) + RETRY_AFTER[tries - 1]

    def repair_app_dir(self) -> None:
        """Fehlt ``app`` (Stromausfall genau zwischen den beiden ``mv`` in install.sh), kommt ``app.alt`` zurück."""
        app, previous = self.prefix / "app", self.prefix / "app.alt"
        if app.is_dir() or not previous.is_dir():
            return
        previous.rename(app)
        self.history("repariert", "Programmordner fehlte – bisherige Fassung wiederhergestellt")
        log("Programmordner fehlte – app.alt wiederhergestellt")
        self.host.systemctl("start", self.conf["SERVICE"])

    def clear_stale_locks(self) -> None:
        """Ein abgebrochener Git-Aufruf hinterlässt ``index.lock`` & Co. – danach scheitert jeder weitere Git-Befehl
        („File exists“), das Selbst-Update stünde für immer. Wir halten die Update-Sperre, also läuft kein eigener
        Git-Aufruf mehr; nur Sperren, die älter als zehn Minuten sind, werden entfernt."""
        git_dir = Path(self.src) / ".git"
        if not git_dir.is_dir():
            return
        now = time.time()
        candidates = [git_dir / "index.lock", git_dir / "shallow.lock", git_dir / "HEAD.lock",
                      git_dir / "config.lock", git_dir / "packed-refs.lock", git_dir / "FETCH_HEAD.lock"]
        refs = git_dir / "refs"
        if refs.is_dir():
            candidates += list(refs.rglob("*.lock"))
        for lock in candidates:
            with contextlib.suppress(OSError):
                if lock.is_file() and not lock.is_symlink() and now - lock.stat().st_mtime > STALE_LOCK_SEC:
                    lock.unlink()
                    log(f"Alte Git-Sperre entfernt: {lock}")
                    self.history("repariert", f"Hängengebliebene Git-Sperre {lock.name} entfernt")

    def set_aside_local_changes(self) -> bool:
        """Lokale Änderungen im Klon halten das Update nicht mehr an: Sie kommen in ``git stash`` (wiederherstellbar
        mit ``git stash pop``), dann geht es weiter. Der Klon ist nur die Quelle für den Pi."""
        message = f"Ægis-Selbst-Update {time.strftime('%Y-%m-%d %H:%M')}: lokale Änderungen beiseitegelegt"
        result = self.host.git(self.src, "-c", "user.name=Ægis", "-c", "user.email=aegis@localhost", "stash", "push",
                               "--quiet", "-m", message)
        if result.returncode != 0 or self.git("status", "--porcelain", "--untracked-files=no", check=False):
            return False
        self.history("repariert", f"Lokale Änderungen im Klon beiseitegelegt (git -C {self.src} stash list)")
        log("Lokale Änderungen im Klon beiseitegelegt (git stash)")
        return True

    def finish_interrupted(self) -> dict | None:
        """Ein Update, das mittendrin abbrach (der Lauf wurde beendet, bevor er sein Ergebnis schrieb): läuft der neue
        Stand gesund, war es ein Erfolg – sonst zurück zur bisherigen Fassung, wie bei jedem gescheiterten Update."""
        running = self.state.get("laufend")
        if not isinstance(running, dict) or not running.get("neu"):
            return None
        old, new = running.get("alt") or "", running["neu"]
        old_version, new_version = running.get("alt_version") or "", running.get("neu_version") or ""
        installed = ""
        with contextlib.suppress(OSError):
            installed = (self.prefix / "app" / "COMMIT").read_text(encoding="utf-8").strip()
        health = self.host.health()
        if installed == new and health and (not new_version or health.get("version") == new_version) \
                and self.host.is_active():
            self.state.pop("laufend", None)
            self.state.pop("fehlgeschlagen", None)
            self.state["installiert"] = {"commit": short(new), "version": new_version}
            self.state["letztes_update"] = {"am": self.host.now(), "von": old_version, "auf": new_version,
                                            "commit": short(new)}
            self.history("aktualisiert", f"{old_version or short(old)} → {new_version or short(new)} (Lauf war "
                                         "unterbrochen, neuer Stand läuft)")
            return self.write_status("aktualisiert", f"Ægis wurde auf {new_version or short(new)} aktualisiert.")
        log("Letztes Update wurde unterbrochen – Rückkehr zur bisherigen Fassung")
        return self.rollback(old, old_version, new, new_version, running.get("kopf") or "",
                             "Das Update wurde unterbrochen (Neustart, Stromausfall oder Zeitüberschreitung).")

    # --- Ablauf --------------------------------------------------------------------------------------------------
    def run(self, requested: bool = False) -> dict:
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(self.state_dir / "lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log("Ein Update läuft bereits.")
                return {"zustand": "laeuft"}
            self._ensure_share()
            requested = self._take_request() or requested
            try:
                return self._run(requested)
            except Exception as exc:  # noqa: BLE001 – nie still scheitern: der Fehler gehört in den Status
                log(f"Unerwarteter Fehler: {type(exc).__name__}: {exc}")
                return self.write_status("fehler", f"Selbst-Update gestört ({type(exc).__name__}: {_plain(str(exc))}) – "
                                         "Ægis läuft unverändert weiter, nächster Versuch beim nächsten Lauf.")

    def _run(self, requested: bool) -> dict:
        if self.conf["AUTO_UPDATE"] != "1":
            return self.write_status("aus", "Automatische Updates sind ausgeschaltet (install.sh --auto-update schaltet sie ein).")
        if not self.src or not Path(self.src, ".git").exists():
            return self.write_status("fehler", f"Kein Git-Klon unter „{self.src}“ – automatische Updates brauchen den Repo-Klon, aus dem installiert wurde.")
        paused = self.paused()
        if paused and not requested:
            return self.write_status("pausiert", "Automatische Updates sind pausiert.")
        self.repair_app_dir()
        self.clear_stale_locks()
        interrupted = self.finish_interrupted()
        if interrupted is not None:
            return interrupted

        commit, version = self.installed()
        self.state["installiert"] = {"commit": short(commit), "version": version}
        release_mode = self.conf.get("QUELLE", "zweig") == "freigabe"
        self.state["quelle"] = "freigabe" if release_mode else "zweig"
        self.follow_rename()
        try:
            if release_mode:
                self.state["zweig"] = "Freigaben"
                tags = self.releases()
                newest = tags[0] if tags else None
                if not newest or newest[0] <= version_key(version):
                    self.state.pop("wartet_seit", None)
                    self.state["verfuegbar"] = ({"version": newest[1][1:], "tag": newest[1]} if newest else None)
                    return self.write_status("aktuell", f"Ægis {version or short(commit)} läuft. Neue Versionen kommen, "
                                             "sobald ein Build freigegeben wird („Build machen“).")
                new = self.fetch_tag(newest[1])
            else:
                branch = self.branch()
                self.state["zweig"] = branch
                new = self.fetch(branch)
        except (UpdateError, subprocess.TimeoutExpired) as exc:
            reason = "Zeitüberschreitung" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            return self.write_status("fehler", f"GitHub nicht erreichbar – Ægis läuft unverändert weiter ({reason}).")

        new_version = parse_version(self.git("show", f"{new}:aegis/__init__.py", check=False))
        stamp = self.git("log", "-1", "--format=%ct", new, check=False)
        commit_time = float(stamp) if stamp.isdigit() else self.host.now()
        self.state["verfuegbar"] = {"commit": short(new), "version": new_version, "zeit": commit_time}

        if new == commit:
            self.state.pop("wartet_seit", None)
            return self.write_status("aktuell", f"Ægis {version or short(commit)} ist auf dem neuesten Stand.")
        failed = self.state.get("fehlgeschlagen") or {}
        if failed.get("commit_voll") == new and not requested:
            due = self.retry_due(failed)
            if due is None:
                return self.write_status("zurueckgerollt", f"Version {new_version or short(new)} ließ sich nicht starten – "
                                         f"Ægis bleibt bei {version}, bis eine neuere Version erscheint.")
            if self.host.now() < due:
                return self.write_status("zurueckgerollt", f"Version {new_version or short(new)} ließ sich nicht starten – "
                                         f"Ægis bleibt vorerst bei {version} und versucht es um "
                                         f"{time.strftime('%H:%M', time.localtime(due))} noch einmal.",
                                         naechster_versuch=due)
            log(f"Neuer Versuch mit {short(new)} (Versuch {int(failed.get('versuche') or 1) + 1})")
        if self.git("status", "--porcelain", "--untracked-files=no", check=False):
            if not self.set_aside_local_changes():
                return self.write_status("fehler", f"Im Repo-Klon {self.src} gibt es lokale Änderungen, die sich nicht "
                                         f"beiseitelegen lassen – automatisches Update angehalten. Prüfen mit:  "
                                         f"git -C {self.src} status")

        now = self.host.now()
        if not requested:
            cooldown = 0 if release_mode else float(self.conf["COOLDOWN_MIN"]) * 60  # Freigaben sind fertig
            if now - commit_time < cooldown:
                return self.write_status("wartet", f"Version {new_version or short(new)} ist ganz frisch – Ægis wartet "
                                         f"{int(self.conf['COOLDOWN_MIN'])} Minuten, falls noch Änderungen folgen.")
            since = self.state.setdefault("wartet_seit", now)
            busy = self.host.busy()
            if busy and now - since < float(self.conf["MAX_DELAY_H"]) * 3600:
                return self.write_status("wartet", f"Version {new_version or short(new)} steht bereit – Ægis ist gerade "
                                         f"beschäftigt ({', '.join(busy)}) und aktualisiert danach.")
        return self.update(commit, version, new, new_version)

    def update(self, old: str, old_version: str, new: str, new_version: str) -> dict:
        label = new_version or short(new)
        self.write_status("laeuft", f"Ægis wird auf {label} aktualisiert …")
        head = self.git("rev-parse", "HEAD", check=False)
        self.state["vorher_kopf"] = head
        # Bricht dieser Lauf ab (Strom weg, Zeitüberschreitung), prüft der nächste mit diesen Angaben nach
        self.state["laufend"] = {"alt": old, "alt_version": old_version, "neu": new, "neu_version": new_version,
                                 "kopf": head, "am": self.host.now()}
        self._save_state()
        try:
            self.checkout(new)
            env = {
                "AEGIS_PREFIX": str(self.prefix), "AEGIS_DATA": str(self.data), "AEGIS_CONF": self.conf["CONF_DIR"],
                "AEGIS_SICHERUNG": str(self.backup),
            }
            restarts = self.host.restarts()
            result = self.host.install(self.src, env, float(self.conf["INSTALL_TIMEOUT"]))
            for line in (result.stdout + result.stderr).splitlines()[-40:]:
                log(f"  install.sh: {line}")
            if result.returncode != 0:
                tail = [line for line in (result.stderr or result.stdout).splitlines() if line.strip()][-1:]
                raise UpdateError(f"Installation scheitert: {_plain(tail[0]) if tail else 'unbekannter Fehler'}")
            self.verify(new_version, restarts)
        except (UpdateError, subprocess.TimeoutExpired, OSError) as exc:
            reason = "Zeitüberschreitung bei der Installation" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            return self.rollback(old, old_version, new, new_version, head, reason)
        self.state["letztes_update"] = {"am": self.host.now(), "von": old_version, "auf": new_version,
                                        "commit": short(new)}
        self.state["installiert"] = {"commit": short(new), "version": new_version}
        self.state.pop("fehlgeschlagen", None)
        self.state.pop("wartet_seit", None)
        self.state.pop("laufend", None)
        self.history("aktualisiert", f"{old_version or short(old)} → {label}")
        return self.write_status("aktualisiert", f"Ægis wurde auf {label} aktualisiert.")

    def verify(self, expected: str, restarts_before: int) -> None:
        deadline = self.host.now() + float(self.conf["START_TIMEOUT"])
        health = None
        while True:
            health = self.host.health()
            if health and (not expected or health.get("version") == expected):
                break
            if self.host.now() >= deadline:
                if health:
                    raise UpdateError(f"Nach dem Neustart läuft weiter Version {health.get('version')} statt {expected}.")
                raise UpdateError("Ægis antwortet nach dem Neustart nicht.")
            self.host.sleep(2)
        # Stabil? Ein Dienst, der kurz nach dem Start abstürzt, startet systemd neu – das zählt als Fehler.
        self.host.sleep(float(self.conf["SETTLE_SEC"]))
        if not self.host.is_active():
            raise UpdateError("Der Dienst ist kurz nach dem Start wieder beendet.")
        if self.host.restarts() > restarts_before:  # zählt nur Neustarts nach Abstürzen (Restart=on-failure)
            raise UpdateError("Der Dienst startet nach dem Update immer wieder neu.")
        if not self.host.health():
            raise UpdateError("Ægis antwortet kurz nach dem Start nicht mehr.")

    def rollback(self, old: str, old_version: str, new: str, new_version: str, head: str, reason: str) -> dict:
        log(f"Update fehlgeschlagen: {reason} – Rückkehr zu {old_version or short(old)}")
        journal = self.host.journal()
        self.host.systemctl("stop", self.conf["SERVICE"])
        app, previous = self.prefix / "app", self.prefix / "app.alt"
        swapped = (app / "COMMIT").exists() and (app / "COMMIT").read_text(encoding="utf-8").strip() == new
        if swapped and previous.is_dir():
            broken = self.prefix / "app.fehlerhaft"
            shutil.rmtree(broken, ignore_errors=True)
            app.rename(broken)
            previous.rename(app)
            pip = self.prefix / "venv" / "bin" / "pip"
            if pip.exists():  # Pakete der alten Fassung (meist nichts zu tun)
                self.host.run([str(pip), "install", "-q", "--disable-pip-version-check", "--prefer-binary", "-r",
                               str(app / "requirements.txt")], timeout=1800)
        restored = self.restore_backup() if swapped else []
        if head:
            self.git("reset", "--hard", "--quiet", head, check=False)
        self.host.systemctl("daemon-reload")
        self.host.systemctl("start", self.conf["SERVICE"])
        ok = False
        deadline = self.host.now() + float(self.conf["START_TIMEOUT"])
        while self.host.now() < deadline:
            if self.host.health():
                ok = True
                break
            self.host.sleep(2)
        detail = _plain(reason)
        before = self.state.get("fehlgeschlagen") or {}
        tries = int(before.get("versuche") or 1) + 1 if before.get("commit_voll") == new else 1
        self.state["fehlgeschlagen"] = {"commit": short(new), "commit_voll": new, "version": new_version,
                                        "am": self.host.now(), "fehler": detail, "protokoll": journal[-4000:],
                                        "wiederhergestellt": restored, "versuche": tries}
        self.state["installiert"] = {"commit": short(old), "version": old_version}
        self.state.pop("wartet_seit", None)
        self.state.pop("laufend", None)
        label = new_version or short(new)
        if ok:
            self.history("zurueckgerollt", f"{label} gescheitert ({detail}) – zurück auf {old_version or short(old)}")
            return self.write_status("zurueckgerollt", f"Update auf {label} gescheitert: {detail} Ægis läuft wieder mit "
                                     f"{old_version or short(old)}.")
        self.history("fehler", f"{label} gescheitert, auch die alte Fassung startet nicht")
        return self.write_status("fehler", f"Update auf {label} gescheitert ({detail}) und Ægis startet auch mit der "
                                 "alten Fassung nicht. Details:  journalctl -u aegis -n 80", kritisch=True)

    def restore_backup(self) -> list[str]:
        """Datenbanken, Unit und Einstellungen aus der Sicherung, die install.sh unmittelbar vor dem Neustart
        angelegt hat (Dienst war dabei gestoppt). Neue Datenbankdateien der gescheiterten Fassung bleiben liegen."""
        if not (self.backup / "fertig").exists():
            return []
        restored = []
        data_backup = self.backup / "daten"
        for path in sorted(data_backup.rglob("*")):
            if path.is_file() and not path.is_symlink():
                target = self.data / path.relative_to(data_backup)
                if target.is_symlink():
                    target.unlink()
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                st = path.stat()
                os.chown(target, st.st_uid, st.st_gid)
                restored.append(str(path.relative_to(data_backup)))
        # Datenbank-Begleitdateien der neuen Fassung passen nicht zur alten Datenbank
        for name in restored:
            for suffix in ("-wal", "-shm"):
                extra = self.data / (name + suffix)
                if not (data_backup / (name + suffix)).exists() and extra.exists() and name.endswith(".db"):
                    extra.unlink()
        for name, target in (("aegis.service", Path("/etc/systemd/system/aegis.service")),
                             ("aegis.env", Path(self.conf["CONF_DIR"]) / "aegis.env")):
            source = self.backup / name
            if source.exists() and target.parent.exists():
                shutil.copy2(source, target)
        return restored


def owner_gid(path: Path) -> int:
    return path.stat().st_gid


def _plain(text: str) -> str:
    text = re.sub(r"\x1b\[[0-9;]*m", "", text or "").strip()
    text = text.lstrip("✗!▸ ").strip()
    return (text if text.endswith((".", "!", "?")) else text + ".") if text else ""


def _atomic_write(path: Path, content: str, owner: tuple[int, int] | None, mode: int) -> None:
    """Neue Datei daneben anlegen und umbenennen: ersetzt auch einen untergeschobenen Link, statt ihm zu folgen."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp, mode)
        if owner:
            os.chown(tmp, *owner)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ægis auf dem Pi automatisch aktualisieren")
    parser.add_argument("--conf", default="/etc/aegis/update.conf")
    parser.add_argument("--jetzt", action="store_true", help="sofort aktualisieren (ohne Wartezeit, auch wenn pausiert)")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("Bitte als root starten:  sudo systemctl start aegis-update", file=sys.stderr)
        return 1
    conf = read_conf(Path(args.conf))
    status = Updater(conf).run(requested=args.jetzt)
    # Nur melden, wenn Ægis danach nicht läuft – „GitHub gerade nicht erreichbar“ ist kein Fehler des Dienstes
    return 1 if status.get("kritisch") else 0


if __name__ == "__main__":
    sys.exit(main())
