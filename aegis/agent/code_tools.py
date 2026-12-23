"""Werkzeuge des Coding-Agents: Dateien im Code-Arbeitsplatz schreiben, lesen, auflisten, löschen, Programme und Tests
ausführen, frühere Projekte (aus Akten) weiterbearbeiten, Projekte (virtuelle oder freigegebene Ordner) anlegen und
darin arbeiten, den Testserver („Localhost“) starten und dem Auftraggeber Fragen per Telegram stellen.

Der Arbeitsplatz gehört zum Gespräch – arbeitet das Gespräch in einem Projekt, ist es der Projektordner
(aegis/team/code.py, aegis/team/projects.py)."""
from __future__ import annotations

import json

from ..team import code
from .tools import _INT, _STR, Tool, ToolContext, _obj

_PATH = {**_STR, "description": "Relativer Pfad im Projekt, z. B. index.html, main.py oder src/app.js"}


def _workspace(ctx: ToolContext) -> str:
    if not ctx.conversation_id:
        raise code.CodeError("Ohne Gespräch gibt es keinen Arbeitsplatz.")
    return code.workspace_for(ctx.core, ctx.conversation_id)


def _base(ctx: ToolContext) -> str:
    return ctx.core.base_url()


async def code_datei_schreiben(ctx: ToolContext, pfad: str, inhalt: str) -> dict:
    try:
        info = code.write(ctx.core, _workspace(ctx), pfad, inhalt)
    except code.CodeError as exc:
        return {"ok": False, "fehler": str(exc)}
    out = {"ok": True, **info}
    if info["pfad"].lower().endswith((".html", ".htm", ".svg")):
        workspace = _workspace(ctx)
        out["vorschau"] = _base(ctx) + code.preview_url(ctx.core, workspace, info["pfad"])
        out["hinweis"] = "Die Vorschau erscheint in Ægis direkt unter deiner Antwort."
        _add_preview(ctx, workspace, info["pfad"])
    return out


def _add_preview(ctx: ToolContext, workspace: str, path: str) -> None:
    """Vorschau-Karte im Chat: die zuletzt geschriebene HTML-Datei des Arbeitsplatzes (index.html bevorzugt)."""
    project = None
    if workspace.startswith("p-"):
        project = ctx.core.db.one("SELECT id, name FROM team_projects WHERE id = ?", (workspace[2:],))
    files = code.listing(ctx.core, workspace)
    entry = next((f["path"] for f in files if f["path"].lower() in ("index.html", "index.htm")), "") or path
    for item in ctx.previews:
        if item["workspace"] == workspace:
            item.update(path=entry, files=len(files))
            return
    ctx.previews.append({"workspace": workspace, "path": entry, "files": len(files),
                         "project": dict(project) if project else None})


def _running_task(ctx: ToolContext) -> dict | None:
    """Der laufende Auftrag, zu dem dieses Gespräch gehört (für Tests und Fragen im Arbeitsbericht)."""
    if not ctx.conversation_id:
        return None
    return ctx.core.db.one("SELECT * FROM team_tasks WHERE status = 'laeuft' AND state LIKE ? ORDER BY started_at DESC "
                           "LIMIT 1", (f'%"conversation_id": "{ctx.conversation_id}"%',))


async def code_datei_lesen(ctx: ToolContext, pfad: str, von_zeile: int | None = None,
                           bis_zeile: int | None = None) -> dict:
    try:
        text = code.read_text(ctx.core, _workspace(ctx), pfad)
    except code.CodeError as exc:
        return {"ok": False, "fehler": str(exc)}
    lines = text.splitlines()
    start = max(1, von_zeile or 1)
    end = min(len(lines), bis_zeile or len(lines))
    chunk = "\n".join(f"{n:>4}  {lines[n - 1]}" for n in range(start, end + 1))
    if len(chunk) > 14000:
        chunk = chunk[:14000] + "\n… (gekürzt – mit von_zeile/bis_zeile weiterlesen)"
    return {"ok": True, "pfad": pfad, "zeilen": len(lines), "inhalt": chunk}


