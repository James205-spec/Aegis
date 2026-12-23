"""Projekte des Coding-Agents (2026-11-22).

„Wenn er in einem Projekt arbeiten soll, will ich ihm einen Ordner freigeben oder er erstellt selbst einen virtuellen
Ordner, in dem er weiterarbeiten kann, wenn ich ihm neue Aufgaben dazu gebe. […] Ein Auto-Modus: Er hat so viel Zeit,
wie er will, kann aus dem Projekt machen, was er will, muss Tests schreiben und bei Fragen eine Telegram-Nachricht
schicken.“

Aufbau
------
* Ein Projekt ist ein virtueller Ordner: Arbeitsplatz ``p-<id>`` in ``team_code`` (verschlüsselt in aegis.db, gleicht
  sich mit allen Geräten ab). Optional ist ein **freigegebener Ordner** auf dem Rechner, auf dem Ægis läuft, verbunden
  (nur Administratoren): Vor jeder Aufgabe liest Kai ihn ein, danach schreibt er geänderte Dateien zurück (löscht nie).
  Von jedem Gerät aus lassen sich außerdem ein Ordner oder ein ZIP hochladen.
* Jede Aufgabe ist ein Auftrag (``team_tasks``, Art „code“) mit ``state.project_id``; ihr Gespräch ist mit dem Projekt
  verknüpft (``team_project_links``), die Code-Werkzeuge schreiben also in den Projektordner. Kai hält in
  ``PROJEKT.md`` Stand, Ideen und offene Punkte fest – so knüpft jede neue Aufgabe an die letzte an.
* **Auto-Modus**: Der Takt des KI-Teams (``auto_tick``) startet Runde um Runde, solange der Modus an ist – jeweils mit
  großzügigem Zeitbudget, Pflicht zu Tests (``code_tests``), Fragen per Telegram (``team_frage``) und Kollegen
  (``team_kollege``). Drei Fehlschläge in Folge pausieren den Modus (mit Nachricht).
* Angeheftete Projekte stehen auf der Startseite.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .. import servertext
from ..db import now
from . import code
from .service import TeamError, _json

if TYPE_CHECKING:
    from ..core import Core
    from .service import TeamService

log = logging.getLogger("aegis.team.projects")

AUTO_MINUTES = 240  # Zeitbudget einer Auto-Runde (Standard; je Projekt änderbar bis 12 Stunden)
AUTO_PAUSE_SECONDS = 15 * 60  # Pause zwischen zwei Auto-Runden
AUTO_MAX_FAILURES = 3
TASK_MINUTES = 90
PROJECT_FILE = "PROJEKT.md"
# Ordner, die sich nie freigeben lassen (System, Schlüssel, Ægis selbst)
_FORBIDDEN = ("/etc", "/bin", "/sbin", "/usr", "/var", "/proc", "/sys", "/dev", "/boot", "/root", "/lib", "/opt",
              "C:\\Windows", "C:\\Program Files")


class ProjectError(TeamError):
    pass


# --- Lesen ------------------------------------------------------------------------------------------------------------
def row(core: "Core", project_id: str, user: dict | None = None) -> dict:
    found = core.db.one("SELECT * FROM team_projects WHERE id = ?", (project_id,))
    if not found or (user is not None and user.get("role") != "admin" and found["user_id"] != user["id"]):
        raise ProjectError("Projekt nicht gefunden.", 404)
    return found


def find(core: "Core", user: dict, ref: str) -> dict:
    """Projekt über Kennung oder Namen (auch Teil des Namens) finden."""
    ref = (ref or "").strip()
    try:
        return row(core, ref, user)
    except ProjectError:
        pass
    rows = list_rows(core, user)
    low = ref.lower()
    exact = [r for r in rows if r["name"].lower() == low]
    part = exact or [r for r in rows if low and low in r["name"].lower()]
    if len(part) == 1:
        return part[0]
    if not part:
        raise ProjectError(f"Kein Projekt „{ref}“ gefunden." + (
            " Vorhanden: " + ", ".join(r["name"] for r in rows[:12]) if rows else ""), 404)
    raise ProjectError("Mehrere Projekte passen: " + ", ".join(r["name"] for r in part[:8]))


def list_rows(core: "Core", user: dict, pinned: bool = False) -> list[dict]:
    where, args = ("", ()) if user.get("role") == "admin" else (" WHERE user_id = ?", (user["id"],))
    if pinned:
        where += (" AND" if where else " WHERE") + " pinned = 1"
    return core.db.q(f"SELECT * FROM team_projects{where} ORDER BY pinned DESC, updated_at DESC", args)


def project_for_conversation(core: "Core", conversation_id: str) -> dict | None:
    pid = core.db.val("SELECT project_id FROM team_project_links WHERE conversation_id = ?", (conversation_id,))
    return core.db.one("SELECT * FROM team_projects WHERE id = ?", (pid,)) if pid else None


def tasks_of(core: "Core", project_id: str, limit: int = 30) -> list[dict]:
    return core.db.q("SELECT * FROM team_tasks WHERE state LIKE ? ORDER BY created_at DESC LIMIT ?",
                     (f'%"project_id": "{project_id}"%', limit))


def active_task(core: "Core", project_id: str) -> dict | None:
    return core.db.one("SELECT * FROM team_tasks WHERE state LIKE ? AND status IN ('wartet', 'laeuft') "
                       "ORDER BY created_at LIMIT 1", (f'%"project_id": "{project_id}"%',))


def out(core: "Core", project: dict, full: bool = False) -> dict:
    from . import live, questions
    from .service import team

    svc = team(core)
    state = _json(project["state"], {})
    workspace = code.workspace_for_project(project["id"])
    files = code.listing(core, workspace)
    agent = svc.core.db.one("SELECT id, name, role, avatar FROM team_agents WHERE id = ?", (project["agent_id"],))
    preview = next((f["path"] for f in files if f["path"].lower() in ("index.html", "index.htm")), "") or \
        next((f["path"] for f in files if f["path"].lower().endswith((".html", ".htm"))), "")
    running = active_task(core, project["id"])
    result = {
        "id": project["id"], "name": project["name"], "description": project["description"],
        "agent": {"id": agent["id"], "name": agent["name"], "role": agent["role"],
                  "avatar": _json(agent["avatar"], {})} if agent else None,
        "pinned": bool(project["pinned"]), "auto": bool(project["auto"]), "goal": project["goal"],
        "command": project["command"], "folder": project["folder"], "workspace": workspace,
        "files": len(files), "size": sum(f["size"] for f in files), "preview": preview,
        # Vorschau über die Localhost-Adresse: läuft der Server, mit seinen Daten (API), sonst die Dateien selbst
        "preview_url": live.url(core, project["id"]) + quote(preview) if preview else "",
        "live": live.status(core, project["id"]), "live_url": live.url(core, project["id"]),
        "rounds": state.get("rounds", 0), "auto_minutes": state.get("auto_minutes", AUTO_MINUTES),
        "paused": state.get("paused", ""), "last_round_at": state.get("last_round_at"),
        "last_tests": state.get("last_tests"), "running": svc.task_out(running) if running else None,
        "open_questions": len(questions.open_for(core, project_id=project["id"])),
        "created_at": project["created_at"], "updated_at": project["updated_at"],
    }
    if full:
        result["file_list"] = files
        result["history"] = state.get("history", [])[-30:][::-1]
        result["tasks"] = [svc.task_out(t, light=True) for t in tasks_of(core, project["id"], 20)]
        result["questions"] = questions.list_for(core, project_id=project["id"], limit=20)
        result["chat_id"] = state.get("chat_id", "")
        notes = ""
        try:
            notes = code.read_text(core, workspace, PROJECT_FILE)
        except code.CodeError:
            pass
        result["notes"] = notes[:20000]
        result["languages"] = code.available_languages()
        result["exec"] = code.exec_allowed(core)
        result["tests"] = [p["label"] for p in code.test_plan(files)]
    return result


# --- Anlegen und ändern -----------------------------------------------------------------------------------------------
def default_agent(core: "Core") -> str:
    from .mission import coder_for
    from .service import team

    coder = coder_for(team(core))
    if not coder:
        raise ProjectError("Im Team gibt es keinen Coding-Agent. Lege einen mit der Vorlage „Programmierung“ an.")
    return coder["id"]


def check_folder(core: "Core", user: dict, folder: str) -> str:
    """Freigegebener Ordner: nur Administratoren, nur bestehende Ordner, keine Systemordner."""
    folder = (folder or "").strip()
    if not folder:
        return ""
    if user.get("role") != "admin":
        raise ProjectError("Ordner auf dem Rechner freigeben dürfen nur Administratoren. Lade stattdessen einen "
                           "Ordner oder ein ZIP hoch.", 403)
    path = Path(os.path.expanduser(folder))
    if not path.is_absolute():
        raise ProjectError("Bitte den vollständigen Pfad angeben, z. B. /Users/name/Projekte/App.")
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ProjectError(f"Den Ordner „{folder}“ gibt es auf diesem Rechner nicht.") from exc
    if not resolved.is_dir():
        raise ProjectError(f"„{folder}“ ist kein Ordner.")
    text = str(resolved)
    home = str(Path.home().resolve())
    data_dir = str(Path(core.config.data_dir).resolve()) if getattr(core, "config", None) else ""
    if text in ("/", home) or any(text == f or text.startswith(f + os.sep) for f in _FORBIDDEN) or \
            (data_dir and (text == data_dir or text.startswith(data_dir + os.sep) or data_dir.startswith(text + os.sep))) \
            or any(part.startswith(".") for part in resolved.parts[1:]):
        raise ProjectError("Diesen Ordner gebe ich nicht frei (System-, Home- oder Ægis-Ordner). Bitte einen "
                           "Projektordner wählen.")
    return text


def create(core: "Core", user: dict, name: str, description: str = "", agent_id: str = "", folder: str = "",
           pinned: bool = False) -> dict:
    name = " ".join((name or "").split())[:80]
    if len(name) < 2:
        raise ProjectError("Das Projekt braucht einen Namen.")
    if core.db.one("SELECT 1 FROM team_projects WHERE user_id = ? AND lower(name) = ?", (user["id"], name.lower())):
        raise ProjectError(f"Ein Projekt „{name}“ gibt es schon.")
    agent_id = agent_id or default_agent(core)
    if not core.db.one("SELECT 1 FROM team_agents WHERE id = ?", (agent_id,)):
        raise ProjectError("KI-Mitarbeiter nicht gefunden.", 404)
    folder = check_folder(core, user, folder)
    project_id = secrets.token_hex(5)
    core.db.x("INSERT INTO team_projects(id, user_id, agent_id, name, description, folder, pinned, created_at, "
              "updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
              (project_id, user["id"], agent_id, name, (description or "").strip()[:2000], folder, int(pinned), now(),
               now()))
    workspace = code.workspace_for_project(project_id)
    if folder:
        code.import_tree(core, workspace, folder)
    if not code.listing(core, workspace) or PROJECT_FILE not in {f["path"] for f in code.listing(core, workspace)}:
        code.write(core, workspace, PROJECT_FILE, f"# {name}\n\n{(description or '').strip()}\n\n"
                   + servertext.translate("## Stand\n- Neu angelegt.\n\n## Ideen\n\n## Offene Punkte\n"))
    core.audit("team_project", f"Projekt „{name}“ angelegt", user)
    return out(core, row(core, project_id))


def update(core: "Core", user: dict, project_id: str, **fields: Any) -> dict:
    project = row(core, project_id, user)
    state = _json(project["state"], {})
    sets: dict[str, Any] = {}
    if fields.get("name") is not None:
        name = " ".join(str(fields["name"]).split())[:80]
        if len(name) < 2:
            raise ProjectError("Das Projekt braucht einen Namen.")
        sets["name"] = name
    if fields.get("description") is not None:
        sets["description"] = str(fields["description"]).strip()[:2000]
    if fields.get("pinned") is not None:
        sets["pinned"] = int(bool(fields["pinned"]))
    if fields.get("goal") is not None:
        sets["goal"] = str(fields["goal"]).strip()[:4000]
    if fields.get("command") is not None:
        sets["command"] = " ".join(str(fields["command"]).split())[:300]
    if fields.get("agent_id"):
        if not core.db.one("SELECT 1 FROM team_agents WHERE id = ?", (fields["agent_id"],)):
            raise ProjectError("KI-Mitarbeiter nicht gefunden.", 404)
        sets["agent_id"] = fields["agent_id"]
    if fields.get("folder") is not None:
        sets["folder"] = check_folder(core, user, str(fields["folder"]))
    if fields.get("auto_minutes") is not None:
        state["auto_minutes"] = int(max(15, min(720, int(fields["auto_minutes"]))))
    if fields.get("auto") is not None:
        sets["auto"] = int(bool(fields["auto"]))
        if fields["auto"]:
            state.pop("paused", None)
            state["failures"] = 0
            state["last_round_at"] = 0  # gleich mit der ersten Runde beginnen
    sets["state"] = json.dumps(state, ensure_ascii=False)
    sets["updated_at"] = now()
    core.db.x("UPDATE team_projects SET " + ", ".join(f"{k} = ?" for k in sets) + " WHERE id = ?",
              (*sets.values(), project_id))
    if fields.get("auto"):
        from .service import team

        team(core).wake.set()
    if "auto" in fields and fields["auto"] is not None:
        core.audit("team_project", f"Projekt „{project['name']}“: Auto-Modus {'an' if fields['auto'] else 'aus'}", user)
    return out(core, row(core, project_id), full=True)


def save_state(core: "Core", project_id: str, **values: Any) -> dict:
    project = core.db.one("SELECT state FROM team_projects WHERE id = ?", (project_id,))
    state = _json(project["state"], {}) if project else {}
    state.update(values)
    core.db.x("UPDATE team_projects SET state = ?, updated_at = ? WHERE id = ?",
              (json.dumps(state, ensure_ascii=False, default=str), now(), project_id))
    return state


def delete(core: "Core", user: dict, project_id: str) -> None:
    from . import live

    project = row(core, project_id, user)
    live.stop_sync(project_id)
    code.drop(core, code.workspace_for_project(project_id))
    core.db.x("DELETE FROM team_project_links WHERE project_id = ?", (project_id,))
    core.db.x("DELETE FROM team_projects WHERE id = ?", (project_id,))
    core.audit("team_project", f"Projekt „{project['name']}“ gelöscht (Dateien im freigegebenen Ordner bleiben)", user)


def link(core: "Core", conversation_id: str, project_id: str) -> None:
    core.db.x("INSERT INTO team_project_links(conversation_id, project_id, created_at) VALUES(?,?,?) "
              "ON CONFLICT(conversation_id) DO UPDATE SET project_id = excluded.project_id", (conversation_id, project_id,
                                                                                            now()))


def chat(core: "Core", user: dict, project_id: str) -> str:
    """Gespräch mit dem Mitarbeiter des Projekts, das im Projektordner arbeitet (eines je Projekt)."""
    from ..agent.runner import create_conversation

    project = row(core, project_id, user)
    state = _json(project["state"], {})
    conv_id = state.get("chat_id") or ""
    if conv_id and core.db.one("SELECT 1 FROM conversations WHERE id = ? AND user_id = ?", (conv_id, user["id"])):
        return conv_id
    conv = create_conversation(core, user["id"], "web", f"Projekt {project['name']}")
    core.db.x("UPDATE conversations SET agent_id = ? WHERE id = ?", (project["agent_id"], conv["id"]))
    link(core, conv["id"], project_id)
    save_state(core, project_id, chat_id=conv["id"])
    return conv["id"]


# --- Ordner -----------------------------------------------------------------------------------------------------------
def sync_in(core: "Core", project: dict) -> dict | None:
    if not project["folder"] or not os.path.isdir(project["folder"]):
        return None
    try:
        return code.import_tree(core, code.workspace_for_project(project["id"]), project["folder"])
    except OSError:
        log.exception("Projektordner einlesen")
        return None


def sync_out(core: "Core", project: dict) -> dict | None:
    if not project["folder"] or not os.path.isdir(project["folder"]):
        return None
    try:
        return code.export_tree(core, code.workspace_for_project(project["id"]), project["folder"])
    except OSError:
        log.exception("Projektordner zurückschreiben")
        return None


# --- Aufgaben ---------------------------------------------------------------------------------------------------------
def _history_text(state: dict, count: int = 5) -> str:
    items = state.get("history", [])[-count:]
    if not items:
        return ""
    lines = ["Letzte Runden/Aufgaben in diesem Projekt:"]
    for item in items:
        tests = item.get("tests") or {}
        lines.append(f"- {item.get('title', '')[:90]}: {item.get('summary', '')[:220]}"
                     + (f" (Tests {tests.get('bestanden', 0)} grün, {tests.get('fehlgeschlagen', 0)} rot)" if tests else ""))
    return "\n".join(lines)


def _answers_text(core: "Core", project_id: str) -> str:
    from . import questions

    answered = questions.list_for(core, project_id=project_id, limit=10, answered=True)
    fresh = [q for q in answered if not q.get("used")]
    if not fresh:
        return ""
    return "Antworten des Auftraggebers auf deine Fragen:\n" + "\n".join(f"- Frage: {q['question']}\n  Antwort: {q['answer']}"
                                                                for q in fresh)


RULES = ("Arbeitsweise im Projekt:\n"
         "1. Lies zuerst PROJEKT.md (Stand, Ideen, offene Punkte) und verschaffe dir mit code_dateien einen Überblick.\n"
         "2. Schreibe Code mit code_datei_schreiben, teste mit code_ausfuehren und schreibe Tests (tests/test_*.py "
         "oder *.test.js). Führe sie mit code_tests aus – gib erst ab, wenn sie grün sind.\n"
         "3. Aktualisiere am Ende PROJEKT.md: Stand, was dazukam, nächste Ideen, offene Punkte.\n"
         "4. Brauchst du eine Entscheidung des Auftraggebers, stell sie mit team_frage – kurz und konkret – und arbeite an "
         "etwas anderem weiter, statt zu warten.\n"
         "5. Fehlt dir Wissen oder musst du recherchieren, frag einen Kollegen mit team_kollege (z. B. die "
         "Rechercheagentin) und baue sein Ergebnis ein.\n"
         "6. Für Web-Apps: index.html im Projektordner zeigt die Vorschau; ein Server (z. B. server.py oder "
         "server.js, der auf die Umgebungsvariable PORT hört) läuft über „Localhost“ in Ægis.")


def task_prompt(core: "Core", project: dict, instruction: str, auto: bool = False) -> str:
    state = _json(project["state"], {})
    head = (f"Auto-Modus für dein Projekt „{project['name']}“ (Runde {state.get('rounds', 0)}). Du hast freie Hand: "
            "Mach das Projekt besser – baue sinnvolle neue Funktionen ein, verbessere Bedienung, Aussehen und Robustheit, "
            "räume auf. Wähle für diese Runde EIN klar umrissenes Arbeitspaket und bring es fertig.\n\nZiel des "
            f"Projekts: {project['goal'] or project['description'] or 'frei – mach etwas Gutes daraus.'}"
            if auto else f"Neue Aufgabe im Projekt „{project['name']}“:\n\n{instruction}")
    parts = [head, RULES]
    if project["description"] and not auto:
        parts.append(f"Worum es im Projekt geht: {project['description']}")
    history = _history_text(state)
    if history:
        parts.append(history)
    answers = _answers_text(core, project["id"])
    if answers:
        parts.append(answers)
    if project["folder"]:
        parts.append("Das Projekt ist mit einem Ordner auf dem Rechner des Auftraggebers verbunden – deine Dateien landen nach der "
                     "Aufgabe automatisch dort.")
    return "\n\n".join(parts)


def give_task(core: "Core", user: dict, project_id: str, instruction: str, minutes: int | None = None,
              channel: str = "web") -> dict:
    from .service import team

    project = row(core, project_id, user)
    instruction = (instruction or "").strip()
    if len(instruction) < 4:
        raise ProjectError("Bitte beschreiben, was Kai im Projekt tun soll.")
    svc = team(core)
    task = svc.create_task(user, project["agent_id"], "code", f"{project['name']}: {short_title(instruction)}",
                           minutes or TASK_MINUTES, instruction=task_prompt(core, project, instruction),
                           channel=channel, project_id=project_id)
    svc.update_state(task["id"], request=instruction[:2000], requested_by=user.get("name") or "Auftraggeber")
    core.db.x("UPDATE team_projects SET updated_at = ? WHERE id = ?", (now(), project_id))
    return svc.task(task["id"])


async def auto_tick(svc: "TeamService") -> None:
    """Auto-Modus: nächste Runde starten, wenn keine läuft und die Pause um ist."""
    core = svc.core
    for project in core.db.q("SELECT * FROM team_projects WHERE auto = 1"):
        state = _json(project["state"], {})
        if state.get("paused") or active_task(core, project["id"]):
            continue
        if now() - float(state.get("last_round_at") or 0) < AUTO_PAUSE_SECONDS:
            continue
        agent = core.db.one("SELECT enabled FROM team_agents WHERE id = ?", (project["agent_id"],))
        if not agent or not agent["enabled"]:
            continue
        user = core.user_by_id(project["user_id"])
        if not user:
            continue
        rounds = int(state.get("rounds", 0)) + 1
        state = save_state(core, project["id"], rounds=rounds, last_round_at=now())
        project = row(core, project["id"])
        try:
            task = svc.create_task(user, project["agent_id"], "code", f"{project['name']}: Auto-Runde {rounds}",
                                   int(state.get("auto_minutes") or AUTO_MINUTES),
                                   instruction=task_prompt(core, project, "", auto=True), channel="web",
                                   project_id=project["id"], auto=True)
            svc.update_state(task["id"], request=f"Auto-Modus, Runde {rounds}: {project['goal'] or 'freie Hand'}",
                             requested_by="Auto-Modus")
        except TeamError as exc:
            save_state(core, project["id"], paused=str(exc))


def record_result(core: "Core", task: dict, akte: dict | None) -> None:
    """Nach jeder Aufgabe: Verlauf, Tests, Fehlschläge im Projekt festhalten; Ordner zurückschreiben."""
    from . import questions

    state = _json(task["state"], {})
    project_id = state.get("project_id")
    project = core.db.one("SELECT * FROM team_projects WHERE id = ?", (project_id,)) if project_id else None
    if not project:
        return
    pstate = _json(project["state"], {})
    ok = task["status"] == "fertig"
    entry = {"task_id": task["id"], "akte_id": task["akte_id"] or (akte or {}).get("id", ""), "ok": ok,
             "auto": bool(state.get("auto")), "title": (state.get("request") or task["target"])[:140],
             "summary": ((akte or {}).get("summary") or task["error"] or "")[:400], "tests": state.get("tests"),
             "ts": now()}
    history = (pstate.get("history") or [])[-59:] + [entry]
    failures = 0 if ok else int(pstate.get("failures", 0)) + 1
    values: dict[str, Any] = {"history": history, "failures": failures}
    if state.get("tests"):
        values["last_tests"] = state["tests"]
    if state.get("auto") and failures >= AUTO_MAX_FAILURES:
        values["paused"] = f"{failures} Runden in Folge nicht geklappt – Auto-Modus pausiert."
    save_state(core, project_id, **values)
    questions.mark_used(core, project_id)
    sync_out(core, project)
    if values.get("paused"):
        core.db.x("UPDATE team_projects SET auto = 0 WHERE id = ?", (project_id,))
        if core.telegram is not None:
            name = core.db.val("SELECT name FROM team_agents WHERE id = ?", (project["agent_id"],)) or "Kai"
            core.telegram.push(project["user_id"], f"{name}: Im Projekt „{project['name']}“ ist der Auto-Modus pausiert "
                                                   f"– {failures} Runden in Folge haben nicht geklappt "
                                                   f"({(task['error'] or '')[:160]}).")


async def restart_live(core: "Core", project_id: str) -> None:
    """Läuft der Testserver des Projekts, mit den neuen Dateien neu starten – Localhost zeigt gleich den neuen Stand."""
    from . import live

    if not live.running(project_id):
        return
    try:
        await live.start(core, row(core, project_id))
    except (code.CodeError, ProjectError):
        log.exception("Testserver neu starten")


def before_task(core: "Core", task: dict) -> None:
    """Vor einer Aufgabe: freigegebenen Ordner einlesen (Änderungen des Nutzers übernehmen)."""
    project_id = _json(task["state"], {}).get("project_id")
    project = core.db.one("SELECT * FROM team_projects WHERE id = ?", (project_id,)) if project_id else None
    if project:
        sync_in(core, project)


def short_title(text: str, limit: int = 48) -> str:
    """Kurzer Titel aus einer Anweisung: erster Satz, an einer Wortgrenze gekürzt."""
    first = re.split(r"(?<=[.!?])\s", " ".join(text.split()), maxsplit=1)[0].rstrip(".!")
    if len(first) <= limit:
        return first
    words = first[:limit].rsplit(" ", 1)[0].rstrip(",;:–-").split()
    while len(words) > 2 and words[-1].lower() in ("und", "mit", "für", "der", "die", "das", "den", "dem", "ein", "eine",
                                                   "in", "im", "auf", "zu", "von", "oder"):
        words.pop()
    return " ".join(words) + " …"


def safe_name(name: str) -> str:
    return re.sub(r"[^\w äöüÄÖÜß._-]+", "", name).strip()[:60] or "Projekt"
