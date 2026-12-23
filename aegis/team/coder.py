"""Leitplanken für den Coding-Agent (Kai) – damit auch kleine, schwache lokale Modelle wirklich Dateien liefern.

Kleine Modelle behaupten gern „Ich habe die Datei erstellt“, ohne ein Werkzeug aufzurufen, oder schreiben den Code
nur als Codeblock in die Antwort. Deshalb vertraut Ægis nicht auf die Behauptung, sondern auf den Projektordner:

- ``extract_files``: Dateien aus Codeblöcken (```html index.html …```) und aus Werkzeugaufrufen, die als JSON im
  Text stehen, herausholen – ``rescue`` speichert sie für das Modell.
- ``snapshot``/``diff``: Was hat sich im Ordner wirklich geändert? Ohne Änderung wird nachgefordert, und eine
  Erfolgsmeldung ohne Änderung gibt es nicht.
- ``review``: einfache, harte Prüfungen (zu kurze Seite, fehlende Dateien, Platzhalter, Syntaxfehler, im Auto-Modus
  keine Tests) als Futter für eine Prüfrunde.
- ``run_rounds``: Programmieraufträge ohne Zeitbudget (2026-11-23):
  Bauen, Prüfrunden nur solange Ægis echte Mängel findet, eine Selbstkontrolle gegen den Auftrag – dann fertig und der
  Arbeitsbericht mit dem, was Ægis selbst nachgeprüft hat. „Jetzt abschließen“ und „Abbrechen“ greifen sofort.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from .. import servertext
from ..db import now
from ..agent.bausteine import BLOCKS, block
from . import code

if TYPE_CHECKING:
    from .service import TeamService

# --- Dateien aus der Antwort -----------------------------------------------------------------------------------------
_PATH = re.compile(r"(?<![\w/.-])((?:[\w-]+/)*[\w.-]*\w\.(?:html?|css|m?js|cjs|jsx|tsx?|json|py|md|txt|svg|sh|sql|"
                   r"ya?ml|toml|csv|xml|go|rs|rb|php|java|kt|c|h|cpp|hpp|cs|swift|lua|ini|cfg|env\.example))(?![\w/-])",
                   re.I)
_FENCE_OPEN = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*(.*)$")
_SHELL = {"bash", "sh", "shell", "console", "zsh", "cmd", "powershell", "ps", "terminal", "text", "plaintext", "output"}
_DEFAULTS = {"html": "index.html", "htm": "index.html", "css": "style.css", "javascript": "script.js", "js": "script.js",
             "python": "main.py", "py": "main.py"}
_LANG_EXT = {"html": (".html", ".htm"), "css": (".css",), "javascript": (".js", ".mjs"), "js": (".js", ".mjs"),
             "python": (".py",), "py": (".py",)}
_NAME_LINE = re.compile(r"^\s*(?:<!--|//|#|/\*|--|;)\s*(?:datei|file|dateiname|filename|pfad)?\s*:?\s*"
                        r"(?P<path>[\w./-]+\.\w{1,8})\s*(?:-->|\*/)?\s*$", re.I)
_PARTIAL = re.compile(r"^\s*(?://|#|<!--|/\*)?\s*(?:\.\.\.|…)\s*(?:\(?\s*(?:rest|weitere|unverändert|wie (?:vorher|"
                      r"bisher|oben)|existing|remaining|der rest|restlicher)[^\n]*)?(?:-->|\*/)?\s*$", re.I | re.M)
_TOOL_HINT = re.compile(r'"(?:name|function|pfad|path|arguments|parameters)"\s*:')


def _blocks(text: str) -> list[dict]:
    """Codeblöcke mit Info-Zeile, Inhalt und den zwei Zeilen davor. Ein nicht geschlossener letzter Block zählt mit
    (kleine Modelle hören manchmal einfach auf)."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    out, i = [], 0
    while i < len(lines):
        match = _FENCE_OPEN.match(lines[i])
        if not match:
            i += 1
            continue
        fence, info = match.group(1), match.group(2).strip()
        before = [ln for ln in lines[max(0, i - 3):i] if ln.strip()][-2:]
        body, j, closed = [], i + 1, False
        while j < len(lines):
            if lines[j].strip().startswith(fence[0] * 3) and not lines[j].strip().strip(fence[0]):
                closed = True
                break
            body.append(lines[j])
            j += 1
        out.append({"info": info, "body": "\n".join(body), "before": before, "closed": closed})
        i = j + 1
    return out