async def code_dateien(ctx: ToolContext, als_download: bool = False) -> dict:
    workspace = _workspace(ctx)
    files = code.listing(ctx.core, workspace)
    out = {"dateien": [{"pfad": f["path"], "bytes": f["size"], "sprache": f["language"]} for f in files],
           "ausfuehrbar_mit": code.available_languages(), "code_ausfuehren_erlaubt": code.exec_allowed(ctx.core)}
    preview = next((f["path"] for f in files if f["path"].lower() in ("index.html", "index.htm")), "") or \
        next((f["path"] for f in files if f["previewable"]), "")
    if preview:
        out["vorschau"] = _base(ctx) + code.preview_url(ctx.core, workspace, preview)
    if als_download and files:
        title = ctx.core.db.val("SELECT title FROM conversations WHERE id = ?", (ctx.conversation_id,)) or "Projekt"
        stem = "".join(ch for ch in title if ch.isalnum() or ch in " ._-äöüÄÖÜß").strip()[:50] or "Projekt"
        info = ctx.store_file(f"{stem}.zip", "application/zip", code.zip_bytes(ctx.core, workspace))
        out["download"] = f"{_base(ctx)}{info['url']}"
        out["hinweis"] = "Das Projekt hängt als ZIP an der Antwort."
    return out


async def code_ausfuehren(ctx: ToolContext, pfad: str = "", eingabe: str = "", argumente: list[str] | None = None,
                          sekunden: int | None = None) -> dict:
    try:
        return await code.run(ctx.core, _workspace(ctx), pfad, eingabe, sekunden or code.DEFAULT_TIMEOUT, argumente,
                              user=ctx.user)
    except code.CodeError as exc:
        return {"ok": False, "fehler": str(exc)}


async def code_tests(ctx: ToolContext, sekunden: int | None = None) -> dict:
    """Alle Tests im Arbeitsplatz ausführen; das Ergebnis kommt in den Arbeitsbericht und zum Projekt."""
    workspace = _workspace(ctx)
    try:
        result = await code.run_tests(ctx.core, workspace, sekunden or 180, user=ctx.user)
    except code.CodeError as exc:
        return {"ok": False, "fehler": str(exc)}
    task = _running_task(ctx)
    if task:
        from ..team.service import team

        team(ctx.core).update_state(task["id"], tests={k: result[k] for k in ("ok", "bestanden", "fehlgeschlagen")}
                                    | {"laeufe": [{k: r[k] for k in ("art", "ok", "bestanden", "fehlgeschlagen",
                                                                     "sekunden")} for r in result["laeufe"]]})
    if workspace.startswith("p-"):
        from ..team import projects

        projects.save_state(ctx.core, workspace[2:], last_tests={k: result[k] for k in ("ok", "bestanden",
                                                                                        "fehlgeschlagen")})
    return result


async def code_datei_loeschen(ctx: ToolContext, pfad: str) -> dict:
    try:
        return {"ok": code.delete(ctx.core, _workspace(ctx), pfad), "pfad": pfad}
    except code.CodeError as exc:
        return {"ok": False, "fehler": str(exc)}


async def code_projekt_laden(ctx: ToolContext, akte: str) -> dict:
    """Die Dateien eines früheren Projekts (Akte) in diesen Arbeitsplatz holen, um daran weiterzuarbeiten."""
    from ..team.service import TeamError, team

    svc = team(ctx.core)
    try:
        found = svc.akte(akte, ctx.user, mark_read=False)
    except TeamError:
        rows = [a for a in svc.list_akten(ctx.user, query=akte, limit=10)]
        found = next((svc.akte(r["id"], ctx.user, mark_read=False) for r in rows
                      if (svc.akte(r["id"], ctx.user, mark_read=False).get("code") or {}).get("workspace")), None)
        if not found:
            return {"ok": False, "fehler": f"Kein Projekt zu „{akte}“ gefunden."}
    info = found.get("code") or {}
    if not info.get("workspace"):
        return {"ok": False, "fehler": "Zu dieser Akte gibt es keine Dateien."}
    count = code.copy(ctx.core, info["workspace"], _workspace(ctx))
    return {"ok": True, "akte": found["title"], "dateien": count,
            "liste": [f["path"] for f in code.listing(ctx.core, _workspace(ctx))]}


