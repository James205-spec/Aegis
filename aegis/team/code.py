"""Code-Arbeitsplatz der KI-Mitarbeiter (Coding-Agent).

Jeder Auftrag und jedes Gespräch mit einem Mitarbeiter hat einen eigenen Arbeitsplatz (``workspace``): Dateien liegen
verschlüsselt in ``team_code`` (aegis.db, SQLCipher) – nicht offen auf der Platte. Zum Ausführen werden sie in einen
frischen temporären Ordner geschrieben und danach wieder gelöscht.

Ausführen (``run``) ist bewusst eingehegt:
  - nur bekannte Sprachen, deren Programm auf dem Rechner installiert ist (Python immer),
  - eigener leerer Ordner als Arbeitsverzeichnis, Umgebung ohne Schlüssel/Variablen von Ægis,
  - Zeitlimit, unter Linux/macOS zusätzlich Grenzen für CPU-Zeit, Speicher, Dateigröße und Prozesse,
  - in der Sandbox des Systems (``aegis/sandbox.py``): kein Zugriff auf Daten und Schlüssel von Ægis, kein Netzwerk,
  - ohne vollständige Sandbox (z. B. Linux vor 6.12) nur für Administratoren: Das Programm läuft unter demselben
    Systemkonto wie Ægis und könnte sonst Schlüssel und Datenbanken lesen,
  - Administratoren können das Ausführen in den Einstellungen abschalten (``team_code_exec``).
Neue oder geänderte Dateien, die das Programm schreibt, kommen zurück in den Arbeitsplatz (z. B. ein erzeugtes Diagramm).

HTML-Vorschau: signierte Adresse (``preview_url``) mit Ablaufzeit, ausgeliefert mit ``Content-Security-Policy: sandbox``
– die Seite läuft in einem eigenen, fremden Ursprung und kommt nicht an die Anmeldung von Ægis.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from .. import sandbox
from ..db import now

if TYPE_CHECKING:
    from ..core import Core

MAX_FILES = 80
MAX_FILE_BYTES = 400_000
MAX_TOTAL_BYTES = 4_000_000
MAX_OUTPUT_CHARS = 12_000
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
PREVIEW_SECONDS = 6 * 3600
# Projekte (Arbeitsplatz „p-…“) dürfen deutlich größer sein als ein Chat oder ein einzelner Auftrag
PROJECT_MAX_FILES = 1500
PROJECT_MAX_FILE_BYTES = 2_000_000
PROJECT_MAX_TOTAL_BYTES = 60_000_000
_PATH = re.compile(r"^[\w][\w .+@()-]*(?:/[\w][\w .+@()-]*){0,11}$")
# beim Einlesen eines Ordners übersprungen (Abhängigkeiten, Build-Ergebnisse, Versionsverwaltung)
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "env", "dist", "build", ".next", ".cache",
             ".pytest_cache", ".mypy_cache", ".idea", ".vscode", "target", ".gradle", "Pods", ".DS_Store"}
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".json", ".md", ".txt",
            ".csv", ".tsv", ".xml", ".svg", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh", ".bash", ".ps1", ".bat",
            ".rb", ".php", ".pl", ".lua", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cc", ".java", ".kt", ".swift",
            ".cs", ".sql", ".r", ".jl", ".dart", ".scala", ".vue", ".svelte", ".env.example", ".gitignore", ".dockerfile"}
MIME = {".html": "text/html", ".htm": "text/html", ".css": "text/css", ".js": "text/javascript",
        ".mjs": "text/javascript", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".txt": "text/plain",
        ".md": "text/markdown", ".csv": "text/csv", ".xml": "application/xml", ".pdf": "application/pdf"}

# Sprache → (Endungen, Programm, Übersetzen, Ausführen). {f} = Datei, {o} = Ausgabedatei
LANGUAGES: dict[str, dict] = {
    "python": {"ext": (".py",), "bin": "python", "run": ["{python}", "-I", "{f}"], "label": "Python"},
    "javascript": {"ext": (".js", ".mjs", ".cjs"), "bin": "node", "run": ["node", "{f}"], "label": "JavaScript (Node)"},
    "typescript": {"ext": (".ts",), "bin": "deno", "run": ["deno", "run", "--no-prompt", "{f}"],
                   "label": "TypeScript (Deno)"},
    "bash": {"ext": (".sh", ".bash"), "bin": "bash", "run": ["bash", "{f}"], "label": "Bash"},
    "powershell": {"ext": (".ps1",), "bin": "pwsh", "run": ["pwsh", "-NoProfile", "-File", "{f}"], "label": "PowerShell"},
    "ruby": {"ext": (".rb",), "bin": "ruby", "run": ["ruby", "{f}"], "label": "Ruby"},
    "php": {"ext": (".php",), "bin": "php", "run": ["php", "{f}"], "label": "PHP"},
    "perl": {"ext": (".pl",), "bin": "perl", "run": ["perl", "{f}"], "label": "Perl"},
    "lua": {"ext": (".lua",), "bin": "lua", "run": ["lua", "{f}"], "label": "Lua"},
    "r": {"ext": (".r",), "bin": "Rscript", "run": ["Rscript", "{f}"], "label": "R"},
    "go": {"ext": (".go",), "bin": "go", "run": ["go", "run", "{f}"], "label": "Go"},
    "c": {"ext": (".c",), "bin": "gcc", "build": ["gcc", "-O2", "-o", "{o}", "{f}", "-lm"], "run": ["{o}"],
          "label": "C"},
    "cpp": {"ext": (".cpp", ".cc"), "bin": "g++", "build": ["g++", "-O2", "-std=c++17", "-o", "{o}", "{f}"],
            "run": ["{o}"], "label": "C++"},
    "rust": {"ext": (".rs",), "bin": "rustc", "build": ["rustc", "-O", "-o", "{o}", "{f}"], "run": ["{o}"],
             "label": "Rust"},
    "java": {"ext": (".java",), "bin": "java", "run": ["java", "{f}"], "label": "Java"},
    "csharp": {"ext": (".cs",), "bin": "dotnet", "run": [], "label": "C# (dotnet, nur mit Projekt)"},
    "swift": {"ext": (".swift",), "bin": "swift", "run": ["swift", "{f}"], "label": "Swift"},
    "kotlin": {"ext": (".kts",), "bin": "kotlin", "run": ["kotlin", "{f}"], "label": "Kotlin-Skript"},
}
BY_EXT = {ext: key for key, lang in LANGUAGES.items() for ext in lang["ext"]}


class CodeError(Exception):
    pass


# --- Pfade und Arbeitsplatz ------------------------------------------------------------------------------------------
def clean_path(path: str) -> str:
    raw = re.sub(r"/{2,}", "/", str(path or "").replace("\\", "/").strip())
    while raw.startswith("./"):
        raw = raw[2:]
    if not raw or len(raw) > 180 or ".." in raw.split("/") or raw.startswith("/") or not _PATH.match(raw):
        raise CodeError(f"Ungültiger Dateiname „{path}“ – bitte relative Pfade wie „index.html“ oder „src/app.py“.")
    return raw


def _ext(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    return "." + name.rsplit(".", 1)[1] if "." in name else ""


def _row_id(workspace: str, path: str) -> str:
    return hashlib.sha1(f"{workspace}\x00{path}".encode()).hexdigest()[:24]


def workspace_for_task(task_id: str) -> str:
    return f"t-{task_id}"


def workspace_for_conversation(conversation_id: str) -> str:
    return f"c-{conversation_id}"


def workspace_for_project(project_id: str) -> str:
    return f"p-{project_id}"


def workspace_for(core: "Core", conversation_id: str) -> str:
    """Arbeitsplatz eines Gesprächs: der Projektordner, wenn das Gespräch in einem Projekt arbeitet, sonst ein eigener."""
    project = core.db.val("SELECT project_id FROM team_project_links WHERE conversation_id = ?", (conversation_id,))
    return workspace_for_project(project) if project else workspace_for_conversation(conversation_id)


def limits_for(workspace: str) -> tuple[int, int, int]:
    """(Dateien, Bytes je Datei, Bytes gesamt)"""
    if workspace.startswith("p-"):
        return PROJECT_MAX_FILES, PROJECT_MAX_FILE_BYTES, PROJECT_MAX_TOTAL_BYTES
    return MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES


def write(core: "Core", workspace: str, path: str, content: str | bytes, binary: bool | None = None) -> dict:
    path = clean_path(path)
    data = content if isinstance(content, bytes) else str(content).encode("utf-8")
    max_files, max_file, max_total = limits_for(workspace)
    if len(data) > max_file:
        raise CodeError(f"„{path}“ ist zu groß (höchstens {max_file // 1000} KB je Datei).")
    rows = core.db.q("SELECT path, size FROM team_code WHERE workspace = ?", (workspace,))
    others = [r for r in rows if r["path"] != path]
    if len(others) >= max_files:
        raise CodeError(f"Höchstens {max_files} Dateien je Projekt.")
    if sum(r["size"] for r in others) + len(data) > max_total:
        raise CodeError(f"Das Projekt wird zu groß (höchstens {max_total // 1_000_000} MB).")
    if binary is None:
        binary = isinstance(content, bytes) and _ext(path) not in TEXT_EXT
    stored = base64.b64encode(data).decode() if binary else data.decode("utf-8", errors="replace")
    core.db.x("INSERT INTO team_code(id, workspace, path, content, encoding, size, updated_at) VALUES(?,?,?,?,?,?,?) "
              "ON CONFLICT(id) DO UPDATE SET content = excluded.content, encoding = excluded.encoding, "
              "size = excluded.size, updated_at = excluded.updated_at",
              (_row_id(workspace, path), workspace, path, stored, "base64" if binary else "text", len(data), now()))
    return {"pfad": path, "bytes": len(data), "neu": path not in {r["path"] for r in rows}}


def read(core: "Core", workspace: str, path: str) -> tuple[bytes, bool]:
    row = core.db.one("SELECT content, encoding FROM team_code WHERE id = ?", (_row_id(workspace, clean_path(path)),))
    if not row:
        raise CodeError(f"„{path}“ gibt es in diesem Projekt nicht.")
    if row["encoding"] == "base64":
        return base64.b64decode(row["content"]), True
    return row["content"].encode("utf-8"), False


def read_text(core: "Core", workspace: str, path: str) -> str:
    data, binary = read(core, workspace, path)
    if binary:
        raise CodeError(f"„{path}“ ist keine Textdatei ({len(data)} Bytes).")
    return data.decode("utf-8", errors="replace")


def delete(core: "Core", workspace: str, path: str) -> bool:
    path = clean_path(path)
    existed = bool(core.db.one("SELECT 1 FROM team_code WHERE id = ?", (_row_id(workspace, path),)))
    core.db.x("DELETE FROM team_code WHERE id = ?", (_row_id(workspace, path),))
    return existed


def listing(core: "Core", workspace: str) -> list[dict]:
    rows = core.db.q("SELECT path, size, encoding, updated_at FROM team_code WHERE workspace = ? ORDER BY path",
                     (workspace,))
    return [{"path": r["path"], "size": r["size"], "binary": r["encoding"] == "base64", "updated_at": r["updated_at"],
             "language": LANGUAGES.get(BY_EXT.get(_ext(r["path"]), ""), {}).get("label", ""),
             "previewable": _ext(r["path"]) in (".html", ".htm", ".svg")} for r in rows]


def copy(core: "Core", source: str, target: str) -> int:
    count = 0
    for row in core.db.q("SELECT path, content, encoding, size FROM team_code WHERE workspace = ?", (source,)):
        core.db.x("INSERT INTO team_code(id, workspace, path, content, encoding, size, updated_at) VALUES(?,?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET content = excluded.content, encoding = excluded.encoding, "
                  "size = excluded.size, updated_at = excluded.updated_at",
                  (_row_id(target, row["path"]), target, row["path"], row["content"], row["encoding"], row["size"],
                   now()))
        count += 1
    return count


def drop(core: "Core", workspace: str) -> None:
    core.db.x("DELETE FROM team_code WHERE workspace = ?", (workspace,))


def zip_bytes(core: "Core", workspace: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in listing(core, workspace):
            data, _ = read(core, workspace, item["path"])
            archive.writestr(item["path"], data)
    return buffer.getvalue()


def entry_point(files: list[dict]) -> str:
    """Welche Datei startet das Programm? main.*, app.*, index.* – sonst die einzige ausführbare."""
    runnable = [f["path"] for f in files if BY_EXT.get(_ext(f["path"]))]
    for stem in ("main", "app", "index", "run", "start", "programm"):
        for path in runnable:
            if path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() == stem:
                return path
    return runnable[0] if len(runnable) == 1 else ""


# --- Ausführen -------------------------------------------------------------------------------------------------------
def available_languages() -> dict[str, str]:
    out = {}
    for key, lang in LANGUAGES.items():
        if not lang["run"] and not lang.get("build"):
            continue
        if lang["bin"] == "python" or shutil.which(lang["bin"]):
            out[key] = lang["label"]
    return out


def _process_limit() -> int:
    """Höchstzahl der Prozesse und Threads dieses Systemkontos: was schon läuft plus Platz für das Programm. Ohne Grenze
    legt ein Programm, das sich endlos selbst startet, den ganzen Server lahm. macOS zählt nur Prozesse, keine Threads."""
    uid, running = os.getuid(), 0
    if sys.platform == "darwin":
        try:
            done = subprocess.run(["/bin/ps", "-axo", "uid="], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return 0
        running = done.stdout.split().count(str(uid))
        return running + 400 if running else 0
    try:
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    if os.stat(f"/proc/{name}").st_uid == uid:
                        running += len(os.listdir(f"/proc/{name}/task"))
                except OSError:
                    continue
    except OSError:
        return 0
    return running + 400


def _limits(timeout: int):
    if os.name != "posix":
        return None
    processes = _process_limit()

    def apply() -> None:  # läuft im Kindprozess vor dem Start
        import resource

        for limit, value in ((resource.RLIMIT_CPU, timeout + 5), (resource.RLIMIT_FSIZE, 50 * 1024 * 1024),
                             (resource.RLIMIT_CORE, 0)):
            try:
                resource.setrlimit(limit, (value, value))
            except (ValueError, OSError):
                pass
        if sys.platform.startswith("linux"):  # macOS kennt RLIMIT_AS nicht zuverlässig
            try:
                resource.setrlimit(resource.RLIMIT_AS, (2 * 1024 ** 3, 2 * 1024 ** 3))
            except (ValueError, OSError):
                pass
        if processes:
            try:
                resource.setrlimit(resource.RLIMIT_NPROC, (processes, processes))
            except (ValueError, OSError):
                pass
        os.setsid()
    return apply


def _env(home: str) -> dict:
    keep = {"PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP", "LANG", "GOROOT", "JAVA_HOME"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.update({"HOME": home, "USERPROFILE": home, "TMPDIR": home, "LANG": env.get("LANG") or "C.UTF-8",
                "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "GOCACHE": os.path.join(home, ".gocache"),
                "GOPATH": os.path.join(home, ".go"), "NO_COLOR": "1",
                "CLANG_MODULE_CACHE_PATH": os.path.join(home, ".cache", "clang")})
    return env


async def _exec(core: "Core", cmd: list[str], cwd: str, stdin: str, timeout: int) -> dict:
    cmd = await asyncio.to_thread(lambda: sandbox.wrap(cmd, cwd, core.config.data_dir))
    limits = await asyncio.to_thread(_limits, timeout)
    started = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=cwd, env=_env(cwd), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, preexec_fn=limits)
    except FileNotFoundError:
        return {"exit": 127, "stdout": "", "stderr": f"Programm „{cmd[0]}“ nicht gefunden.", "timeout": False,
                "seconds": 0.0}
    try:
        out, err = await asyncio.wait_for(proc.communicate((stdin or "").encode()), timeout=timeout)
        timed_out = False
    except asyncio.CancelledError:
        _kill(proc)  # Auftrag abgebrochen: das Programm nicht verwaist weiterlaufen lassen
        raise
    except asyncio.TimeoutError:
        timed_out = True
        try:
            if os.name == "posix":
                os.killpg(proc.pid, 9)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        out, err = await proc.communicate()
    _kill(proc)  # was das Programm im Hintergrund zurückgelassen hat
    return {"exit": proc.returncode if not timed_out else -9, "stdout": _cut(out), "stderr": _cut(err),
            "timeout": timed_out, "seconds": round(time.monotonic() - started, 2)}


def _kill(proc) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, 9)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _cut(data: bytes | None) -> str:
    text = (data or b"").decode("utf-8", errors="replace")
    if len(text) > MAX_OUTPUT_CHARS:
        half = MAX_OUTPUT_CHARS // 2
        text = text[:half] + f"\n… ({len(text) - MAX_OUTPUT_CHARS} Zeichen ausgelassen) …\n" + text[-half:]
    return text


def exec_allowed(core: "Core") -> bool:
    return core.get_bool("team_code_exec")


def check_exec(core: "Core", user: dict | None) -> None:
    """Darf dieser Nutzer hier Code ausführen? Ohne vollständige Sandbox nur Administratoren."""
    if not exec_allowed(core):
        raise CodeError("Code ausführen ist in den Einstellungen abgeschaltet (Einstellungen → AI Team).")
    if (user or {}).get("role") != "admin" and not sandbox.strict():
        raise CodeError(NO_SANDBOX)


NO_SANDBOX = ("Code ausführen dürfen auf diesem Server nur Administratoren: Das System kann fremde Programme nicht "
              "vollständig abschotten.")


async def run(core: "Core", workspace: str, path: str = "", stdin: str = "", timeout: int = DEFAULT_TIMEOUT,
              args: list[str] | None = None, *, user: dict | None) -> dict:
    """Programm des Arbeitsplatzes für ``user`` ausführen. Liefert Ausgabe, Rückgabewert und neu erzeugte Dateien."""
    await asyncio.to_thread(check_exec, core, user)
    files = listing(core, workspace)
    if not files:
        raise CodeError("Der Arbeitsplatz ist leer – erst Dateien schreiben.")
    path = clean_path(path) if path else entry_point(files)
    if not path:
        raise CodeError("Welche Datei soll starten? Bitte pfad angeben (z. B. main.py).")
    lang_key = BY_EXT.get(_ext(path))
    if not lang_key:
        if _ext(path) in (".html", ".htm"):
            raise CodeError("HTML läuft im Browser: Die Vorschau zeigt die Seite (Link im Ergebnis von "
                            "code_dateien), ausführen ist dafür nicht nötig.")
        raise CodeError(f"Für „{path}“ kenne ich keine Sprache zum Ausführen.")
    lang = LANGUAGES[lang_key]
    if lang_key not in available_languages():
        raise CodeError(f"{lang['label']} ist auf diesem Rechner nicht installiert ({lang['bin']} fehlt). Verfügbar: "
                        + ", ".join(available_languages().values()) + ".")
    timeout = int(max(5, min(MAX_TIMEOUT, timeout or DEFAULT_TIMEOUT)))
    args = [str(a)[:200] for a in (args or [])][:20]
    isolate = await asyncio.to_thread(sandbox.offline)
    with tempfile.TemporaryDirectory(prefix="aegis-code-") as tmp:
        before = materialize(core, workspace, tmp, files)
        subst = {"{python}": sys.executable, "{f}": path, "{o}": os.path.join(tmp, ".aegis-build", "programm")}
        steps = []
        if lang.get("build"):
            os.makedirs(os.path.join(tmp, ".aegis-build"), exist_ok=True)
            build = await _exec(core, [subst.get(p, p) for p in lang["build"]], tmp, "", timeout)
            steps.append({"schritt": "übersetzen", **build})
            if build["exit"] != 0:
                return _result(path, lang, steps, [], isolate)
        result = await _exec(core, [subst.get(p, p) for p in lang["run"]] + args, tmp, stdin, timeout)
        steps.append({"schritt": "ausführen", **result})
        produced = collect(core, workspace, tmp, before)
    return _result(path, lang, steps, produced, isolate)


def materialize(core: "Core", workspace: str, target_dir: str, files: list[dict] | None = None) -> dict[str, str]:
    """Dateien des Arbeitsplatzes in einen Ordner schreiben. Liefert Pfad → Prüfsumme (um Neues zu erkennen)."""
    before: dict[str, str] = {}
    for item in files if files is not None else listing(core, workspace):
        data, _ = read(core, workspace, item["path"])
        target = Path(target_dir, item["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        before[item["path"]] = hashlib.sha1(data).hexdigest()
    return before


def _path_of(handle: int, file: Path) -> str:
    """Wo die geöffnete Datei wirklich liegt – vom System erfragt, nicht aus dem Namen, der inzwischen vertauscht sein kann."""
    if os.path.isdir("/proc/self/fd"):
        return os.path.realpath(f"/proc/self/fd/{handle}")
    if sys.platform == "darwin":
        import fcntl

        try:
            return os.fsdecode(fcntl.fcntl(handle, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
        except OSError:
            return ""
    return os.path.realpath(file)


def _read_plain(file: Path, root: str, limit: int) -> bytes | None:
    """Inhalt einer Datei, die wirklich in ``root`` liegt. Das Programm bestimmt, was im Ordner steht: Ein Link auf den
    Schlüssel von Ægis darf nicht dazu führen, dass Ægis selbst ihn liest und ins Projekt legt."""
    try:
        handle = os.open(file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                         | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    with os.fdopen(handle, "rb") as opened:
        info = os.fstat(handle)
        where = _path_of(handle, file)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 or not where.startswith(root + os.sep):
            return None
        data = opened.read(limit + 1)
    return data if len(data) <= limit else None


_COLLECT_SKIP = (".aegis-build/", ".go/", ".gocache/", ".cache/", "__pycache__/", ".pytest_cache/", "node_modules/")


def collect(core: "Core", workspace: str, source_dir: str, before: dict[str, str], limit: int = 20) -> list[str]:
    """Vom Programm neu geschriebene oder geänderte Dateien zurück in den Arbeitsplatz holen."""
    produced: list[str] = []
    max_file = limits_for(workspace)[1]
    root = os.path.realpath(source_dir)
    for file in sorted(Path(source_dir).rglob("*")):
        if file.is_symlink() or not file.is_file():
            continue
        rel = file.relative_to(source_dir).as_posix()
        if rel.startswith(_COLLECT_SKIP) or any(f"/{d}" in "/" + rel for d in _COLLECT_SKIP):
            continue
        try:
            rel = clean_path(rel)
        except CodeError:
            continue
        data = _read_plain(file, root, max_file)
        if data is None or before.get(rel) == hashlib.sha1(data).hexdigest():
            continue
        try:
            write(core, workspace, rel, data, binary=_ext(rel) not in TEXT_EXT)
            produced.append(rel)
        except CodeError:
            continue
        if len(produced) >= limit:
            break
    return produced


# --- Tests ------------------------------------------------------------------------------------------------------------
def _has_module(name: str) -> bool:
    try:
        return subprocess.run([sys.executable, "-c", f"import {name}"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def test_plan(files: list[dict]) -> list[dict]:
    """Welche Tests liegen im Projekt und womit laufen sie? Python (pytest oder unittest) und JavaScript (node --test)."""
    paths = [f["path"] for f in files]
    plans = []
    py_tests = [p for p in paths if re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", p)]
    if py_tests:
        if _has_module("pytest"):
            plans.append({"label": "Python (pytest)", "argv": ["{python}", "-m", "pytest", "-q", "-p", "no:cacheprovider"]})
        else:
            start = "tests" if any(p.startswith("tests/") for p in py_tests) else "."
            plans.append({"label": "Python (unittest)", "argv": ["{python}", "-m", "unittest", "discover", "-s", start,
                                                                 "-t", ".", "-p", "test*.py", "-v"]})
    js_tests = [p for p in paths if re.search(r"\.test\.(m?js|cjs)$|(^|/)test/[^/]+\.(m?js|cjs)$", p)]
    if js_tests and shutil.which("node"):
        plans.append({"label": "JavaScript (node --test)", "argv": ["node", "--test", *js_tests[:40]]})
    return plans


def parse_test_counts(label: str, text: str, exit_code: int) -> dict:
    passed = failed = 0
    if "pytest" in label:
        m = re.search(r"(\d+) passed", text)
        passed = int(m.group(1)) if m else 0
        m = re.search(r"(\d+) (?:failed|error)", text)
        failed = int(m.group(1)) if m else 0
    elif "unittest" in label:
        m = re.search(r"Ran (\d+) tests?", text)
        total = int(m.group(1)) if m else 0
        m = re.search(r"FAILED \((?:failures=(\d+))?(?:, )?(?:errors=(\d+))?", text)
        failed = (int(m.group(1) or 0) + int(m.group(2) or 0)) if m else 0
        passed = max(0, total - failed)
    else:
        m = re.search(r"# pass (\d+)", text)
        passed = int(m.group(1)) if m else 0
        m = re.search(r"# fail (\d+)", text)
        failed = int(m.group(1)) if m else 0
    if exit_code != 0 and not failed:
        failed = 1
    return {"bestanden": passed, "fehlgeschlagen": failed}


async def run_tests(core: "Core", workspace: str, timeout: int = 180, *, user: dict | None) -> dict:
    """Alle Tests des Projekts für ``user`` ausführen (abgeschottet wie ``run``). Ergebnis je Testart plus Summe."""
    await asyncio.to_thread(check_exec, core, user)
    files = listing(core, workspace)
    plans = test_plan(files)
    if not plans:
        raise CodeError("Keine Tests gefunden. Lege sie z. B. als tests/test_*.py (Python) oder *.test.js (Node) an.")
    timeout = int(max(10, min(MAX_TIMEOUT, timeout)))
    isolate = await asyncio.to_thread(sandbox.offline)
    runs = []
    with tempfile.TemporaryDirectory(prefix="aegis-tests-") as tmp:
        materialize(core, workspace, tmp, files)
        for plan in plans:
            argv = [sys.executable if part == "{python}" else part for part in plan["argv"]]
            result = await _exec(core, argv, tmp, "", timeout)
            text = result["stdout"] + "\n" + result["stderr"]
            counts = parse_test_counts(plan["label"], text, result["exit"])
            runs.append({"art": plan["label"], "ok": result["exit"] == 0 and not result["timeout"], **counts,
                         "sekunden": result["seconds"], "ausgabe": _cut(text.strip().encode())[-4000:]})
    return {"ok": all(r["ok"] for r in runs), "bestanden": sum(r["bestanden"] for r in runs),
            "fehlgeschlagen": sum(r["fehlgeschlagen"] for r in runs), "laeufe": runs, "ohne_netzwerk": isolate}


# --- Ordner einlesen und zurückschreiben -----------------------------------------------------------------------------
def import_files(core: "Core", workspace: str, items: list[tuple[str, bytes]]) -> dict:
    """Dateien (Pfad, Inhalt) übernehmen – z. B. aus einem hochgeladenen Ordner oder ZIP. Unpassendes wird übersprungen."""
    done, skipped = [], []
    for path, data in items:
        parts = path.replace("\\", "/").split("/")
        if any(part in SKIP_DIRS or part.startswith(".") for part in parts[:-1]) or parts[-1].startswith("."):
            skipped.append(path)
            continue
        try:
            write(core, workspace, path, data, binary=_ext(path) not in TEXT_EXT)
            done.append(path)
        except CodeError:
            skipped.append(path)
    return {"uebernommen": len(done), "uebersprungen": len(skipped), "dateien": done[:50],
            "nicht_uebernommen": skipped[:20]}


def import_zip(core: "Core", workspace: str, data: bytes) -> dict:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise CodeError("Das ist keine ZIP-Datei.") from exc
    names = [n for n in archive.namelist() if not n.endswith("/")]
    prefix = os.path.commonprefix(names)
    prefix = prefix[:prefix.rfind("/") + 1] if "/" in prefix else ""
    items, total = [], 0
    for name in names[:PROJECT_MAX_FILES]:
        info = archive.getinfo(name)
        if info.file_size > PROJECT_MAX_FILE_BYTES:
            continue
        total += info.file_size
        if total > PROJECT_MAX_TOTAL_BYTES:  # stark gepackte Archive: vor dem Auspacken aufhören
            raise CodeError(f"Entpackt ist das Archiv größer als {PROJECT_MAX_TOTAL_BYTES // 1_000_000} MB.")
        try:
            items.append((name[len(prefix):], archive.read(name)))
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as exc:
            raise CodeError("Das ZIP-Archiv ist beschädigt oder mit einem Passwort geschützt.") from exc
    return import_files(core, workspace, items)


def import_tree(core: "Core", workspace: str, root: str) -> dict:
    """Einen Ordner auf diesem Rechner einlesen (Abhängigkeiten, Build-Ordner und versteckte Dateien bleiben draußen)."""
    base = Path(root)
    items = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            file = Path(dirpath, name)
            try:
                if file.is_symlink() or file.stat().st_size > PROJECT_MAX_FILE_BYTES:
                    continue
                items.append((file.relative_to(base).as_posix(), file.read_bytes()))
            except OSError:
                continue
            if len(items) >= PROJECT_MAX_FILES:
                break
    return import_files(core, workspace, items)


def export_tree(core: "Core", workspace: str, root: str) -> dict:
    """Den Arbeitsplatz in einen Ordner schreiben – nur Dateien, die sich unterscheiden; nichts außerhalb, nichts löschen."""
    base = Path(root).resolve()
    written = []
    for item in listing(core, workspace):
        target = (base / item["path"]).resolve()
        if base not in target.parents:
            continue
        data, _ = read(core, workspace, item["path"])
        try:
            if target.exists() and target.read_bytes() == data:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            written.append(item["path"])
        except OSError:
            continue
    return {"geschrieben": len(written), "dateien": written[:50]}


def _result(path: str, lang: dict, steps: list[dict], produced: list[str], isolate: bool) -> dict:
    last = steps[-1]
    return {"datei": path, "sprache": lang["label"], "ok": last["exit"] == 0 and not last["timeout"],
            "rueckgabewert": last["exit"], "zeitlimit_ueberschritten": last["timeout"], "sekunden": last["seconds"],
            "ausgabe": last["stdout"], "fehler": last["stderr"],
            "schritte": [{k: v for k, v in s.items() if k in ("schritt", "exit", "seconds")} for s in steps],
            "neue_dateien": produced, "ohne_netzwerk": isolate}


# --- Vorschau ---------------------------------------------------------------------------------------------------------
def _secret(core: "Core") -> bytes:
    secret = core.get("team_code_secret")
    if not secret:
        secret = secrets.token_hex(32)
        core.set("team_code_secret", secret)
    return secret.encode()


def sign(core: "Core", workspace: str, expires: int) -> str:
    return hmac.new(_secret(core), f"{workspace}:{expires}".encode(), hashlib.sha256).hexdigest()[:32]


def preview_url(core: "Core", workspace: str, path: str = "index.html") -> str:
    expires = int(time.time()) + PREVIEW_SECONDS
    return f"/api/team/code/view/{workspace}/{expires}/{sign(core, workspace, expires)}/{path}"


def check_signature(core: "Core", workspace: str, expires: int, signature: str) -> bool:
    if expires < time.time():
        return False
    return hmac.compare_digest(sign(core, workspace, expires), signature or "")


def mime_for(path: str) -> str:
    return MIME.get(_ext(path), "text/plain; charset=utf-8" if _ext(path) in TEXT_EXT else "application/octet-stream")


PREVIEW_CSP = ("sandbox allow-scripts allow-forms allow-modals allow-popups; default-src 'self' data: blob: "
               "'unsafe-inline' 'unsafe-eval' https:; connect-src 'self' https:; frame-ancestors 'self'")