def _name_from(info: str, body: str, before: list[str]) -> tuple[str, str, str]:
    """(Pfad, Sprache, Inhalt) – Pfad leer, wenn der Block keinen Namen trägt."""
    parts = info.replace("title=", " ").replace("file=", " ").replace(":", " ").replace('"', " ").split()
    lang = (parts[0].lower() if parts and not _PATH.fullmatch(parts[0]) else "")
    for part in parts:
        if _PATH.fullmatch(part):
            return part, lang, body
    first = body.split("\n", 1)
    named = _NAME_LINE.match(first[0]) if first and first[0] else None
    if named and _PATH.fullmatch(named.group("path")):
        return named.group("path"), lang, first[1] if len(first) > 1 else ""
    for line in reversed(before):
        if len(line) > 140:
            continue
        found = _PATH.findall(line.replace("*", " ").replace("`", " "))
        if found:
            return found[-1], lang, body
    return "", lang, body


def _tool_calls_in_text(text: str) -> list[dict]:
    """Werkzeugaufrufe, die ein Modell als JSON in den Text schreibt statt sie aufzurufen."""
    out, decoder, pos = [], json.JSONDecoder(), 0
    text = text or ""
    while True:
        start = text.find("{", pos)
        if start < 0:
            break
        pos = start + 1
        if not _TOOL_HINT.search(text[start:start + 240]):
            continue
        try:
            obj, end = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        fn = obj.get("function")
        name = (fn.get("name") if isinstance(fn, dict) else fn) or obj.get("name") or ""
        args = obj.get("arguments") or obj.get("parameters") or obj.get("args") or \
            (fn.get("arguments") if isinstance(fn, dict) else None) or obj
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                continue
        if not isinstance(args, dict):
            continue
        path = args.get("pfad") or args.get("path") or args.get("datei")
        content = args.get("inhalt") if "inhalt" in args else args.get("content")
        if path and isinstance(content, str) and (not name or "schreib" in str(name) or "write" in str(name)):
            out.append({"path": str(path), "content": content, "how": "werkzeug-text"})
            pos = end
    return out


def extract_files(text: str) -> list[dict]:
    """Alle Dateien, die in einer Antwort stecken: benannte Codeblöcke, unbenannte HTML/CSS/JS/Python-Blöcke mit
    passendem Standardnamen und Werkzeugaufrufe im Text. Spätere Blöcke derselben Datei gewinnen."""
    found: dict[str, dict] = {}
    unnamed: list[tuple[str, str]] = []
    for item in _tool_calls_in_text(text):
        found[item["path"]] = item
    for block in _blocks(text):
        path, lang, body = _name_from(block["info"], block["body"], block["before"])
        body = body.strip("\n")
        if not body.strip() or (not block["closed"] and body.count("\n") < 3):
            continue
        if path:
            if lang in _SHELL and not path.endswith(".sh"):
                continue
            found[path] = {"path": path, "content": body + "\n", "how": "codeblock"}
        elif lang not in _SHELL and (body.count("\n") >= 1 or len(body) > 60):
            if not lang and re.search(r"<!doctype html|<html[\s>]", body, re.I):
                lang = "html"
            if lang in _DEFAULTS:
                unnamed.append((lang, body))
    html = next((f["content"] for f in found.values() if f["path"].lower().endswith((".html", ".htm"))), "")
    html = html or next((b for lang, b in unnamed if lang in ("html", "htm")), "")
    linked = {"css": re.findall(r'href=["\']([\w./-]+\.css)["\']', html),
              "js": re.findall(r'src=["\']([\w./-]+\.m?js)["\']', html)}
    seen_lang: set[str] = set()
    for lang, body in reversed(unnamed):  # der letzte Block einer Sprache gilt
        key = "js" if lang in ("javascript", "js") else lang
        if key in seen_lang:
            continue
        seen_lang.add(key)
        target = (linked.get(key) or [""])[0] or _DEFAULTS[lang]
        if any(f["path"].lower().endswith(_LANG_EXT[lang]) for f in found.values()) and not linked.get(key):
            continue  # es gibt schon eine benannte Datei dieser Sprache – unbenannter Block ist wohl ein Auszug
        found.setdefault(target, {"path": target, "content": body + "\n", "how": "codeblock"})
    return list(found.values())


