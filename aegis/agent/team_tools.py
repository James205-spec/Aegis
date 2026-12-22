"""KI-Team im Chat (Grundregel: jede Funktion auch im Chat): Aufträge an KI-Mitarbeiter, Beobachtungen,
Akten lesen und vergleichen, Status – und Mitarbeiter anlegen."""
from __future__ import annotations

import asyncio
import datetime as dt

from ..team import intent
from ..team.service import CADENCES, KINDS, OSINT_KIND, TeamError, can_manage, team
from .tools import _INT, _STR, Tool, ToolContext, _obj

_AGENT = {**_STR, "description": "Name des KI-Mitarbeiters (z. B. Vera). Leer: der Mitarbeiter dieses Gesprächs bzw. "
                                 "der für Recherchen."}


def _date(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d.%m.%Y %H:%M") if ts else ""


def _agent(ctx: ToolContext, ref: str | None, missions: bool = False) -> dict:
    svc = team(ctx.core)
    svc.seed()
    if ref:
        agent = svc.find_agent(ref)
        if not agent:
            names = ", ".join(a["name"] for a in svc.list_agents()) or "noch keine"
            raise TeamError(f"Keinen KI-Mitarbeiter „{ref}“ gefunden. Im Team: {names}.")
        return agent
    own = svc.persona_for_conversation(ctx.conversation_id) if ctx.conversation_id else None
    if own and (not missions or own["settings"].get("missions")):
        return svc.agent(own["id"])
    agent = svc.research_agent() if missions else None
    if not agent:
        raise TeamError("Bitte den Namen des KI-Mitarbeiters angeben.")
    return agent


def _link(ctx: ToolContext, path: str) -> str:
    base = ctx.core.base_url()
    return f"{base}/{path}" if base else path


async def team_auftrag(ctx: ToolContext, art: str, ziel: str = "", stunden: float | None = None,
                       minuten: int | None = None, anlass: str = "", anweisung: str = "", mitarbeiter: str = "",
                       im_blick_behalten: bool = False, kurz: bool = False, ort: str = "", firma: str = "",
                       websites: list[str] | None = None, geburtsjahr: str = "", weitere: str = "") -> dict:
    kind = {"firma": "firma", "unternehmen": "firma", "person": "person", "domain": "domain", "ip": "ip",
            "frei": "frei", "aufgabe": "frei", "code": "code", "programmieren": "code",
            "programmierung": "code"}.get((art or "").lower().strip(), (art or "").lower().strip())
    try:
        if kind == "code" and not mitarbeiter:
            from ..team.mission import coder_for

            coder = coder_for(team(ctx.core))
            mitarbeiter = coder["name"] if coder else ""
        agent = _agent(ctx, mitarbeiter, missions=kind in OSINT_KIND)
        minutes = minuten if minuten else (round(stunden * 60) if stunden else None)
        purpose = ""
        if kind in OSINT_KIND and "lieferant" in anlass.lower():
            purpose = "lieferantenpruefung"
        hints = {"ort": ort, "firma": firma, "websites": websites or [], "geburtsjahr": geburtsjahr, "weitere": weitere}
        task = team(ctx.core).create_task(ctx.user, agent["id"], kind, ziel, minutes, anlass, anweisung,
                                          channel="telegram" if ctx.channel == "telegram" else "web", purpose=purpose,
                                          hints=hints, quick=kurz)
        if im_blick_behalten:
            team(ctx.core).update_state(task["id"], watch_requested=True)
        if ctx.conversation_id and ctx.channel != "auftrag":  # Ergebnis (z. B. Kais Vorschau) zurück in diesen Chat
            team(ctx.core).update_state(task["id"], origin_conversation=ctx.conversation_id,
                                        request=anweisung or ziel, requested_by=ctx.user.get("name") or "")
    except TeamError as exc:
        return {"gestartet": False, "fehler": str(exc)}
    ok, reason = await team(ctx.core).ready(agent)
    return {"gestartet": True, "mitarbeiter": agent["name"], "auftrag": task["id"], "art": task["kind_label"],
            "ziel": task["target"], "minuten": task["budget_minutes"],
            "status": "läuft gleich los" if ok else f"wartet: {reason}", "kurz": task["quick"],
            "anhaltspunkte": task["hints"],
            "ablauf": ("Standardprüfung, dann Akte (kurze Suche)" if task["quick"] else
                       "Standardprüfung, dann Tiefenrecherche, danach die Akte" if kind in OSINT_KIND else
                       "arbeitet im Hintergrund, am Ende eine Akte" + (" mit den Dateien" if kind == "code" else "")),
            "hinweis": "Am Ende liegt eine Akte als PDF unter Akten; mit Telegram kommt der Bericht auch dorthin.",
            "link": _link(ctx, "#/team")}


# --- Notizbuch und Zusammenarbeit -----------------------------------------------------------------------------------
def _me(ctx: ToolContext) -> dict | None:
    """Der Mitarbeiter, der gerade spricht (Gespräch gehört ihm) – sonst None (Ægis)."""
    return team(ctx.core).persona_for_conversation(ctx.conversation_id) if ctx.conversation_id else None


async def team_notiz(ctx: ToolContext, art: str, titel: str, inhalt: str, mitarbeiter: str = "") -> dict:
    svc = team(ctx.core)
    try:
        agent = _me(ctx) or _agent(ctx, mitarbeiter)
        note = svc.add_note(svc.agent(agent["id"]), (art or "wissen").lower().strip(), titel, inhalt, ctx.user,
                            {"conversation_id": ctx.conversation_id})
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    return {"ok": True, "abgelegt": note["filename"], "datenbank": f"Team · {agent['name']}"}


async def team_notizen(ctx: ToolContext, art: str = "", suche: str = "", mitarbeiter: str = "") -> dict:
    svc = team(ctx.core)
    try:
        agent = _me(ctx) or _agent(ctx, mitarbeiter)
    except TeamError as exc:
        return {"fehler": str(exc)}
    notes = svc.notes(svc.agent(agent["id"]), kind=(art or "").lower().strip(), query=suche, limit=20)
    return {"mitarbeiter": agent["name"], "notizen": [{"art": n["kind"], "titel": n["title"],
                                                       "datum": _date(n["created_at"]), "auszug": n["text"][:600]}
                                                      for n in notes]}


async def team_kollege(ctx: ToolContext, mitarbeiter: str, auftrag: str, warten: bool = True,
                       minuten: int | None = None) -> dict:
    from ..team import mission

    svc = team(ctx.core)
    me = _me(ctx)
    colleague = svc.find_agent(mitarbeiter)
    if not colleague:
        names = ", ".join(a["name"] for a in svc.list_agents(enabled_only=True))
        return {"ok": False, "fehler": f"Keinen Kollegen „{mitarbeiter}“ gefunden. Im Team: {names}."}
    if me and colleague["id"] == me["id"]:
        return {"ok": False, "fehler": "Das bist du selbst."}
    parent = ""
    if ctx.conversation_id and ctx.channel == "auftrag":
        row = ctx.core.db.one("SELECT id FROM team_tasks WHERE status = 'laeuft' AND state LIKE ? ORDER BY started_at "
                              "DESC LIMIT 1", (f'%"conversation_id": "{ctx.conversation_id}"%',))
        parent = row["id"] if row else ""
    try:
        result = await mission.delegate(svc, parent, colleague, auftrag, minutes=minuten, wait=warten, user=ctx.user,
                                        by=(me or {}).get("name", "Ægis"))
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    if not warten:
        return {"ok": True, "kollege": colleague["name"], "status": "läuft im Hintergrund", "auftrag": result["task_id"]}
    out = {"ok": result["status"] == "fertig", "kollege": colleague["name"], "status": result["status"],
           "ergebnis": (result["answer"] or "")[:8000], "fehler": result["error"],
           "dateien": [f["path"] for f in result["files"]][:30]}
    if result["files"] and result["workspace"]:
        from ..team import code

        preview = next((f["path"] for f in result["files"] if f["previewable"]), "")
        if preview:
            out["vorschau"] = _link(ctx, code.preview_url(ctx.core, result["workspace"], preview).lstrip("/"))
        if result["akte_id"]:
            out["akte"] = _link(ctx, f"#/akten/{result['akte_id']}")
    return out


async def team_status(ctx: ToolContext, mitarbeiter: str = "") -> dict:
    svc = team(ctx.core)
    svc.seed()
    compute = await svc.compute()
    agents = [svc.find_agent(mitarbeiter)] if mitarbeiter else svc.list_agents()
    return {"rechner": "an" if compute["lokal"] else f"aus – {compute['reason']}",
            "mitarbeiter": [{"name": a["name"], "rolle": a["role"], "laufzeit": a["runtime_label"],
                             "aktiv": a["enabled"], "akten": a["stats"]["akten"], "im_blick": a["stats"]["watches"],
                             "arbeitet_an": (f"{a['current']['kind_label']} {a['current']['target']} – "
                                             f"{a['current']['phase_label'] or a['current']['status_label']}, "
                                             f"{a['current']['progress']} %") if a.get("current") else ""}
                            for a in agents if a],
            "laufend": [{"id": t["id"], "mitarbeiter": t["agent_id"], "ziel": t["target"], "art": t["kind_label"],
                         "phase": t["phase_label"], "fortschritt": t["progress"], "minuten": t["budget_minutes"]}
                        for t in svc.list_tasks(ctx.user, active=True)]}


async def team_auftrag_beenden(ctx: ToolContext, mitarbeiter: str = "", auftrag: str = "",
                               art: str = "abschliessen") -> dict:
    """Laufenden Auftrag beenden: „abschliessen“ = jetzt mit dem bisherigen Stand abgeben, „abbrechen“ = verwerfen."""
    svc = team(ctx.core)
    running = svc.list_tasks(ctx.user, active=True)
    everything = (auftrag or "").strip().lower() in ("alle", "alles", "all")
    if auftrag and not everything:
        running = [t for t in running if t["id"] == auftrag or auftrag.lower() in t["target"].lower()]
    if mitarbeiter:
        agent = svc.find_agent(mitarbeiter)
        if not agent:
            return {"ok": False, "fehler": f"Keinen KI-Mitarbeiter „{mitarbeiter}“ gefunden."}
        running = [t for t in running if t["agent_id"] == agent["id"]]
    if not running:
        return {"ok": False, "fehler": "Gerade läuft kein passender Auftrag."}
    if not everything:
        running = running[:1]
    cancel = (art or "").lower().startswith("abbr")
    stopped, errors = [], []
    for task in running:
        try:  # im Thread: auf Mac/PC fragt stop_task den Pi, das darf den Chat nicht anhalten
            done = await asyncio.to_thread(svc.stop_task, ctx.user, task["id"], cancel)
            stopped.append({"auftrag": done["target"], "status": done["status_label"]})
        except TeamError as exc:
            errors.append(str(exc))
    if not stopped:
        return {"ok": False, "fehler": errors[0] if errors else "Nichts beendet."}
    return {"ok": True, "beendet": stopped, "auftrag": stopped[0]["auftrag"], "status": stopped[0]["status"],
            "hinweis": "Abgebrochen – alle Arbeiten daran (auch Werkzeuge, Recherchen und Teilaufträge) sind gestoppt, "
                       "es gibt keine Akte." if cancel else
            "Wird jetzt abgeschlossen – die Akte mit dem bisherigen Stand kommt gleich."}


async def team_im_blick(ctx: ToolContext, aktion: str = "liste", ziel: str = "", art: str = "", anlass: str = "",
                        rhythmus: str = "", mitarbeiter: str = "", minuten: int | None = None) -> dict:
    svc = team(ctx.core)
    action = (aktion or "liste").lower()
    watches = svc.list_watches(ctx.user)
    if action == "liste":
        return {"beobachtungen": [{"ziel": w["target"], "art": w["kind_label"], "mitarbeiter": w["agent_name"],
                                   "aktiv": w["enabled"], "runden": w["rounds"], "rhythmus": w["cadence_label"],
                                   "naechste_runde": _date(w["next_run"]), "akten": w["akten"]} for w in watches],
                "rhythmen": CADENCES}
    hits = [w for w in watches if ziel and ziel.lower() in w["target"].lower()]
    try:
        if action in ("start", "starten", "beobachten", "an"):
            if hits and hits[0]["enabled"]:
                return {"ok": True, "hinweis": f"{hits[0]['target']} ist schon im Blick."}
            if hits:
                w = svc.update_watch(ctx.user, hits[0]["id"], enabled=True)
            else:
                last = ctx.core.db.one("SELECT id FROM team_tasks WHERE user_id = ? AND lower(target) = ? AND "
                                       "status = 'fertig' ORDER BY finished_at DESC LIMIT 1",
                                       (ctx.user["id"], ziel.lower()))
                if last:
                    w = svc.create_watch(ctx.user, task_id=last["id"], cadence=rhythmus or "gestaffelt",
                                         minutes=minuten)
                else:
                    agent = _agent(ctx, mitarbeiter, missions=True)
                    mission = intent.parse_mission(f"finde {art} {ziel}") if art else None
                    kind = mission.kind if mission else {"firma": "firma", "person": "person", "domain": "domain",
                                                         "ip": "ip"}.get(art.lower(), "")
                    w = svc.create_watch(ctx.user, agent_id=agent["id"], kind=kind, target=ziel, note=anlass,
                                         cadence=rhythmus or "gestaffelt", minutes=minuten)
            return {"ok": True, "ziel": w["target"], "naechste_runde": _date(w["next_run"]),
                    "rhythmus": w["cadence_label"]}
        if not hits:
            return {"ok": False, "fehler": f"Keine Beobachtung zu „{ziel}“ gefunden."}
        if action in ("stopp", "stop", "beenden", "aus", "pausieren"):
            svc.update_watch(ctx.user, hits[0]["id"], enabled=False)
            return {"ok": True, "hinweis": f"{hits[0]['target']} wird nicht mehr beobachtet."}
        if action in ("jetzt", "sofort"):
            svc.update_watch(ctx.user, hits[0]["id"], run_now=True)
            return {"ok": True, "hinweis": "Die nächste Runde startet, sobald der Rechner an ist."}
        if action in ("rhythmus", "ändern"):
            w = svc.update_watch(ctx.user, hits[0]["id"], cadence=rhythmus or None, minutes=minuten)
            return {"ok": True, "rhythmus": w["cadence_label"], "minuten": w["minutes"]}
        if action in ("löschen", "loeschen"):
            svc.delete_watch(ctx.user, hits[0]["id"])
            return {"ok": True}
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    return {"ok": False, "fehler": "Aktion unbekannt (liste, start, stopp, jetzt, rhythmus, löschen)."}


async def team_akten(ctx: ToolContext, suche: str = "", mitarbeiter: str = "", art: str = "",
                     nur_ungelesen: bool = False) -> dict:
    svc = team(ctx.core)
    agent_id = (svc.find_agent(mitarbeiter) or {}).get("id", "") if mitarbeiter else ""
    rows = svc.list_akten(ctx.user, agent_id=agent_id, kind=art, query=suche, unread=nur_ungelesen, limit=20)
    return {"akten": [{"id": a["id"], "titel": a["title"], "gegenstand": a["subject"], "art": a["kind_label"],
                       "mitarbeiter": (a["agent"] or {}).get("name", ""), "runde": a["round"], "neu": a["new_count"],
                       "datum": _date(a["created_at"]), "kurzfazit": a["summary"][:300],
                       "link": _link(ctx, f"#/akten/{a['id']}")} for a in rows]}


async def team_akte_lesen(ctx: ToolContext, akte: str) -> dict:
    svc = team(ctx.core)
    try:
        found = svc.akte(akte, ctx.user, mark_read=False)
    except TeamError:
        rows = svc.list_akten(ctx.user, query=akte, limit=1)
        if not rows:
            return {"fehler": f"Keine Akte zu „{akte}“ gefunden."}
        found = svc.akte(rows[0]["id"], ctx.user, mark_read=False)
    return {"titel": found["title"], "mitarbeiter": (found["agent"] or {}).get("name", ""),
            "datum": _date(found["created_at"]), "inhalt": found["markdown"][:14000],
            "pdf": _link(ctx, f"api/team/akten/{found['id']}/pdf"), "link": _link(ctx, f"#/akten/{found['id']}")}


async def team_vergleich(ctx: ToolContext, gegenstand: str) -> dict:
    """Was ist zwischen der ersten und der neuesten Akte zu einem Gegenstand dazugekommen?"""
    svc = team(ctx.core)
    rows = [a for a in svc.list_akten(ctx.user, query=gegenstand, limit=60)
            if gegenstand.lower() in a["subject"].lower()]
    if len(rows) < 2:
        return {"hinweis": "Für einen Vergleich braucht es mindestens zwei Akten zum selben Gegenstand.",
                "akten": len(rows)}
    newest, oldest = svc.akte(rows[0]["id"], ctx.user, False), svc.akte(rows[-1]["id"], ctx.user, False)
    old_items = {i["key"] for i in oldest["data"].get("items", [])}
    added = [i["text"] for i in newest["data"].get("items", []) if i["key"] not in old_items]
    return {"gegenstand": newest["subject"], "von": _date(oldest["created_at"]), "bis": _date(newest["created_at"]),
            "akten": len(rows), "neu_hinzugekommen": added[:40]}


async def team_zeitleiste(ctx: ToolContext, gegenstand: str) -> dict:
    svc = team(ctx.core)
    rows = sorted([a for a in svc.list_akten(ctx.user, query=gegenstand, limit=60)
                   if gegenstand.lower() in a["subject"].lower()], key=lambda a: a["created_at"])
    return {"gegenstand": gegenstand, "zeitleiste": [{"datum": _date(a["created_at"]), "runde": a["round"],
                                                      "neu": a["new_count"], "kurzfazit": a["summary"][:240],
                                                      "akte": a["id"]} for a in rows]}


async def team_mitarbeiter(ctx: ToolContext, aktion: str = "liste", name: str = "", rolle: str = "",
                           vorlage: str = "", persoenlichkeit: str = "", aufgaben: str = "", laufzeit: str = "",
                           tagesroutine: str = "", rhythmus: str = "", aktiv: bool | None = None,
                           lokales_modell: str | None = None, konnektoren: list[str] | str | None = None) -> dict:
    svc = team(ctx.core)
    svc.seed()
    action = (aktion or "liste").lower()
    if action == "liste":
        return {"mitarbeiter": [{"name": a["name"], "rolle": a["role"], "laufzeit": a["runtime_label"],
                                 "lokales_modell": a["local_model_label"] or "wie Ægis",
                                 "werkzeuge": len(a["tools"]), "persoenlichkeit": a["personality"][:200],
                                 "konnektoren": [c["name"] for c in a.get("connectors") or []],
                                 "tagesroutine": a["routine"][:160] if a["routine_rhythm"] != "aus" else "",
                                 "aktiv": a["enabled"]} for a in svc.list_agents()],
                "vorlagen": {k: v["label"] for k, v in __import__("aegis.team.presets", fromlist=["ROLES"]).ROLES.items()}}
    if not can_manage(ctx.user):
        return {"ok": False, "fehler": "KI-Mitarbeiter verwalten Administratoren und Teamleitungen."}
    data = {k: v for k, v in {"name": name or None, "role": rolle or None, "preset": vorlage or None,
                              "personality": persoenlichkeit or None, "instructions": aufgaben or None,
                              "runtime": laufzeit or None, "routine": tagesroutine or None,
                              "routine_rhythm": rhythmus or None, "enabled": aktiv}.items() if v is not None}
    if lokales_modell is not None:
        wanted = lokales_modell.strip()
        if wanted.lower() in ("", "standard", "wie ægis", "wie aegis", "ægis", "aegis", "keins"):
            data["settings"] = {"local_model": ""}
        else:
            choices = await svc.local_models()
            hit = next((m for m in choices if wanted in (m["name"], m["name"].removesuffix(":latest"))
                        or m["label"].lower() == wanted.lower()), None)
            if not hit:
                return {"ok": False, "fehler": f"Kein lokales Modell „{wanted}“ gefunden.",
                        "verfuegbar": [f"{m['label']} ({m['name']})" for m in choices]}
            data["settings"] = {"local_model": hit["name"]}
    if konnektoren is not None:  # Konnektoren zuteilen (ersetzt die bisherigen; „keine“ nimmt alle weg)
        from ..tresor import connectors as conn

        wanted = [konnektoren] if isinstance(konnektoren, str) else list(konnektoren)
        wanted = [str(w).strip() for w in wanted if str(w).strip()]
        if [w.lower() for w in wanted] in ([], ["keine"], ["keiner"], ["leer"]):
            ids: list[str] = []
        else:
            ids, missing = [], []
            for ref in wanted:
                row = conn.find(ctx.core, ref)
                (ids.append(row["id"]) if row else missing.append(ref))
            if missing:
                return {"ok": False, "fehler": "Diese Konnektoren sind nicht verbunden: " + ", ".join(missing),
                        "verbunden": [r["name"] for r in ctx.core.db.q("SELECT name FROM connectors ORDER BY name")],
                        "hinweis": "Neue Konnektoren verbindet ein Admin unter Skills → Konnektoren.",
                        "link": _link(ctx, "#/skills?bereich=konnektoren")}
        data["settings"] = {**data.get("settings", {}), "connectors": ids}
    try:
        if action in ("anlegen", "neu"):
            agent = svc.create_agent(ctx.user, data)
            return {"ok": True, "angelegt": agent["name"], "rolle": agent["role"], "werkzeuge": len(agent["tools"]),
                    "link": _link(ctx, f"#/team/{agent['id']}"),
                    "hinweis": "Avatar und Werkzeuge lassen sich unter AI Team anpassen."}
        agent = svc.find_agent(name)
        if not agent:
            return {"ok": False, "fehler": f"Keinen Mitarbeiter „{name}“ gefunden."}
        if action in ("ändern", "aendern", "bearbeiten"):
            data.pop("name", None)
            updated = svc.update_agent(ctx.user, agent["id"], data)
            out = {"ok": True, "geaendert": updated["name"]}
            if "local_model" in data.get("settings", {}):
                out["lokales_modell"] = updated["local_model_label"] or "wie Ægis (Modell des Lokal-Modus)"
            if "connectors" in data.get("settings", {}):
                out["konnektoren"] = [c["name"] for c in updated["connectors"]] or "keine (alle erlaubten wie bisher)"
            return out
        if action in ("löschen", "loeschen", "entfernen"):
            svc.delete_agent(ctx.user, agent["id"])
            return {"ok": True, "entfernt": agent["name"]}
    except TeamError as exc:
        return {"ok": False, "fehler": str(exc)}
    return {"ok": False, "fehler": "Aktion unbekannt (liste, anlegen, ändern, löschen)."}


async def fortschritt(ctx: ToolContext, bereich: str = "") -> dict:
    """Alles, was gerade im Hintergrund läuft – Trainings in Prozent, Tiefenrecherchen, Team-Aufträge, Downloads …"""
    from .. import progress

    groups = progress.collect(ctx.core, ctx.user, bereich)
    return {"laufend": [{"bereich": g["label"], "vorgaenge": g["items"]} for g in groups if g["items"]],
            "nichts_laeuft": not any(g["items"] for g in groups),
            "bereiche": [s.label for s in progress.SOURCES.values()]}


_KIND = {**_STR, "description": "person, firma, domain, ip, code (Programmierauftrag) oder frei (freier Auftrag)"}
TEAM_TOOLS = [
    Tool("team_auftrag", "Auftrag an KI-Mitarbeiter",
         "Gibt einem KI-Mitarbeiter (AI Team) einen Auftrag, der im Hintergrund läuft – z. B. „Finde Person X, du hast "
         "vier Stunden“: Standardprüfung, Tiefenrecherche im Zeitbudget, am Ende eine Akte als PDF und ein Bericht "
         "(Telegram). Personen nur mit geschäftlichem Anlass (frag danach, falls er fehlt). Freie Aufträge "
         "(art=frei) beschreibst du in anweisung.",
         _obj({"art": _KIND, "ziel": {**_STR, "description": "Name, Firma, Domain oder IP-Adresse"},
               "stunden": {"type": "number", "description": "Zeitbudget in Stunden (höchstens 12)"},
               "minuten": _INT, "anlass": {**_STR, "description": "Geschäftlicher Anlass (Pflicht bei Personen)"},
               "anweisung": {**_STR, "description": "Worauf achten bzw. was bei art=frei zu tun ist"},
               "mitarbeiter": _AGENT,
               "im_blick_behalten": {"type": "boolean", "description": "Danach in Abständen weiter beobachten"},
               "kurz": {"type": "boolean", "description": "Nur wenn der Nutzer ausdrücklich sagt, dass eine kurze Suche "
                                                          "reicht: ohne Tiefenrecherche"},
               "ort": {**_STR, "description": "Anhaltspunkt: ungefährer Ort (Wohn- oder Arbeitsort)"},
               "firma": {**_STR, "description": "Anhaltspunkt: Firma, bei der die Person arbeitet"},
               "websites": {"type": "array", "items": {"type": "string"},
                            "description": "Anhaltspunkt: Websites, auf denen die Person/Firma öffentlich steht"},
               "geburtsjahr": _STR, "weitere": {**_STR, "description": "Weitere Anhaltspunkte"}},
              ["art"]), team_auftrag, "KI-Team"),
    Tool("fortschritt", "Was läuft gerade?",
         "Stand aller Hintergrundvorgänge: Trainings der lokalen KI in Prozent, Tiefenrecherchen, Aufträge des KI-Teams, "
         "OSINT-Prüfungen, Modell-Downloads. Für Fragen wie „Wie weit ist das Training?“ oder „Was macht Vera gerade?“.",
         _obj({"bereich": {**_STR, "description": "Optional: training, recherche, team, osint, download"}}),
         fortschritt, "System"),
    Tool("team_notiz", "Notizbuch: ablegen",
         "Legt eine Notiz im eigenen Notizbuch (eigene Datenbank des Mitarbeiters) ab: art=wissen (Dauerhaftes, gleicher "
         "Titel aktualisiert), gedanke (Überlegungen, Hypothesen) oder mitschrift (Gesprächs-/Arbeitsprotokoll).",
         _obj({"art": {**_STR, "description": "wissen, gedanke oder mitschrift"}, "titel": _STR,
               "inhalt": {**_STR, "description": "Gegliederter Text in Markdown"}, "mitarbeiter": _AGENT},
              ["art", "titel", "inhalt"]), team_notiz, "KI-Team"),
    Tool("team_notizen", "Notizbuch: nachschlagen",
         "Liest das eigene Notizbuch: Wissen, Gedanken, Mitschriften und abgelegte Akten – optional gefiltert.",
         _obj({"art": {**_STR, "description": "wissen, gedanke, mitschrift, akte oder leer"}, "suche": _STR,
               "mitarbeiter": _AGENT}), team_notizen, "KI-Team"),
    Tool("team_kollege", "Kollegen beauftragen",
         "Gibt einem Kollegen im KI-Team einen Teilauftrag (z. B. Kai: „Bau aus diesen Funden eine HTML-Übersicht“) und "
         "wartet auf sein Ergebnis (Antwort, Dateien, Vorschau) – oder lässt ihn im Hintergrund arbeiten (warten=false).",
         _obj({"mitarbeiter": {**_STR, "description": "Name des Kollegen"},
               "auftrag": {**_STR, "description": "Klarer Auftrag mit allen nötigen Daten"},
               "warten": {"type": "boolean", "description": "Auf das Ergebnis warten (Standard: ja)"},
               "minuten": {**_INT, "description": "Zeitbudget (Standard 15, höchstens 120)"}},
              ["mitarbeiter", "auftrag"]), team_kollege, "KI-Team"),
    Tool("team_status", "KI-Team: Status",
         "Wer ist im KI-Team, wer arbeitet gerade woran (Phase, Fortschritt), ist der lokale Rechner an?",
         _obj({"mitarbeiter": _AGENT}), team_status, "KI-Team"),
    Tool("team_auftrag_beenden", "Auftrag beenden",
         "Beendet einen laufenden Auftrag eines KI-Mitarbeiters sofort: art=abschliessen (jetzt mit dem bisherigen "
         "Stand fertig machen und die Akte abgeben, z. B. „Kai, mach jetzt fertig“) oder art=abbrechen (verwerfen).",
         _obj({"mitarbeiter": _AGENT, "auftrag": {**_STR, "description": "Kennung, Teil des Titels oder „alle“ (optional)"},
               "art": {**_STR, "enum": ["abschliessen", "abbrechen"]}}), team_auftrag_beenden, "KI-Team"),
    Tool("team_im_blick", "Im Blick behalten",
         "Beobachtungen der KI-Mitarbeiter: auflisten, starten (Person/Firma/Domain/IP in Abständen weiter "
         "recherchieren, jedes Mal mit neuem Ansatz), stoppen, sofort eine Runde, Rhythmus ändern, löschen.",
         _obj({"aktion": {**_STR, "description": "liste, start, stopp, jetzt, rhythmus, löschen"},
               "ziel": _STR, "art": _KIND, "anlass": _STR,
               "rhythmus": {**_STR, "description": "gestaffelt, taeglich, woechentlich, monatlich"},
               "minuten": {**_INT, "description": "Suchzeit je Runde"}, "mitarbeiter": _AGENT}),
         team_im_blick, "KI-Team"),
    Tool("team_akten", "Akten durchsuchen",
         "Durchsucht die Akten, die KI-Mitarbeiter abgegeben haben (Titel, Gegenstand und Volltext).",
         _obj({"suche": _STR, "mitarbeiter": _AGENT, "art": _KIND,
               "nur_ungelesen": {"type": "boolean"}}), team_akten, "KI-Team"),
    Tool("team_akte_lesen", "Akte lesen", "Liest eine Akte vollständig (Kennung oder Suchbegriff).",
         _obj({"akte": _STR}, ["akte"]), team_akte_lesen, "KI-Team"),
    Tool("team_vergleich", "Akten vergleichen",
         "Was ist zu einem Gegenstand zwischen der ersten und der neuesten Akte neu hinzugekommen?",
         _obj({"gegenstand": _STR}, ["gegenstand"]), team_vergleich, "KI-Team"),
    Tool("team_zeitleiste", "Zeitleiste eines Gegenstands",
         "Alle Akten und Runden zu einer Person, Firma, Domain oder IP in zeitlicher Reihenfolge.",
         _obj({"gegenstand": _STR}, ["gegenstand"]), team_zeitleiste, "KI-Team"),
    Tool("team_mitarbeiter", "KI-Mitarbeiter verwalten",
         "KI-Mitarbeiter auflisten, anlegen (Vorlage recherche, assistenz, analyse, radar, texte oder eigene), "
         "ändern (Persönlichkeit, Aufgaben, Laufzeit lokal/api/auto, eigenes lokales Modell, Tagesroutine, "
         "Konnektoren wie Gmail oder GitHub zuteilen) oder entfernen.",
         _obj({"aktion": {**_STR, "description": "liste, anlegen, ändern, löschen"}, "name": _STR, "rolle": _STR,
               "vorlage": _STR, "persoenlichkeit": _STR, "aufgaben": _STR,
               "laufzeit": {**_STR, "description": "lokal, api oder auto"},
               "tagesroutine": {**_STR, "description": "Was er jeden Tag tun soll"},
               "rhythmus": {**_STR, "description": "aus, taeglich, werktags, woechentlich"},
               "aktiv": {"type": "boolean"},
               "lokales_modell": {**_STR, "description": "Lokales Modell des Mitarbeiters (Name oder Kennung, "
                                                         "„standard“ = wie Ægis)"},
               "konnektoren": {"type": "array", "items": _STR,
                               "description": "Verbundene Konnektoren, die er nutzen darf (Namen wie „Gmail“; "
                                              "ersetzt die bisherigen, [\"keine\"] nimmt alle weg)"}}),
         team_mitarbeiter, "KI-Team"),
]

__all__ = ["TEAM_TOOLS", "KINDS"]