# --- Projekte -----------------------------------------------------------------------------------------------------------
async def projekte(ctx: ToolContext, aktion: str = "liste", name: str = "", beschreibung: str = "",
                   aufgabe: str = "", auto: bool | None = None, ziel: str = "", anheften: bool | None = None,
                   ordner: str = "") -> dict:
    """Projekte des Coding-Agents: auflisten, anlegen, Aufgabe geben, Auto-Modus, anheften."""
    from ..team import projects
    from ..team.service import TeamError

    core, user = ctx.core, ctx.user
    aktion = (aktion or "liste").lower().strip()
    try:
        if aktion == "liste":
            rows = projects.list_rows(core, user)
            return {"projekte": [{"name": r["name"], "kennung": r["id"], "auto": bool(r["auto"]),
                                  "angeheftet": bool(r["pinned"]), "ordner": r["folder"] or "virtuell",
                                  "dateien": len(code.listing(core, code.workspace_for_project(r["id"])))}
                                 for r in rows], "hinweis": "Öffnen in Ægis unter Projekte (#/projekte)."}
        if aktion == "anlegen":
            created = projects.create(core, user, name, beschreibung, folder=ordner, pinned=bool(anheften))
            if ctx.conversation_id and _me_is_coder(ctx):
                projects.link(core, ctx.conversation_id, created["id"])
            return {"ok": True, "projekt": created["name"], "kennung": created["id"],
                    "link": f"{_base(ctx)}/#/projekte/{created['id']}",
                    "hinweis": "Dieses Gespräch arbeitet jetzt im Projektordner." if ctx.conversation_id and
                    _me_is_coder(ctx) else "Das Projekt ist angelegt."}
        project = projects.find(core, user, name)
        if aktion == "aufgabe":
            task = projects.give_task(core, user, project["id"], aufgabe, channel=ctx.channel
                                      if ctx.channel in ("web", "telegram") else "web")
            return {"ok": True, "gestartet": True, "projekt": project["name"], "auftrag": task["id"],
                    "mitarbeiter": core.db.val("SELECT name FROM team_agents WHERE id = ?", (project["agent_id"],)),
                    "link": f"{_base(ctx)}/#/projekte/{project['id']}"}
        if aktion in ("auto", "einstellen", "anheften"):
            fields = {"goal": ziel or None, "pinned": anheften, "auto": auto, "folder": ordner or None}
            updated = projects.update(core, user, project["id"], **fields)
            return {"ok": True, "projekt": updated["name"], "auto": updated["auto"], "angeheftet": updated["pinned"],
                    "ziel": updated["goal"], "link": f"{_base(ctx)}/#/projekte/{project['id']}"}
        if aktion == "status":
            info = projects.out(core, project, full=True)
            return {"projekt": info["name"], "auto": info["auto"], "runden": info["rounds"], "pausiert": info["paused"],
                    "laeuft": info["running"]["target"] if info["running"] else "", "dateien": info["files"],
                    "letzte_tests": info["last_tests"], "offene_fragen": info["open_questions"],
                    "verlauf": [{"titel": h["title"], "ok": h["ok"], "zusammenfassung": h["summary"][:200]}
                                for h in info["history"][:5]]}
        return {"ok": False, "fehler": "aktion bitte: liste, anlegen, aufgabe, auto, anheften oder status."}
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}


def _me_is_coder(ctx: ToolContext) -> bool:
    agent_id = ctx.core.db.val("SELECT agent_id FROM conversations WHERE id = ?", (ctx.conversation_id,)) or ""
    tools = ctx.core.db.val("SELECT tools FROM team_agents WHERE id = ?", (agent_id,)) if agent_id else None
    return bool(tools) and "code_datei_schreiben" in json.loads(tools or "[]")


async def projekt_arbeiten(ctx: ToolContext, name: str) -> dict:
    """Dieses Gespräch im Ordner eines Projekts arbeiten lassen (Code-Werkzeuge schreiben dann dort)."""
    from ..team import projects
    from ..team.service import TeamError

    if not ctx.conversation_id:
        return {"ok": False, "fehler": "Ohne Gespräch gibt es keinen Arbeitsplatz."}
    try:
        project = projects.find(ctx.core, ctx.user, name)
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    projects.link(ctx.core, ctx.conversation_id, project["id"])
    projects.sync_in(ctx.core, project)
    files = code.listing(ctx.core, code.workspace_for_project(project["id"]))
    notes = ""
    try:
        notes = code.read_text(ctx.core, code.workspace_for_project(project["id"]), projects.PROJECT_FILE)[:4000]
    except code.CodeError:
        pass
    return {"ok": True, "projekt": project["name"], "dateien": [f["path"] for f in files][:120],
            "projekt_md": notes, "hinweis": "Ab jetzt arbeiten die Code-Werkzeuge im Projektordner."}