def rescue(core, workspace: str, text: str, written: set[str] | None = None) -> dict:
    """Dateien aus der Antwort speichern, die das Modell nicht selbst geschrieben hat. Auszüge mit „…“ überschreiben
    keine vorhandene, deutlich längere Datei."""
    written = {code.clean_path(p) for p in (written or set()) if p}
    saved, skipped = [], []
    for item in extract_files(text):
        try:
            path = code.clean_path(item["path"])
        except code.CodeError:
            continue
        if path in written:
            continue
        try:
            old = code.read_text(core, workspace, path)
        except code.CodeError:
            old = None
        if old is not None and old.strip() == item["content"].strip():
            continue
        if old is not None and _PARTIAL.search(item["content"]) and len(item["content"]) < 0.7 * len(old):
            skipped.append({"pfad": path, "grund": "nur ein Auszug mit „…“ – die vollständige Datei bleibt"})
            continue
        try:
            code.write(core, workspace, path, item["content"])
        except code.CodeError as exc:
            skipped.append({"pfad": path, "grund": str(exc)})
            continue
        saved.append({"pfad": path, "neu": old is None, "wie": item["how"], "bytes": len(item["content"].encode())})
    return {"saved": saved, "skipped": skipped}


# --- Was hat sich wirklich geändert? ---------------------------------------------------------------------------------
def snapshot(core, workspace: str) -> dict[str, str]:
    rows = core.db.q("SELECT path, content FROM team_code WHERE workspace = ?", (workspace,))
    return {r["path"]: hashlib.sha1((r["content"] or "").encode("utf-8", "replace")).hexdigest() for r in rows}


def diff(before: dict[str, str], after: dict[str, str]) -> dict[str, list[str]]:
    return {"neu": sorted(p for p in after if p not in before),
            "geaendert": sorted(p for p in after if p in before and before[p] != after[p]),
            "geloescht": sorted(p for p in before if p not in after)}


def changed(d: dict[str, list[str]]) -> bool:
    return bool(d["neu"] or d["geaendert"] or d["geloescht"])


def diff_text(d: dict[str, list[str]]) -> str:
    parts = []
    for key, label in (("neu", "neu"), ("geaendert", "geändert"), ("geloescht", "gelöscht")):
        if d[key]:
            parts.append(f"{label}: " + ", ".join(d[key][:8]) + (" …" if len(d[key]) > 8 else ""))
    return "; ".join(parts) or "keine Datei geändert"


# --- Erkennen, ob Dateien erwartet oder behauptet werden ------------------------------------------------------------
_WANTS = re.compile(r"\b(bau\w*|erstell\w*|programmier\w*|schreib\w*|entwickl\w*|änder\w*|aender\w*|verbesser\w*|"
                    r"füg\w*|ergänz\w*|erweiter\w*|implementier\w*|überarbeit\w*|repar\w*|behebe?\w*|fix\w*|"
                    r"mach\w* (?:mir |eine?n? |das |die )|leg\w* .{0,30}an)\b|\b(html|webseite|website|seite|app|spiel|"
                    r"skript|script|programm|datei|code|tool|rechner|formular|landingpage)\b", re.I)
_CLAIMS = re.compile(r"\b(erstellt|angelegt|gebaut|geschrieben|gespeichert|implementiert|hinzugefügt|umgesetzt|"
                     r"eingebaut|aktualisiert|überarbeitet|verbessert|programmiert|entwickelt|ergänzt|erweitert|"
                     r"fertig|abgelegt)\b", re.I)


def wants_files(text: str) -> bool:
    return bool(_WANTS.search(text or ""))


def claims_work(text: str) -> bool:
    return bool(_CLAIMS.search(text or ""))


FORMAT_RULES = BLOCKS["programmieren"].default  # änderbar unter Einstellungen → Systemprompt → Bausteine

