"""The newest state of Ægis straight from GitHub – for a Mac or PC that has no Ægis server to fetch updates from.

With a paired server nothing changes: it pulls ``main`` and hands the source to Mac and PC (aegis/geraete_update.py).
Without one, the device asks GitHub itself. Only the source is downloaded; the app is still built on the device, so
no GitHub build and no published release is needed. The repository has to be public, no account or token is involved.

What is trusted: HTTPS to GitHub and the commit. The archive is requested by its full commit id and names that id in
its header (``git archive`` writes it there); anything else is thrown away.
"""
from __future__ import annotations

import os
import re
import tarfile
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import httpx

from . import __version__

REPOSITORY = "jamiefrenzel05-spec/Aegis"
BRANCH = "main"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
ARCHIVE = "https://codeload.github.com"
# What a device needs to build itself – the same selection the server packs (deploy/install.sh)
WANTED = ("aegis", "desktop", "requirements.txt", "CHANGELOG.md")
VERSION_LINE = re.compile(r'^__version__ = "([^"]+)"', re.M)


class GithubError(Exception):
    """``hidden``: the repository cannot be seen without an account (private, moved or deleted)."""

    def __init__(self, message: str, hidden: bool = False):
        super().__init__(message)
        self.hidden = hidden


def repository() -> str:
    """A fork can point its own builds at itself (``AEGIS_UPDATE_REPOSITORY``, as in desktop/macos/build.sh)."""
    name = (os.environ.get("AEGIS_UPDATE_REPOSITORY") or "").strip()
    return name if re.fullmatch(r"[\w.-]+/[\w.-]+", name) else REPOSITORY


def _client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30, connect=15), follow_redirects=True, transport=transport,
                        headers={"User-Agent": f"Aegis/{__version__} (Update)"})


def _problem(response: httpx.Response) -> GithubError | None:
    if response.status_code == 200:
        return None
    if response.status_code == 404:
        return GithubError("Das Ægis-Repository ist auf GitHub nicht öffentlich zu sehen.", hidden=True)
    if response.status_code in (403, 429):
        return GithubError("GitHub nimmt gerade keine weiteren Anfragen aus diesem Netz an.")
    return GithubError(f"GitHub antwortet mit Fehler {response.status_code}.")


def latest(transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """The newest commit on ``main``, in the same form in which a server offers its state."""
    repo = repository()
    try:
        with _client(transport) as http:
            response = http.get(f"{API}/repos/{repo}/commits/{BRANCH}", headers={"Accept": "application/vnd.github+json"})
            problem = _problem(response)
            if problem:
                raise problem
            data = response.json()
            commit = str(data["sha"])
            when = datetime.fromisoformat(data["commit"]["committer"]["date"].replace("Z", "+00:00")).timestamp()
            if not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise ValueError("sha")
            source = http.get(f"{RAW}/{repo}/{commit}/aegis/__init__.py")
            match = VERSION_LINE.search(source.text) if source.status_code == 200 else None
    except httpx.HTTPError as exc:
        raise GithubError(f"GitHub nicht erreichbar ({type(exc).__name__}).") from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise GithubError("Die Antwort von GitHub ist unvollständig.") from exc
    return {"commit": commit, "stand": commit[:7], "zeit": when, "version": match.group(1) if match else "", "tag": ""}


def download(commit: str, target: Path, limit: int, deadline: float,
             transport: httpx.BaseTransport | None = None) -> None:
    """The source archive of exactly this commit."""
    size, until = 0, time.monotonic() + deadline
    try:
        with _client(transport) as http, \
                http.stream("GET", f"{ARCHIVE}/{repository()}/tar.gz/{commit}") as response:
            problem = _problem(response)
            if problem:
                raise problem
            with open(target, "wb") as handle:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise GithubError("Der Quellstand von GitHub ist zu groß.")
                    if time.monotonic() > until:
                        raise GithubError(f"Der Download von GitHub dauert länger als {round(deadline / 60)} Minuten.")
                    handle.write(chunk)
    except httpx.HTTPError as exc:
        target.unlink(missing_ok=True)
        raise GithubError(f"GitHub nicht erreichbar ({type(exc).__name__}).") from exc
    except GithubError:
        target.unlink(missing_ok=True)
        raise


def unpack(archive: Path, target: Path, release: dict[str, Any],
           extract: Callable[..., None]) -> str:
    """Unpack what the build needs, without GitHub's outer folder, and note the state in ``aegis/STAND``.
    Returns the version found in the source."""
    with tarfile.open(archive, "r:gz") as tar:
        tar.next()  # the first member makes tarfile read the header in front of it
        found = tar.pax_headers.get("comment", "")
    if found != release["commit"]:
        raise GithubError("Der Quellstand von GitHub gehört nicht zum erwarteten Commit – nichts wurde verändert.")
    extract(archive, target, inner)
    try:
        version = VERSION_LINE.search((target / "aegis" / "__init__.py").read_text(encoding="utf-8"))
        (target / "aegis" / "STAND").write_text(f"{release['commit']} {int(release['zeit'])}\n", encoding="utf-8")
    except OSError as exc:
        raise GithubError("Der Quellstand von GitHub ist unvollständig.") from exc
    if not version:
        raise GithubError("Der Quellstand von GitHub ist unvollständig.")
    return version.group(1)


def inner(name: str) -> str | None:
    """``Aegis-<commit>/aegis/app.py`` → ``aegis/app.py``; None for everything the build does not need."""
    parts = PurePosixPath(name).parts[1:]
    return "/".join(parts) if parts and parts[0] in WANTED else None