async def projekt_server(ctx: ToolContext, aktion: str = "status", name: str = "", befehl: str = "") -> dict:
    """Testserver („Localhost“) des Projekts starten, stoppen oder den Stand samt Protokoll abfragen."""
    from ..team import live, projects
    from ..team.service import TeamError

    try:
        project = projects.find(ctx.core, ctx.user, name) if name else projects.project_for_conversation(
            ctx.core, ctx.conversation_id)
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    if not project:
        return {"ok": False, "fehler": "Welches Projekt? Bitte name angeben."}
    if befehl:
        projects.update(ctx.core, ctx.user, project["id"], command=befehl)
        project = projects.row(ctx.core, project["id"])
    aktion = (aktion or "status").lower()
    try:
        if aktion == "start":
            info = await live.start(ctx.core, project)
        elif aktion == "stop":
            await live.stop(project["id"])
            info = live.status(ctx.core, project["id"])
        else:
            info = live.status(ctx.core, project["id"], live.detect(ctx.core, project))
    except code.CodeError as exc:
        return {"ok": False, "fehler": str(exc)}
    return {"ok": not info.get("error"), "projekt": project["name"], "läuft": info["running"], "art": info["mode"],
            "befehl": info["command"], "fehler": info.get("error", ""), "protokoll": info["log"][-30:],
            "adresse": _base(ctx) + live.url(ctx.core, project["id"]),
            "hinweis": "In Ægis unter Projekte → Localhost zu sehen."}


async def team_frage(ctx: ToolContext, frage: str) -> dict:
    """Dem Auftraggeber eine Frage stellen (per Telegram und in Ægis). Nicht warten – an etwas anderem weiterarbeiten."""
    from ..team import projects, questions
    from ..team.service import TeamError, team

    svc = team(ctx.core)
    agent = svc.persona_for_conversation(ctx.conversation_id) if ctx.conversation_id else None
    if not agent:
        return {"ok": False, "fehler": "Nur KI-Mitarbeiter stellen Fragen über dieses Werkzeug."}
    project = projects.project_for_conversation(ctx.core, ctx.conversation_id) if ctx.conversation_id else None
    task = _running_task(ctx)
    owner = (task or {}).get("user_id") or (project or {}).get("user_id") or ctx.user["id"]
    try:
        asked = await questions.ask(ctx.core, owner, agent, frage, project_id=(project or {}).get("id", ""),
                                    task_id=(task or {}).get("id", ""))
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    return {"ok": True, "gestellt": True, "per_telegram": asked["via_telegram"],
            "hinweis": "Die Antwort kommt in die nächste Runde. Arbeite jetzt an etwas anderem weiter."}