NUDGE = (
    "Achtung: Im Projektordner ist nichts angekommen – es wurde keine Datei gespeichert. Behaupte nichts, was nicht "
    "passiert ist. Schreibe die Dateien jetzt wirklich: Rufe für jede Datei code_datei_schreiben auf (pfad und "
    "vollständiger inhalt). Wenn du keine Werkzeuge aufrufen kannst, gib jede Datei vollständig als Codeblock aus – "
    "erste Zeile: drei Backticks, die Sprache, ein Leerzeichen und der Dateiname, z. B. ```html index.html")


def nudge_text(review_notes: list[str] | None = None) -> str:
    extra = ("\n\nWas noch fehlt:\n" + "\n".join(f"- {n}" for n in review_notes[:5])) if review_notes else ""
    return NUDGE + extra


# --- Nachprüfen --------------------------------------------------------------------------------------------------------
_PLACEHOLDER = re.compile(r"\b(TODO|FIXME|lorem ipsum|platzhalter|hier kommt|hier steht|coming soon|"
                          r"dein code hier|your code here)\b", re.I)


def _syntax(path: str, text: str) -> str:
    """Syntaxfehler in Python- und JavaScript-Dateien (ohne den Code auszuführen)."""
    if path.endswith(".py"):
        try:
            compile(text, path, "exec")
        except SyntaxError as exc:
            return f"{path}: Syntaxfehler in Zeile {exc.lineno}: {exc.msg}"
        return ""
    if path.endswith((".js", ".mjs", ".cjs")) and shutil.which("node"):
        with tempfile.TemporaryDirectory(prefix="aegis-check-") as tmp:
            target = Path(tmp) / Path(path).name
            target.write_text(text, encoding="utf-8")
            try:
                result = subprocess.run(["node", "--check", str(target)], capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                return ""
            if result.returncode != 0:
                line = next((ln for ln in result.stderr.splitlines() if "Error" in ln), "Syntaxfehler")
                return f"{path}: {line.strip()[:160]}"
    return ""


def review(core, workspace: str, task_text: str = "", require_tests: bool = False) -> list[str]:
    """Harte Befunde, die jedes Modell abarbeiten kann – Grundlage für die nächste Verbesserungsrunde."""
    files = code.listing(core, workspace)
    if not files:
        return ["Es gibt noch keine einzige Datei im Projektordner."]
    notes: list[str] = []
    paths = {f["path"] for f in files}
    texts: dict[str, str] = {}
    for f in files[:40]:
        if f["binary"] or f["size"] > 200_000:
            continue
        try:
            texts[f["path"]] = code.read_text(core, workspace, f["path"])
        except code.CodeError:
            continue
    for path, text in texts.items():
        low = path.lower()
        if low.endswith((".html", ".htm")):
            lines = text.count("\n") + 1
            if lines < 15 and len(text) < 900:  # nur wirklich dürftige Seiten – sonst endlose Runden
                notes.append(f"{path} ist sehr knapp ({lines} Zeilen) – baue die Seite vollständig und ansprechend aus.")
            if "viewport" not in text:
                notes.append(f"{path}: <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"> fehlt "
                             f"(auf dem Handy unbrauchbar).")
            if "<style" not in text and not re.search(r'\.css["\']', text):
                notes.append(f"{path} hat kein Design: es gibt weder <style> noch eine CSS-Datei.")
            if "<title" not in text:
                notes.append(f"{path}: <title> fehlt.")
            for ref in re.findall(r'(?:src|href)=["\']([^"\'#?:]+\.(?:css|m?js|png|jpe?g|svg|json))["\']', text):
                ref = ref.lstrip("./")
                if ref and not ref.startswith("/") and ref not in paths:
                    notes.append(f"{path} verweist auf {ref}, aber die Datei fehlt.")
            for script in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", text, re.S | re.I)[:3]:
                problem = _syntax("inline.js", script) if script.strip() else ""
                if problem:
                    notes.append(f"{path}: Skript im HTML – {problem.split(': ', 1)[-1]}")
        problem = _syntax(path, text)
        if problem:
            notes.append(problem)
        hit = _PLACEHOLDER.search(text)
        if hit and not low.endswith(".md"):
            notes.append(f"{path} enthält noch einen Platzhalter („{hit.group(0)}“).")
    if require_tests and not code.test_plan(files):
        notes.append("Es gibt noch keine Tests (Python: tests/test_*.py, JavaScript: *.test.js) – schreibe welche.")
    return list(dict.fromkeys(notes))[:10]


def files_context(core, workspace: str, budget: int = 9000) -> str:
    """Der aktuelle Stand der wichtigsten Dateien für die nächste Runde – kleine Modelle lesen sonst nicht nach."""
    files = [f for f in code.listing(core, workspace) if not f["binary"]]
    if not files:
        return ""
    entry = code.entry_point(files)
    order = sorted(files, key=lambda f: (f["path"] != entry, not f["path"].lower().endswith((".html", ".htm")),
                                         f["size"]))
    parts, used, skipped = [], 0, []
    for f in order:
        try:
            text = code.read_text(core, workspace, f["path"])
        except code.CodeError:
            continue
        if used + len(text) > budget:
            skipped.append(f["path"])
            continue
        used += len(text)
        lang = Path(f["path"]).suffix.lstrip(".") or "text"
        parts.append(f"```{lang} {f['path']}\n{text.rstrip()}\n```")
    out = "## Aktueller Stand im Projektordner\n" + "\n\n".join(parts)
    if skipped:
        out += ("\n\nWeitere Dateien (zu lang zum Mitschicken – bei Bedarf mit code_datei_lesen lesen): "
                + ", ".join(skipped[:20]))
    return out


# --- Runden: Bauen, Prüfen, Selbstkontrolle, Bericht -----------------------------------------------------------------
MAX_CHECK_ROUNDS = 5  # Prüfrunden nach dem Bauen – Kai soll ein Ende finden
ROUND_SECONDS = 30 * 60  # eine einzelne Runde (Modellaufruf mit Werkzeugen) darf so lange dauern
SAFETY_SECONDS = 3 * 3600  # Notbremse für den ganzen Auftrag, falls ein Modell hängt
DONE_WORDS = re.compile(r"^\W*(fertig|erledigt|alles erledigt|done)\W*$", re.I)


def _status(svc: "TeamService", task_id: str) -> str:
    """'' = weiterarbeiten, 'abgebrochen' = sofort aufhören, 'abschliessen' = mit dem Stand fertig machen."""
    row = svc.task_row(task_id)
    if row["status"] != "laeuft":
        return "abgebrochen"
    state = json.loads(row["state"] or "{}")
    if state.get("stop"):
        return "abschliessen"
    if row["started_at"] and now() - row["started_at"] > SAFETY_SECONDS:
        return "abschliessen"
    return ""


async def turn(svc: "TeamService", task_id: str, coro, timeout: float = ROUND_SECONDS) -> dict | None:
    """Ein Modellaufruf, den „Jetzt abschließen“ und „Abbrechen“ sofort beenden können (TeamService.stop_task)."""
    job = asyncio.ensure_future(coro)
    turns = svc.__dict__.setdefault("_turns", {})
    turns[task_id] = job
    try:
        return await asyncio.wait_for(job, timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if not job.done():
            job.cancel()
        if asyncio.current_task() and asyncio.current_task().cancelling():
            raise
        return None
    finally:
        if turns.get(task_id) is job:
            turns.pop(task_id, None)


async def _round(svc: "TeamService", row: dict, user: dict, conv_id: str, prompt: str, expect_files: bool) -> dict | None:
    from ..agent.runner import run_agent

    return await turn(svc, row["id"], run_agent(svc.core, user, conv_id, prompt, channel="auftrag",
                                                expect_files=expect_files))


def _progress(svc: "TeamService", task_id: str, value: int) -> None:
    svc.update_state(task_id, progress=int(max(0, min(99, value))))


async def _check_tests(svc: "TeamService", row: dict, workspace: str) -> dict | None:
    """Tests laufen lassen – von Ægis selbst, nicht auf Zuruf des Modells – und im Auftrag vermerken."""
    if not code.exec_allowed(svc.core) or not code.test_plan(code.listing(svc.core, workspace)):
        return None
    try:
        result = await code.run_tests(svc.core, workspace, user=svc.core.user_by_id(row["user_id"]))
    except code.CodeError:
        return None
    svc.update_state(row["id"], tests={k: result[k] for k in ("ok", "bestanden", "fehlgeschlagen")}
                     | {"laeufe": [{k: r[k] for k in ("art", "ok", "bestanden", "fehlgeschlagen", "sekunden")}
                                   for r in result["laeufe"]], "von": "Ægis"})
    if workspace.startswith("p-"):
        from . import projects

        projects.save_state(svc.core, workspace[2:], last_tests={k: result[k] for k in ("ok", "bestanden",
                                                                                        "fehlgeschlagen")})
    return result


def _tests_line(result: dict | None) -> str:
    if not result:
        return ""
    return f"{result['bestanden']} bestanden, alle grün" if result["ok"] else \
        f"{result['bestanden']} bestanden, {result['fehlgeschlagen']} fehlgeschlagen"


def _failing_output(result: dict | None) -> str:
    if not result or result["ok"]:
        return ""
    run = next((r for r in result["laeufe"] if not r["ok"]), None)
    return (run or {}).get("ausgabe", "")[-1500:]


SELF_CHECK = (
    "Selbstkontrolle: Geh deinen Auftrag Punkt für Punkt durch und vergleiche ihn mit dem aktuellen Stand unten. Fehlt "
    "etwas oder funktioniert etwas nicht, behebe es jetzt (immer die ganze Datei neu schreiben). Ist alles erledigt, "
    "antworte nur mit dem Wort: FERTIG")


async def run_rounds(svc: "TeamService", row: dict, user: dict, conv_id: str, prompt: str, closing: str) -> dict:
    """Programmierauftrag ohne Zeitbudget. Liefert {message, answer, rounds, diff, tests, ok, error, aborted, early}."""
    core = svc.core
    task_id = row["id"]
    workspace = code.workspace_for(core, conv_id)
    first = snapshot(core, workspace)
    history: list[dict] = []
    message = None
    auto = bool(json.loads(row["state"] or "{}").get("auto"))

    def note(text: str) -> None:
        svc.step(task_id, text)

    def result(**values) -> dict:
        return {"message": message, "rounds": history, "diff": diff(first, snapshot(core, workspace)),
                "tests": values.pop("tests", None), "ok": False, "aborted": False, "early": False, **values}

    # 1. Bauen – mit bis zu zwei Nachforderungen, falls nichts im Ordner ankommt
    _progress(svc, task_id, 10)
    build_prompt = (f"{prompt}\n\nBaue jetzt eine vollständige, lauffähige Fassung und lege alle Dateien wirklich an. "
                    "Antworte danach nur kurz, welche Dateien du angelegt hast – den Arbeitsbericht schreibst du erst, "
                    "wenn Ægis darum bittet.\n\n" + block(core, "programmieren"))
    for tries in range(3):
        before = snapshot(core, workspace)
        answer = await _round(svc, row, user, conv_id, build_prompt, True)
        message = answer or message
        stop = _status(svc, task_id)
        if stop == "abgebrochen":
            return result(aborted=True)
        if answer is not None and answer["meta"].get("error"):
            return result(error=str(answer["meta"]["error"])[:300])
        d = diff(before, snapshot(core, workspace))
        history.append({"runde": "Bauen", "diff": d, "ts": now()})
        if changed(d):
            note(f"Gebaut: {diff_text(d)}.")
            break
        if stop:
            break
        note("Keine Datei im Projektordner angekommen – Ægis fordert nach.")
        build_prompt = nudge_text(review(core, workspace, require_tests=auto))
    _progress(svc, task_id, 45)

    # 2. Prüfen: nur solange Ægis echte Mängel findet, dann eine Selbstkontrolle gegen den Auftrag – dann fertig
    tests = await _check_tests(svc, row, workspace)
    self_checked, idle = False, 0
    for number in range(1, MAX_CHECK_ROUNDS + 1):
        if not changed(diff(first, snapshot(core, workspace))) or _status(svc, task_id):
            break
        notes = review(core, workspace, row["instruction"], require_tests=auto)
        failing = _failing_output(tests)
        if notes or failing:
            text = f"Prüfrunde {number}. Der Auftrag:\n{row['instruction'][:1500]}\n\n"
            if failing:
                text += f"Die Tests schlagen fehl – behebe das zuerst:\n```\n{failing}\n```\n\n"
            if notes:
                text += "Ægis hat geprüft und das gefunden – behebe es:\n" + "\n".join(f"- {n}" for n in notes) + "\n\n"
            text += ("Ändere echte Dateien (immer die ganze Datei neu schreiben) und antworte danach in einem Satz, was "
                     "du geändert hast.\n\n" + files_context(core, workspace) + "\n\n" + FORMAT_RULES)
            label, expect = f"Prüfrunde {number}", True
        elif not self_checked:
            self_checked = True
            text = (f"{SELF_CHECK}\n\nDer Auftrag:\n{row['instruction'][:1500]}\n\n"
                    + files_context(core, workspace) + "\n\n" + FORMAT_RULES)
            label, expect = "Selbstkontrolle", False
        else:
            break
        before = snapshot(core, workspace)
        answer = await _round(svc, row, user, conv_id, text, expect)
        message = answer or message
        if _status(svc, task_id) == "abgebrochen":
            return result(aborted=True, tests=tests)
        d = diff(before, snapshot(core, workspace))
        history.append({"runde": label, "schwerpunkt": "", "diff": d, "ts": now()})
        _progress(svc, task_id, 45 + number * 9)
        if changed(d):
            idle = 0
            tests = await _check_tests(svc, row, workspace) or tests
            line = _tests_line(tests)
            note(f"{label}: {diff_text(d)}." + (f" Tests: {line}." if line else ""))
            continue
        if label == "Selbstkontrolle":
            note("Selbstkontrolle: Kai meldet „fertig“." if DONE_WORDS.match((answer or {}).get("content", "").strip())
                 else "Selbstkontrolle: nichts mehr zu ändern.")
            break
        idle += 1
        note(f"{label}: " + "nichts geändert.")
        if idle >= 2:
            break

    # 3. Bericht – Ægis ergänzt, was es selbst nachgeprüft hat
    total = diff(first, snapshot(core, workspace))
    stop = _status(svc, task_id)
    if stop == "abgebrochen":
        return result(aborted=True, tests=tests)
    if not changed(total):
        return result(tests=tests, error="Kai hat keine Datei angelegt oder geändert – auch nach zwei Nachforderungen "
                                         "nicht. Das Modell ist dafür wohl zu schwach: Versuch ein größeres lokales "
                                         "Modell oder ein API-Modell.")
    _progress(svc, task_id, 95)
    answer_text = ""
    if stop == "abschliessen":  # Nutzer will das Ergebnis jetzt – kein weiterer Modellaufruf
        note("Auf Wunsch jetzt abgeschlossen – Ægis schreibt den Bericht aus dem Projektordner.")
        answer_text = ("## Kurzfazit\nAuf Wunsch vorzeitig abgeschlossen. Hier ist der Stand im Projektordner – "
                       "was Kai bis dahin gebaut hat.")
    else:
        report = await _round(svc, row, user, conv_id, "Du bist fertig. Schreibe jetzt deinen Arbeitsbericht. Ändere "
                              "keine Dateien mehr.\n\n" + closing, False)
        if _status(svc, task_id) == "abgebrochen":
            return result(aborted=True, tests=tests)
        if report is not None and not report["meta"].get("error"):
            message, answer_text = report, report.get("content") or ""
    with servertext.using(servertext.user_language(core, user)):  # the note on a wrong report reads like the report
        answer = verified_report(core, workspace, answer_text, total, history, tests)
    return {"message": message, "ok": True, "answer": answer, "rounds": history, "diff": total, "tests": tests,
            "aborted": False, "early": stop == "abschliessen"}


def verified_report(core, workspace: str, answer: str, total: dict, history: list[dict], tests: dict | None) -> str:
    """Der Bericht des Modells, aber „## Dateien“ aus dem echten Ordner und ein Abschnitt, was Ægis nachgeprüft hat."""
    sizes = {f["path"]: f["size"] for f in code.listing(core, workspace)}
    lines = [f"- `{p}` – neu ({max(1, round(sizes.get(p, 0) / 1024))} KB)" for p in total["neu"]]
    lines += [f"- `{p}` – geändert" for p in total["geaendert"]]
    lines += [f"- `{p}` – gelöscht" for p in total["geloescht"]]
    files_md = "## Dateien\n" + "\n".join(lines)
    text = (answer or "").strip()
    if re.search(r"^## Dateien\s*$", text, re.M):
        text = re.sub(r"^## Dateien\s*\n[\s\S]*?(?=^## |\Z)", files_md + "\n\n", text, count=1, flags=re.M)
    elif text:
        text += "\n\n" + files_md
    else:
        text = "## Kurzfazit\nKai hat das Projekt in mehreren Runden gebaut und verbessert.\n\n" + files_md
    warning = _mismatch(core, workspace, answer, total, tests)
    if warning:
        if re.search(r"^## Kurzfazit\s*$", text, re.M):
            text = re.sub(r"^## Kurzfazit\s*\n", "## Kurzfazit\n" + warning + "\n\n", text, count=1, flags=re.M)
        else:
            text = warning + "\n\n" + text
    worked = [h for h in history if changed(h["diff"])]
    check = ["## Von Ægis nachgeprüft",
             f"- Runden: {len(history)} ({len(worked)} mit echten Änderungen im Projektordner)"]
    for item in history:
        check.append(f"  - {item['runde']}" + (f" ({item['schwerpunkt']})" if item.get("schwerpunkt") else "")
                     + f": {diff_text(item['diff'])}")
    if tests:
        check.append(f"- Tests (von Ægis ausgeführt): {_tests_line(tests)}")
    else:
        check.append("- Tests: keine gefunden")
    return text.rstrip() + "\n\n" + "\n".join(check)


def _mismatch(core, workspace: str, answer: str, total: dict, tests: dict | None) -> str:
    """Behauptet der Bericht Dateien oder Testzahlen, die es nicht gibt? Dann sagt Ægis das gleich im Kurzfazit."""
    existing = {f["path"] for f in code.listing(core, workspace)} | set(total["geloescht"])
    names = {p.rsplit("/", 1)[-1] for p in existing}
    ghosts = [p for p in dict.fromkeys(_PATH.findall(answer or "")) if p not in existing and
              p.rsplit("/", 1)[-1] not in names][:6]
    problems = []
    if ghosts:
        problems.append(f"es gibt keine Datei {', '.join(ghosts)}")
    claim = re.search(r"(\d+)\s+(?:Tests?|Testfälle)\b[^.\n]{0,30}?(?:grün|bestanden|erfolgreich|ok)", answer or "",
                      re.I)
    if claim:
        real = (tests or {}).get("bestanden", 0) if tests else 0
        if int(claim.group(1)) != real:
            problems.append(f"Ægis hat {real} bestandene Tests gezählt, nicht {claim.group(1)}" if tests else
                            "es gibt gar keine Tests")
    if not problems:
        return ""
    shown = "; ".join(servertext.translate(problem) for problem in problems)
    return servertext.translate(f"**Hinweis von Ægis:** Kais Bericht stimmt nicht ganz – {shown}. Maßgeblich sind "
                                "„Dateien“ und „Von Ægis nachgeprüft“ unten.")


def add_steps(core, message: dict | None, saved: list[dict]) -> None:
    """Gerettete Dateien als Arbeitsschritte in die Nachricht – damit der Arbeitsbericht sie zeigt."""
    if not message or not saved or not message.get("id"):
        return
    meta = message.get("meta") or {}
    meta.setdefault("steps", []).extend(rescue_steps(saved, len(meta.get("steps") or [])))
    core.db.x("UPDATE messages SET meta = ? WHERE id = ?", (json.dumps(meta, ensure_ascii=False, default=str),
                                                             message["id"]))


def rescue_steps(saved: list[dict], offset: int = 0) -> list[dict]:
    return [{"kind": "tool", "id": offset + n + 1, "name": "code_datei_schreiben",
             "label": "Code: Datei schreiben", "args": {"pfad": s["pfad"], "bytes": s.get("bytes", 0)},
             "ok": True, "ms": 0, "rescued": True,
             "result": f"{s['pfad']} von Ægis aus der Antwort gespeichert ({'Codeblock' if s['wie'] == 'codeblock' else 'Werkzeugaufruf im Text'})"}
            for n, s in enumerate(saved)]


__all__ = ["extract_files", "rescue", "snapshot", "diff", "changed", "review", "run_rounds", "wants_files",
           "claims_work", "FORMAT_RULES", "NUDGE"]