_CAT = "Programmieren"
CODE_TOOLS = [
    Tool("code_datei_schreiben", "Code: Datei schreiben",
         "Legt im Code-Arbeitsplatz dieses Gesprächs eine Datei an oder überschreibt sie (ganzer Inhalt). Für Programme "
         "in jeder Sprache, Webseiten (index.html), Daten, README.",
         _obj({"pfad": _PATH, "inhalt": {**_STR, "description": "Vollständiger Dateiinhalt"}}, ["pfad", "inhalt"]),
         code_datei_schreiben, _CAT),
    Tool("code_datei_lesen", "Code: Datei lesen", "Liest eine Datei des Arbeitsplatzes mit Zeilennummern.",
         _obj({"pfad": _PATH, "von_zeile": _INT, "bis_zeile": _INT}, ["pfad"]), code_datei_lesen, _CAT),
    Tool("code_dateien", "Code: Projekt ansehen",
         "Listet die Dateien des Arbeitsplatzes, welche Sprachen hier ausführbar sind und – bei HTML – die Vorschau. "
         "Mit als_download=true hängt das ganze Projekt als ZIP an der Antwort.",
         _obj({"als_download": {"type": "boolean"}}), code_dateien, _CAT),
    Tool("code_ausfuehren", "Code: Ausführen und testen",
         "Führt eine Datei des Arbeitsplatzes in einer abgeschotteten Umgebung aus (eigener Ordner, Zeitlimit, ohne "
         "Schlüssel von Ægis, unter Linux ohne Netzwerk) und liefert Ausgabe, Fehler und neu erzeugte Dateien. Ohne "
         "pfad startet main.*, app.* oder index.*.",
         _obj({"pfad": _PATH, "eingabe": {**_STR, "description": "Text für die Standardeingabe"},
               "argumente": {"type": "array", "items": {"type": "string"}},
               "sekunden": {**_INT, "description": "Zeitlimit (Standard 60, höchstens 300)"}}),
         code_ausfuehren, _CAT),
    Tool("code_datei_loeschen", "Code: Datei löschen", "Löscht eine Datei aus dem Arbeitsplatz.",
         _obj({"pfad": _PATH}, ["pfad"]), code_datei_loeschen, _CAT),
    Tool("code_tests", "Code: Tests ausführen",
         "Führt alle Tests des Arbeitsplatzes aus (Python: tests/test_*.py mit pytest oder unittest; JavaScript: "
         "*.test.js mit node --test), abgeschottet wie code_ausfuehren. Das Ergebnis kommt in den Arbeitsbericht.",
         _obj({"sekunden": {**_INT, "description": "Zeitlimit (Standard 180, höchstens 300)"}}), code_tests, _CAT),
    Tool("projekte", "Projekte",
         "Projekte des Coding-Agents (virtuelle Ordner, auf Wunsch mit einem freigegebenen Ordner auf dem Rechner): "
         "aktion=liste | anlegen (name, beschreibung, ordner, anheften) | aufgabe (name, aufgabe – Kai arbeitet im "
         "Projekt daran) | auto (name, auto=true/false, ziel – Kai baut selbstständig weiter, schreibt Tests, fragt "
         "per Telegram) | anheften (name, anheften=true – auf der Startseite) | status (name).",
         _obj({"aktion": {**_STR, "enum": ["liste", "anlegen", "aufgabe", "auto", "anheften", "status"]},
               "name": _STR, "beschreibung": _STR, "aufgabe": _STR, "auto": {"type": "boolean"}, "ziel": _STR,
               "anheften": {"type": "boolean"}, "ordner": {**_STR, "description": "Pfad eines Ordners auf dem Rechner "
                                                                                   "(nur Administratoren)"}}),
         projekte, _CAT),
    Tool("projekt_arbeiten", "Projekt öffnen",
         "Lässt dieses Gespräch im Ordner eines Projekts arbeiten – danach schreiben die Code-Werkzeuge dort. "
         "Liefert die Dateien und PROJEKT.md.", _obj({"name": _STR}, ["name"]), projekt_arbeiten, _CAT),
    Tool("projekt_server", "Projekt: Localhost",
         "Startet oder stoppt den Testserver eines Projekts in Ægis (statische Seiten direkt, sonst z. B. server.py, "
         "server.js oder npm start auf der Umgebungsvariable PORT) oder zeigt Stand und Protokoll.",
         _obj({"aktion": {**_STR, "enum": ["start", "stop", "status"]}, "name": _STR,
               "befehl": {**_STR, "description": "Eigener Startbefehl, z. B. „python server.py“"}}), projekt_server, _CAT),
    Tool("team_frage", "Rückfrage stellen",
         "Stellt dem Auftraggeber eine kurze, konkrete Frage – per Telegram und in Ægis. Nicht auf die Antwort warten, sondern "
         "an etwas anderem weiterarbeiten; die Antwort kommt in die nächste Runde.",
         _obj({"frage": _STR}, ["frage"]), team_frage, _CAT),
    Tool("code_projekt_laden", "Code: Früheres Projekt laden",
         "Holt die Dateien eines früheren Projekts (Akte, Kennung oder Suchbegriff) in diesen Arbeitsplatz, um daran "
         "weiterzuarbeiten.", _obj({"akte": _STR}, ["akte"]), code_projekt_laden, _CAT),
]

__all__ = ["CODE_TOOLS"]
