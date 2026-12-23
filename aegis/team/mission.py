"""Ablauf eines Auftrags an einen KI-Mitarbeiter.

Rechercheauftrag (Person, Firma, Domain, IP):
  1. Standardprüfung der OSINT-Recherche (Register, Website, Presse, Sanktionslisten …), Folgeprüfungen abwarten.
     Bei einer IP-Adresse: Reverse-DNS-Namen als Domain-Profil weiterverfolgen.
  2. Tiefenrecherche im restlichen Zeitbudget (lokales Modell oder API, je nach Mitarbeiter) – mit einer Leitfrage,
     die bei Beobachtungen jede Runde einen neuen Ansatz verfolgt.
  3. Akte: Kurzfazit, Neues seit der letzten Runde, wichtigste Funde, Standardprüfung, Tiefenrecherche,
     Arbeitsweise – als Markdown und als PDF im Berichtsdesign, abgelegt in den Akten und in der Datenbank des
     Mitarbeiters.
  4. Bericht: Glocke, Mitteilung und – falls verknüpft – Telegram mit PDF und der Frage „Im Blick behalten?“.

Freier Auftrag / Programmierauftrag / Tagesroutine: derselbe Agent wie im Chat (eigenes Gespräch je Auftrag), mit
Persönlichkeit, Werkzeugen und Datenbank des Mitarbeiters; das Ergebnis wird zur Akte, Dateien aus dem Code-Arbeitsplatz
hängen daran.

Bericht erst nach der Tiefenrecherche: Reicht das Zeitbudget nicht, wird es verlängert. Nur „kurze Suche reicht“
(``quick``) liefert die Akte direkt nach der Standardprüfung.

Zusammenarbeit: ``delegate`` gibt einem Kollegen einen Teilauftrag und wartet auf sein Ergebnis (Werkzeug team_kollege).
Vera lässt sich so vor der Akte von Kai eine interaktive HTML-Übersicht bauen und fasst danach alles zusammen.
Nach jedem Auftrag legt der Mitarbeiter eine Mitschrift in seinem Notizbuch (eigene Datenbank) ab.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import inspect
import json
import logging
import re
import secrets
from typing import TYPE_CHECKING

from .. import servertext, usage
from ..db import now
from .service import KINDS, OSINT_KIND, TeamError, _json

if TYPE_CHECKING:
    from .service import TeamService

log = logging.getLogger("aegis.team")

REPORT_RESERVE_MIN = 8      # Minuten fürs Schreiben des Berichts der Tiefenrecherche
MIN_DEEP_MINUTES = 15       # so lange läuft die Tiefenrecherche mindestens – der Bericht kommt erst danach
HANDOFF_MINUTES = 15        # so lange wartet ein Mitarbeiter höchstens auf den Teilauftrag eines Kollegen
DEEP_GRACE_SECONDS = 15 * 60  # so lange darf die Tiefenrecherche nach Fristende noch ihren Bericht schreiben
STOP_GRACE_SECONDS = 45     # „Jetzt abschließen“: so lange darf die laufende Standardprüfung noch zu Ende kommen
STOPPED_DEEP_SECONDS = 10 * 60  # „Jetzt abschließen“: länger wartet die Akte nicht auf den Bericht der Tiefenrecherche
MAX_ITEMS = 160

# Neue Ansätze für Beobachtungsrunden – jede Runde einer, der noch nicht dran war
APPROACHES: dict[str, list[tuple[str, str, str]]] = {
    "person": [
        ("funktionen", "Ämter und Funktionen", "Welche Ämter, Funktionen und Beteiligungen hat {t} aktuell laut "
         "Handelsregister-Bekanntmachungen und Firmenwebsites – gibt es neue Bestellungen oder Abberufungen?"),
        ("presse", "Presse und Lokalzeitungen", "Wo wird {t} in Lokalzeitungen, Fachpresse oder Pressemitteilungen "
         "der letzten Monate erwähnt, und in welchem Zusammenhang?"),
        ("projekte", "Projekte, Vereine, Veranstaltungen", "In welchen Projekten, Vereinen, Verbänden, Vorträgen oder "
         "Veranstaltungen taucht {t} öffentlich auf (Team-Seiten, Programme, Protokolle)?"),
        ("fachlich", "Veröffentlichungen und Fachbeiträge", "Welche Fachbeiträge, Veröffentlichungen, Patente oder "
         "Auszeichnungen gibt es von oder zu {t}?"),
        ("firmen", "Neue Firmen und Beteiligungen", "Sind seit der letzten Prüfung neue Firmen, Gesellschafter-"
         "Beteiligungen oder Standorte im Zusammenhang mit {t} öffentlich geworden?"),
        ("offen", "Offene Punkte gezielt prüfen", "Welche offenen Punkte und Widersprüche aus der bisherigen Akte zu "
         "{t} lassen sich mit neuen Quellen klären?"),
    ],
    "firma": [
        ("bekanntmachungen", "Register und Bekanntmachungen", "Welche neuen Bekanntmachungen gibt es zu {t} "
         "(Handelsregister, Insolvenzbekanntmachungen, Jahresabschlüsse, Kapitalmaßnahmen)?"),
        ("presse", "Presse und Reputation", "Was berichten Presse, Fachportale und Pressemitteilungen aktuell über "
         "{t} – gibt es Kritik, Rechtsstreit, Rückrufe oder Auszeichnungen?"),
        ("personal", "Geschäftsführung und Schlüsselpersonen", "Gab es Wechsel in Geschäftsführung, Prokura oder bei "
         "Schlüsselpersonen von {t}, und was ist über die neuen Personen beruflich bekannt?"),
        ("standorte", "Standorte, Töchter, Verflechtungen", "Welche Standorte, Tochtergesellschaften, Beteiligungen "
         "und Partner hat {t} – was ist neu?"),
        ("auftraege", "Ausschreibungen und Aufträge", "Welche öffentlichen Ausschreibungen, Zuschläge, Förderungen "
         "oder großen Kundenaufträge gibt es im Zusammenhang mit {t}?"),
        ("offen", "Offene Punkte gezielt prüfen", "Welche offenen Punkte und Widersprüche aus der bisherigen Akte zu "
         "{t} lassen sich mit neuen Quellen klären?"),
    ],
    "domain": [
        ("inhalt", "Inhalte und Betreiber", "Wer betreibt {t}, was wird dort angeboten, und hat sich am Impressum oder "
         "Angebot etwas geändert?"),
        ("erwaehnung", "Erwähnungen im Netz", "Wo wird {t} im Netz erwähnt – Warnungen, Bewertungen, Presse, Foren?"),
        ("verwandt", "Verwandte Domains und Marken", "Welche verwandten Domains, Marken oder Firmen hängen mit {t} "
         "zusammen?"),
        ("offen", "Offene Punkte gezielt prüfen", "Welche offenen Punkte aus der bisherigen Akte zu {t} lassen sich "
         "klären?"),
    ],
    "ip": [
        ("netz", "Netzbetreiber und Hosting", "Wer betreibt das Netz um die IP-Adresse {t}, und welche Dienste oder "
         "Domains sind dort öffentlich bekannt?"),
        ("ruf", "Ruf und Warnungen", "Gibt es öffentliche Warnungen, Berichte oder Erwähnungen zur IP-Adresse {t} "
         "oder ihrem Netz?"),
        ("offen", "Offene Punkte gezielt prüfen", "Welche offenen Punkte aus der bisherigen Akte zu {t} lassen sich "
         "klären?"),
    ],
}


def first_question(row: dict) -> str:
    target = row["target"]
    extra = f" Besonders wichtig: {row['instruction']}" if row["instruction"] and row["round"] <= 1 else ""
    base = {
        "person": f"Was ist öffentlich und beruflich über {target} belegbar – Funktionen, Firmen, Stationen, "
                  "Erwähnungen in Presse und auf Websites – über die Standardprüfung hinaus?",
        "firma": f"Was ist öffentlich über {target} bekannt – wirtschaftliche Lage, Personen, Standorte, Presse, "
                 "Auffälligkeiten – über die Standardprüfung hinaus?",
        "domain": f"Wer steht hinter {target}, wofür wird die Domain genutzt, und was ist darüber öffentlich bekannt?",
        "ip": f"Was ist öffentlich über die Dienste und Domains auf der IP-Adresse {target} bekannt?",
    }.get(row["kind"], row["instruction"])
    if row["round"] > 1 and row["instruction"]:
        return row["instruction"]
    return (base + extra + hints_text(_json(row.get("state"), {}).get("hints")))[:1900]


def hints_text(hints: dict | None) -> str:
    """„Anhaltspunkte vom Auftraggeber“ für die Leitfrage der Tiefenrecherche."""
    if not hints:
        return ""
    labels = (("ort", "Ort"), ("firma", "Firma"), ("geburtsjahr", "Geburtsjahr"), ("weitere", "Weiteres"))
    bits = [f"{label}: {hints[key]}" for key, label in labels if hints.get(key)]
    if (hints.get("location") or {}).get("label") and not hints.get("ort"):
        bits.insert(0, f"Ort: {hints['location']['label']}")
    if hints.get("websites"):
        bits.append("Websites, auf denen die Person bzw. Firma öffentlich steht: " + ", ".join(hints["websites"][:5]))
    return (" Anhaltspunkte vom Auftraggeber – " + "; ".join(bits) + ".") if bits else ""


def case_options(kind: str, hints: dict | None) -> dict:
    """Anhaltspunkte als Optionen der Standardprüfung (aegis/osint): Person location/city/company/domain/birth_year,
    Firma city/domain."""
    hints = hints or {}
    options: dict = {}
    first_site = re.sub(r"^(?:https?://)?(?:www\.)?", "", (hints.get("websites") or [""])[0], flags=re.I).split("/")[0]
    if kind == "person":
        if hints.get("location"):
            options["location"] = hints["location"]
        if hints.get("ort"):
            options["city"] = hints["ort"]
        if hints.get("firma"):
            options["company"] = hints["firma"]
        if first_site:
            options["domain"] = first_site
            options["websites"] = list(hints.get("websites") or [])[:8]
        year = re.search(r"\b(19|20)\d{2}\b", str(hints.get("geburtsjahr") or ""))
        if year:
            options["birth_year"] = int(year.group(0))
    elif kind == "firma":
        if hints.get("ort"):
            options["city"] = hints["ort"]
        if first_site:
            options["domain"] = first_site
    return options


def next_approach(watch: dict) -> dict:
    """Der nächste Suchansatz einer Beobachtung: zuerst die, die noch nicht dran waren, dann von vorn."""
    options = APPROACHES.get(watch["kind"], APPROACHES["firma"])
    used = _json(watch.get("approaches"), [])
    fresh = [o for o in options if o[0] not in used]
    key, label, template = (fresh or options)[0] if fresh else options[len(used) % len(options)]
    return {"key": key, "label": label, "question": template.format(t=watch["target"])}


# --- Ablauf ----------------------------------------------------------------------------------------------------
@usage.in_area("team")
async def run(svc: "TeamService", task_id: str) -> None:
    row = svc.task_row(task_id)
    if row["kind"] in OSINT_KIND:
        await _osint(svc, row)
    else:
        await _free(svc, row)


async def resume(svc: "TeamService", task_id: str) -> None:
    row = svc.task_row(task_id)
    if row["phase"] in ("akte", "uebergabe"):
        await finish(svc, task_id)
    else:
        svc.step(task_id, "Ægis wurde neu gestartet – der Auftrag geht weiter.")
        await run(svc, task_id)


def _owner(svc: "TeamService", row: dict) -> dict:
    user = svc.core.user_by_id(row["user_id"])
    if not user:
        raise TeamError("Das Konto zu diesem Auftrag gibt es nicht mehr.")
    return user


async def until_stop(svc: "TeamService", task_id: str, coro, grace: float | None = None):
    """Einen Schritt ausführen, der sich nicht selbst um „Abbrechen“/„Jetzt abschließen“ kümmert (z. B. die
    Standardprüfung): Abbrechen beendet ihn sofort, Abschließen nach ``grace`` Sekunden. Gibt ``True`` zurück, wenn er
    vorzeitig beendet wurde (der Teilstand ist dann gespeichert)."""
    grace = STOP_GRACE_SECONDS if grace is None else grace
    job = asyncio.ensure_future(coro)
    stop_seen = 0.0
    try:
        while True:
            done, _ = await asyncio.wait({job}, timeout=1.0)
            if done:
                job.result()
                return False
            row = svc.core.db.one("SELECT status, state FROM team_tasks WHERE id = ?", (task_id,))
            if not row or row["status"] != "laeuft":
                break
            if _json(row["state"], {}).get("stop"):
                stop_seen = stop_seen or now()
                if now() - stop_seen >= grace:
                    break
    except asyncio.CancelledError:
        job.cancel()
        raise
    job.cancel()
    try:
        await job
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 – der Teilstand zählt, nicht der Fehler beim Aufhören
        log.info("Schritt von Auftrag %s beim Abbrechen", task_id, exc_info=True)
    return True


def _minutes_left(row: dict) -> float:
    started = row["started_at"] or now()
    return row["budget_minutes"] - (now() - started) / 60


async def _osint(svc: "TeamService", row: dict) -> None:
    from ..localai.research import ResearchError, research
    from ..osint import service as osint

    core = svc.core
    user = _owner(svc, row)
    agent = svc.agent(row["agent_id"])
    state = _json(row["state"], {})
    case_ids: list[str] = state.get("case_ids") or []
    if not case_ids:
        options = {"legitimate": True, "mode": "beides"} if row["kind"] == "person" else {}
        options.update(case_options(row["kind"], state.get("hints")))
        options["team_task"] = row["id"]
        try:
            case = osint.create_case(core, user, OSINT_KIND[row["kind"]], row["target"], row["purpose"], row["note"],
                                     options, channel="team")
        except osint.OsintError as exc:
            svc.save_state(row["id"], status="fehler", phase="", error=str(exc)[:300], finished_at=now())
            return
        case_ids = [case["id"]]
        state = _json(svc.task_row(row["id"])["state"], {})
        state["case_ids"] = case_ids
        svc.save_state(row["id"], state=state, phase="standard")
        svc.step(row["id"], f"Standardprüfung gestartet: {KINDS[row['kind']]} {row['target']}.")
    for case_id in list(case_ids):
        case = osint.get_case(core, case_id, None, deep=False)
        if case["status"] == "laeuft":
            early = await until_stop(svc, row["id"], osint.run_case(core, case_id, children="wait"))
            if svc.stopped(row["id"]):
                return  # abgebrochen: keine Tiefenrecherche, keine Akte
            case = osint.get_case(core, case_id, None, deep=False)
            svc.step(row["id"], f"Standardprüfung {case['kind_label']} vorzeitig beendet – der Teilstand zählt." if early
                     else f"Standardprüfung {case['kind_label']} fertig: {case['summary'] or case['status']}.")
    deep_case = case_ids[0]
    if row["kind"] == "ip" and len(case_ids) == 1:
        deep_case = ""
        result = osint.get_case(core, case_ids[0], None, deep=False).get("result") or {}
        names = [str(n).rstrip(".").lower() for n in (result.get("sections") or {}).get("ptr") or []]
        domain = next((n for n in names if n.count(".") >= 1 and not n.endswith((".arpa",))), "")
        if domain and _minutes_left(svc.task_row(row["id"])) > 10:
            parts = domain.split(".")
            domain = ".".join(parts[-3:] if len(parts) > 2 and parts[-2] in ("co", "com", "org", "net", "ac", "gv")
                              else parts[-2:])
            try:
                follow = osint.create_case(core, user, "domain", domain, "sonstiges" if row["purpose"] not in
                                           osint.PURPOSES or row["purpose"] == "datenleck" else row["purpose"],
                                           row["note"] or f"Domain zur IP-Adresse {row['target']}",
                                           {"parent": case_ids[0], "team_task": row["id"]}, channel="team")
                svc.step(row["id"], f"Reverse-DNS führt zu {domain} – prüfe die Domain mit.")
                await osint.run_case(core, follow["id"], children="none")
                case_ids.append(follow["id"])
                deep_case = follow["id"]
                state = _json(svc.task_row(row["id"])["state"], {})
                state["case_ids"] = case_ids
                svc.save_state(row["id"], state=state)
            except osint.OsintError as exc:
                svc.step(row["id"], f"Domain {domain} nicht geprüft: {exc}")
    current = svc.task_row(row["id"])
    if current["status"] != "laeuft":
        return  # abgebrochen
    state = _json(current["state"], {})
    if state.get("quick") and not state.get("stop"):
        svc.step(row["id"], "Kurze Suche gewünscht – die Akte kommt ohne Tiefenrecherche.")
        await finish(svc, row["id"])
        return
    left = _minutes_left(current) - REPORT_RESERVE_MIN
    if deep_case and left < MIN_DEEP_MINUTES and not state.get("stop"):
        # Bericht erst nach der Tiefenrecherche: lieber das Zeitbudget verlängern als ohne sie abgeben
        used = (now() - (current["started_at"] or now())) / 60
        budget = int(used + MIN_DEEP_MINUTES + REPORT_RESERVE_MIN + 1)
        svc.save_state(row["id"], budget_minutes=budget)
        svc.step(row["id"], f"Zeitbudget auf {budget} Minuten verlängert – der Bericht kommt erst nach der "
                            "Tiefenrecherche.")
        current = svc.task_row(row["id"])
        left = _minutes_left(current) - REPORT_RESERVE_MIN
    if state.get("stop") or not deep_case:
        await finish(svc, row["id"])
        return
    model = svc.research_model(agent)
    question = first_question(current)
    seeds = (state.get("hints") or {}).get("websites") or []
    extra = {"seeds": seeds} if seeds and "seeds" in inspect.signature(research(core).start).parameters else {}
    try:
        item = research(core).start(user, deep_case, question, int(left), model=model, channel="team", **extra)
    except ResearchError as exc:
        svc.step(row["id"], f"Keine Tiefenrecherche: {exc}")
        state["deep_error"] = str(exc)[:300]
        svc.save_state(row["id"], state=state)
        await finish(svc, row["id"])
        return
    state["research_id"] = item["id"]
    state["question"] = question
    svc.save_state(row["id"], state=state, phase="tief")
    svc.step(row["id"], f"Tiefenrecherche läuft ({int(left)} Minuten, {'lokal' if not model.startswith('api:') else 'API'}).")
    research(core).wake.set()


def deep_done(svc: "TeamService", row: dict) -> bool:
    """Ist die Tiefenrecherche fertig? Läuft sie über die Frist hinaus, wird sie zum Bericht gebeten."""
    from ..localai.research import ResearchError, research

    state = _json(row["state"], {})
    research_id = state.get("research_id")
    if not research_id:
        return True
    try:
        item = research(svc.core).get(research_id, None, full=False)
    except ResearchError:
        return True
    if item["status"] in ("fertig", "abgebrochen", "fehler"):
        return True
    deadline = (row["started_at"] or now()) + row["budget_minutes"] * 60
    if state.get("stop") and now() - float(state.get("stop_at") or now()) > STOPPED_DEEP_SECONDS:
        return True  # „Jetzt abschließen“: nicht ewig auf den Bericht warten – die Akte nimmt den Zwischenstand
    if (state.get("stop") or now() > deadline) and not item["stopping"]:
        try:
            owner = svc.core.user_by_id(row["user_id"]) or {"id": row["user_id"], "role": "admin"}
            research(svc.core).stop(research_id, owner)
            svc.step(row["id"], "Zeit ist um – die Tiefenrecherche schreibt ihren Bericht.")
        except ResearchError:
            return True
    if now() > deadline + DEEP_GRACE_SECONDS + 3600:
        return True  # hängt: lieber mit dem Zwischenstand die Akte schreiben
    return False


async def _free(svc: "TeamService", row: dict) -> None:
    from ..agent.runner import create_conversation, run_agent
    from . import code, coder

    user = _owner(svc, row)
    agent = svc.agent(row["agent_id"])
    state = _json(row["state"], {})
    conv_id = state.get("conversation_id") or ""
    if not conv_id or not svc.core.db.one("SELECT 1 FROM conversations WHERE id = ?", (conv_id,)):
        # jeder Auftrag ein eigenes Gespräch – eigener Code-Arbeitsplatz, kein fremder Verlauf; in einem Projekt
        # arbeitet das Gespräch im Projektordner
        conv = create_conversation(svc.core, user["id"], "auftrag", f"{KINDS.get(row['kind'], 'Auftrag')}: "
                                   f"{row['target'][:70]}")
        conv_id = conv["id"]
        svc.core.db.x("UPDATE conversations SET agent_id = ? WHERE id = ?", (agent["id"], conv_id))
        if state.get("project_id"):
            from . import projects

            projects.link(svc.core, conv_id, state["project_id"])
            projects.before_task(svc.core, svc.task_row(row["id"]))
        state = _json(svc.task_row(row["id"])["state"], {})
        state["conversation_id"] = conv_id
        state["workspace"] = code.workspace_for(svc.core, conv_id)
        svc.save_state(row["id"], state=state)
    parent = state.get("parent") and svc.core.db.one("SELECT t.*, a.name AS agent_name FROM team_tasks t LEFT JOIN "
                                                     "team_agents a ON a.id = t.agent_id WHERE t.id = ?",
                                                     (state["parent"],))
    intro = f"Auftrag von deiner Kollegin/deinem Kollegen {parent['agent_name']}:\n\n" if parent else ""
    has_code = any(t.startswith("code_") for t in agent["tools"])
    if has_code:
        closing = ("Lege alle Dateien mit code_datei_schreiben an, teste mit code_ausfuehren bzw. code_tests, wo es geht, "
                   "und gib erst ab, wenn es läuft. Antworte zum Schluss als Arbeitsbericht in Markdown: zuerst "
                   "„## Kurzfazit“ (was gebaut wurde, zwei bis drei Sätze), dann „## Was ich gemacht habe“ (die "
                   "wichtigsten Schritte und Entscheidungen), „## Dateien“ (jede neue oder geänderte Datei mit einem "
                   "Satz), „## Start“, „## Getestet“ (welche Tests, Ergebnis) und – falls vorhanden – „## Offene "
                   "Punkte“.")
    else:
        closing = ("Liefere das Ergebnis als Akte in Markdown: zuerst „## Kurzfazit“ mit zwei bis drei Sätzen, danach "
                   "gegliederte Abschnitte mit Stichpunkten und – wo vorhanden – Quellen.")
    prompt = f"{intro}{row['instruction']}\n\n{closing}"
    if has_code and coder.wants_files(row["instruction"]) and svc.core.get_bool("team_code_rounds"):
        # Programmieren ohne Zeitbudget: Bauen → Prüfen → Selbstkontrolle → Bericht, nur mit echten Dateien im
        # Projektordner (aegis/team/coder.py)
        result = await coder.run_rounds(svc, row, user, conv_id, f"{intro}{row['instruction']}", closing)
        if result["aborted"]:
            return  # abgebrochen: Status steht schon, keine Akte
        state = _json(svc.task_row(row["id"])["state"], {})
        state["rounds"] = [{"runde": r["runde"], "schwerpunkt": r.get("schwerpunkt", ""), "diff": r["diff"],
                            "ts": r["ts"]} for r in result["rounds"]]
        state["changes"] = result["diff"]
        state["early"] = result["early"]
        if not result["ok"]:
            state["work_log"] = work_log(svc.core, conv_id, row["started_at"] or 0)
            svc.save_state(row["id"], state=state, status="fehler", phase="", error=result["error"][:300],
                           finished_at=now())
            return
        message = result["message"] or {"content": "", "meta": {}}
        answer = result["answer"]
    else:
        timeout = row["budget_minutes"] * 60 if row["budget_minutes"] else coder.ROUND_SECONDS
        message = await coder.turn(svc, row["id"], run_agent(svc.core, user, conv_id, prompt, channel="auftrag"),
                                   timeout=max(300, timeout))
        current = svc.task_row(row["id"])
        if current["status"] != "laeuft":
            return  # abgebrochen
        if message is None:
            svc.save_state(row["id"], status="fehler", phase="", error="Zeitbudget überschritten.", finished_at=now())
            return
        state = _json(current["state"], {})
        if message["meta"].get("error"):
            svc.save_state(row["id"], status="fehler", phase="", error=str(message["meta"]["error"])[:300],
                           finished_at=now())
            return
        answer = message["content"]
    state["answer"] = answer
    state["conversation_id"] = conv_id
    state["files"] = message["meta"].get("files") or []
    state["workspace"] = code.workspace_for(svc.core, conv_id)
    state["work_log"] = work_log(svc.core, conv_id, row["started_at"] or 0)
    svc.save_state(row["id"], state=state)
    await finish(svc, row["id"])


def _args_text(name: str, args: dict) -> str:
    """Kurzbeschreibung eines Werkzeugaufrufs für den Arbeitsbericht."""
    if not isinstance(args, dict):
        return ""
    if name == "code_datei_schreiben":
        size = args.get("bytes") or len(str(args.get("inhalt") or "").encode())
        return f"{args.get('pfad', '')} ({max(1, round(size / 1024))} KB)"
    if name in ("code_datei_lesen", "code_datei_loeschen", "code_ausfuehren"):
        return str(args.get("pfad") or "")
    if name == "team_kollege":
        whom = f"Auftrag an {args.get('mitarbeiter', '')}"
        return f"{whom}: {' '.join(str(args.get('auftrag', '')).split())[:140]}"
    if name == "team_frage":
        return " ".join(str(args.get("frage", "")).split())[:160]
    for key in ("query", "frage", "suche", "url", "ziel", "titel", "name"):
        if args.get(key):
            return " ".join(str(args[key]).split())[:140]
    return ""


def work_log(core, conversation_id: str, since: float) -> list[dict]:
    """Alle Werkzeugaufrufe eines Auftrags (aus den Nachrichten seines Gesprächs) für den Arbeitsbericht."""
    out: list[dict] = []
    rows = core.db.q("SELECT meta, created_at FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                     "AND created_at >= ? ORDER BY created_at", (conversation_id, since - 5))
    for message in rows:
        meta = _json(message["meta"], {})
        for step in meta.get("steps") or []:
            if step.get("kind") == "note" and step.get("text"):
                out.append({"kind": "note", "text": " ".join(step["text"].split())[:300], "ts": message["created_at"]})
            if step.get("kind") != "tool":
                continue
            out.append({"kind": "tool", "name": step.get("name", ""), "label": step.get("label", step.get("name", "")),
                        "detail": _args_text(step.get("name", ""), step.get("args") or {}),
                        "ok": step.get("ok", True) is not False, "ms": step.get("ms") or 0,
                        "result": " ".join(str(step.get("result") or "").split())[:240], "ts": message["created_at"]})
    return out[-160:]


# --- Zusammenarbeit ----------------------------------------------------------------------------------------------
async def delegate(svc: "TeamService", parent_id: str, colleague: dict, instruction: str, kind: str = "frei",
                   minutes: int | None = None, wait: bool = True, user: dict | None = None,
                   by: str = "", what: str = "") -> dict:
    """Teilauftrag an einen Kollegen. ``parent_id``: der Auftrag, aus dem heraus abgegeben wird (leer, wenn ein
    Mitarbeiter im Chat abgibt – dann zählt ``user``). ``wait``: gleich hier ausführen und das Ergebnis zurückgeben
    (Antwort, Dateien, Akte) – sonst läuft er im Hintergrund wie jeder Auftrag."""
    from . import code

    parent = svc.task_row(parent_id) if parent_id else None
    user = _owner(svc, parent) if parent else user
    if not user:
        raise TeamError("Ohne Auftraggeber lässt sich nichts abgeben.")
    if parent and colleague["id"] == parent["agent_id"]:
        raise TeamError("Den Auftrag an sich selbst zu geben bringt nichts.")
    if not colleague["enabled"]:
        raise TeamError(f"{colleague['name']} ist gerade pausiert.")
    depth = 0
    cursor = parent
    while cursor and _json(cursor["state"], {}).get("parent") and depth < 5:
        cursor = svc.core.db.one("SELECT * FROM team_tasks WHERE id = ?", (_json(cursor["state"], {})["parent"],))
        depth += 1
    if depth >= 2:
        raise TeamError("Teilaufträge lassen sich höchstens zweimal weitergeben.")
    if kind not in ("frei", "code"):
        kind = "code" if any(t.startswith("code_") for t in colleague["tools"]) else "frei"
    minutes = int(max(5, min(120, minutes or HANDOFF_MINUTES)))
    ok, reason = await svc.ready(colleague)
    if wait and not ok:
        raise TeamError(f"{colleague['name']} kann gerade nicht arbeiten: {reason or 'Rechner aus'}")
    by = by or (svc.core.db.val("SELECT name FROM team_agents WHERE id = ?", (parent["agent_id"],)) if parent else "")
    child = svc.create_task(user, colleague["id"], kind, "", minutes,
                            instruction=(f"(Auftrag von {by}) " if by and not parent else "") + instruction,
                            channel=parent["channel"] if parent else "web", parent_id=parent_id)
    if parent:
        state = _json(svc.task_row(parent_id)["state"], {})
        state.setdefault("handoffs", []).append({"task_id": child["id"], "agent_id": colleague["id"],
                                                 "agent": colleague["name"], "role": colleague.get("role", ""),
                                                 "by": by, "what": " ".join((what or instruction).split())[:160],
                                                 "instruction": instruction.split("\n\nDaten:\n")[0][:1500],
                                                 "ts": now(), "status": "laeuft" if wait else "wartet"})
        svc.save_state(parent_id, state=state)
        handover = f"{by} gibt an {colleague['name']} ab"
        svc.step(parent_id, f"{handover}: {' '.join((what or instruction).split())[:120]}")
    if not wait:
        return {"task_id": child["id"], "status": "wartet", "agent": colleague["name"]}
    # gleich hier ausführen – der Takt soll den Teilauftrag nicht parallel starten
    svc._active.add(child["id"])
    try:
        svc.save_state(child["id"], status="laeuft", phase="arbeit", started_at=now())
        # Wer ihn ausführt (Mac/PC im Chat): der Pi rechnet ihn dann nicht noch einmal
        if svc.node():
            svc.update_state(child["id"], runner=svc.node())
        svc.step(child["id"], f"{colleague['name']} übernimmt den Auftrag von {by}." if by else
                 f"{colleague['name']} übernimmt den Auftrag.")
        try:
            await asyncio.wait_for(_free(svc, svc.task_row(child["id"])), timeout=minutes * 60 + 60)
        except asyncio.TimeoutError:
            svc.save_state(child["id"], status="fehler", phase="", error="Zeitbudget überschritten.",
                           finished_at=now())
        except asyncio.CancelledError:
            # Abgebrochen (Auftrag des Kollegen, „Jetzt abschließen“ oder der Chat, der wartete) – der Teilauftrag
            # endet mit, statt nach einem Neustart allein weiterzulaufen. Nur beim Herunterfahren bleibt er stehen.
            if not parent or svc.stopped(parent_id) or _json(svc.task_row(parent_id)["state"], {}).get("stop"):
                _end_child(svc, child["id"], by)
            raise
    finally:
        svc._active.discard(child["id"])
    done = svc.task_row(child["id"])
    child_state = _json(done["state"], {})
    files = code.listing(svc.core, child_state["workspace"]) if child_state.get("workspace") else []
    result = {"task_id": child["id"], "status": done["status"], "agent": colleague["name"],
              "answer": child_state.get("answer", ""), "error": done["error"], "akte_id": done["akte_id"],
              "workspace": child_state.get("workspace", ""), "files": files}
    if parent:
        state = _json(svc.task_row(parent_id)["state"], {})
        for item in state.get("handoffs", []):
            if item["task_id"] == child["id"]:
                item.update(status=done["status"], files=[f["path"] for f in files][:20], akte_id=done["akte_id"],
                            workspace=child_state.get("workspace", ""), finished=now(),
                            answer=_strip_title(child_state.get("answer", ""))[:3000], error=done["error"] or "",
                            steps=len(child_state.get("work_log") or []))
        svc.save_state(parent_id, state=state)
        count = f"{len(files)} Datei(en)"
        svc.step(parent_id, f"{colleague['name']} ist fertig" + (f": {count}" if files else "")
                 if done["status"] == "fertig" else
                 f"{colleague['name']} konnte nicht liefern: {done['error'] or done['status']}")
    return result


def _end_child(svc: "TeamService", child_id: str, by: str) -> None:
    if svc.core.db.val("SELECT status FROM team_tasks WHERE id = ?", (child_id,)) in ("wartet", "laeuft"):
        svc.core.db.x("UPDATE team_tasks SET status = 'abgebrochen', phase = '', finished_at = ? WHERE id = ?",
                      (now(), child_id))
        svc.step(child_id, f"Mit dem Auftrag von {by} beendet." if by else "Mit dem Auftrag beendet.")


def coder_for(svc: "TeamService", exclude: str = "") -> dict | None:
    for agent in svc.list_agents(enabled_only=True):
        if agent["id"] != exclude and "code_datei_schreiben" in agent["tools"]:
            return agent
    return None


async def html_handoff(svc: "TeamService", row: dict, agent: dict, akte: dict) -> dict | None:
    """Vera → Kai: aus den Funden eine eigenständige HTML-Übersicht bauen lassen."""
    if row["kind"] not in OSINT_KIND or _json(row["state"], {}).get("parent"):
        return None
    if not agent["settings"].get("handoff_html") or "team_kollege" not in agent["tools"]:
        return None
    coder = coder_for(svc, exclude=agent["id"])
    if not coder:
        return None
    ok, reason = await svc.ready(coder)
    if not ok:
        svc.step(row["id"], f"{coder['name']} ist gerade nicht erreichbar ({reason or 'Rechner aus'}) – die Akte kommt "
                            "ohne HTML-Übersicht.")
        return None
    data = {"gegenstand": akte["subject"], "art": KINDS.get(row["kind"]), "kurzfazit": akte["summary"],
            "kennzahlen": akte["data"]["stats"], "risiko": akte["risk"],
            "funde": [{"art": i["kind"], "text": i["text"], "gewicht": i["weight"], "quelle": i["source"]}
                      for i in akte["data"]["items"][:60]]}
    instruction = (
        f"Baue aus meiner Akte zu {KINDS.get(row['kind'])} „{akte['subject']}“ eine interaktive HTML-Übersicht als "
        "eigenständige index.html (CSS und JavaScript eingebettet, keine externen Dateien oder Bibliotheken, die Daten "
        "als JSON direkt in der Seite). Inhalt: Kopf mit Gegenstand und Kurzfazit, Kennzahlen als Kacheln, alle Funde "
        "filterbar nach Art und durchsuchbar, Quellen als Links, eine einfache Grafik (z. B. Funde je Art als Balken "
        "aus SVG). Dunkles, ruhiges Design, gut lesbar, auch auf dem Handy. Teste die Seite nicht im Browser, aber "
        "prüfe das JSON mit einem kurzen Python-Skript (code_ausfuehren), das du danach wieder löschst.\n\n"
        "Daten:\n```json\n" + json.dumps(data, ensure_ascii=False, default=str)[:24000] + "\n```\n\n"
        "Auszug aus der Akte:\n" + akte["markdown"][:5000])
    svc.save_state(row["id"], phase="uebergabe")
    try:
        result = await delegate(svc, row["id"], coder, instruction, kind="code", minutes=HANDOFF_MINUTES,
                                what=f"Interaktive HTML-Übersicht aus der Akte „{akte['subject']}“ bauen "
                                     f"({len(data['funde'])} Funde, filterbar, mit Grafik)")
    except TeamError as exc:
        svc.step(row["id"], f"Keine HTML-Übersicht: {exc}")
        result = None
    svc.save_state(row["id"], phase="akte")
    if not result or result["status"] != "fertig" or not any(f["path"].endswith((".html", ".htm"))
                                                                for f in result["files"]):
        return None
    return result


# --- Akte ------------------------------------------------------------------------------------------------------
def _key(text: str) -> str:
    norm = re.sub(r"[^a-z0-9äöüß ]+", " ", (text or "").lower())
    norm = re.sub(r"\b\d+\b", "", norm)
    return hashlib.sha1(" ".join(norm.split())[:160].encode()).hexdigest()[:16]


def collect_items(cases: list[dict], deep: dict | None) -> list[dict]:
    """Alle Funde einheitlich: Befunde, Eckdaten, Kandidaten der Personenprüfung und Funde der Tiefenrecherche."""
    items: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, text: str, weight: int, source: str = "") -> None:
        text = " ".join(str(text or "").split())
        if len(text) < 4:
            return
        key = _key(text)
        if key in seen:
            return
        seen.add(key)
        items.append({"key": key, "kind": kind, "text": text[:400], "weight": weight, "source": source})

    for case in cases:
        result = case.get("result") or {}
        for finding in result.get("findings") or []:
            if finding.get("severity") == "ok":
                continue
            weight = {"hoch": 3, "mittel": 2}.get(finding.get("severity"), 1)
            add("befund", f"{finding.get('title')}" + (f" – {finding['detail']}" if finding.get("detail") else ""),
                weight, finding.get("area", ""))
        person = (result.get("sections") or {}).get("person") or {}
        for cand in person.get("candidates") or []:
            bits = [cand.get("name", ""), cand.get("city", "")]
            roles = cand.get("roles") or cand.get("functions") or []
            if roles and isinstance(roles, list):
                bits.append(", ".join(str(r.get("label") or r.get("company") or r) if isinstance(r, dict) else str(r)
                                      for r in roles[:3]))
            add("kandidat", " · ".join(b for b in bits if b) + (f" (Übereinstimmung {cand['match']} %)"
                                                                 if cand.get("match") is not None else ""), 2)
        for fact in result.get("facts") or []:
            add("fakt", f"{fact.get('label')}: {fact.get('value')}", 1, case.get("kind_label", ""))
    for note in (deep or {}).get("notes") or []:
        src = next((s for s in (deep or {}).get("sources") or [] if s["n"] == note.get("src")), None)
        add("fund", note.get("text", ""), 2, (src or {}).get("url", ""))
    return items[:MAX_ITEMS]


def _section(markdown: str, head: str) -> str:
    match = re.search(rf"^##\s+{re.escape(head)}\s*\n(.*?)(?=^##\s|\Z)", markdown or "", re.MULTILINE | re.DOTALL)
    return match.group(1).strip() if match else ""


def _strip_title(markdown: str) -> str:
    return re.sub(r"^#\s+.*\n+", "", (markdown or "").strip(), count=1)


async def finish(svc: "TeamService", task_id: str) -> None:
    """Akte schreiben, ablegen und zustellen."""
    from ..localai.research import ResearchError, research
    from ..osint import service as osint

    core = svc.core
    row = svc.task_row(task_id)
    if row["status"] not in ("laeuft",):
        return
    svc.save_state(task_id, phase="akte")
    state = _json(row["state"], {})
    user = _owner(svc, row)
    agent = svc.agent(row["agent_id"])
    cases = []
    for case_id in state.get("case_ids") or []:
        try:
            cases.append(osint.get_case(core, case_id, None, deep=True))
        except osint.OsintError:
            continue
    deep = None
    if state.get("research_id"):
        try:
            deep = research(core).get(state["research_id"], None, full=True)
        except ResearchError:
            deep = None
    watch = core.db.one("SELECT * FROM team_watches WHERE id = ?", (row["watch_id"],)) if row["watch_id"] else None
    known = set(_json(watch["known"], [])) if watch else set()
    items = collect_items(cases, deep)
    new_items = [i for i in items if i["key"] not in known] if watch and row["round"] > 1 else []
    akte = compose(svc, row, agent, cases, deep, items, new_items, state)
    handoff = await html_handoff(svc, svc.task_row(task_id), agent, akte)
    if handoff:  # gesammelter Bericht: mit dem Beitrag des Kollegen neu zusammenstellen
        state = _json(svc.task_row(task_id)["state"], {})
        akte = compose(svc, row, agent, cases, deep, items, new_items, state, handoff=handoff)
    pdf = None
    try:
        from .pdf import akte_pdf

        avatars, agents = pdf_people(core, akte, agent)
        with servertext.using(servertext.user_language(core, core.user_by_id(row["user_id"]))):
            pdf = await asyncio.to_thread(akte_pdf, akte, agent, cases, deep, row, avatars, agents)
    except Exception:  # noqa: BLE001 – ohne PDF bleibt die Akte trotzdem lesbar
        log.exception("PDF der Akte %s", task_id)
    if svc.stopped(task_id):
        return  # während des Schreibens abgebrochen: keine Akte
    akte_id = secrets.token_hex(6)
    core.db.x(
        "INSERT INTO team_akten(id, agent_id, user_id, task_id, watch_id, kind, subject, title, summary, markdown, data, "
        "pdf, round, new_count, risk, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (akte_id, agent["id"], user["id"], task_id, row["watch_id"], row["kind"], akte["subject"], akte["title"],
         akte["summary"], akte["markdown"], json.dumps(akte["data"], ensure_ascii=False, default=str), pdf,
         row["round"], len(new_items), akte["risk"], now()))
    if watch:
        merged = list(dict.fromkeys(list(known) + [i["key"] for i in items]))[-2000:]
        core.db.x("UPDATE team_watches SET known = ? WHERE id = ?", (json.dumps(merged), watch["id"]))
    svc.save_state(task_id, status="fertig", phase="", akte_id=akte_id, finished_at=now())
    svc.step(task_id, f"Akte „{akte['title']}“ abgegeben.")
    _file_into_kb(svc, agent, user, akte)
    _mitschrift(svc, agent, user, svc.task_row(task_id), akte)
    if state.get("project_id"):
        from . import projects

        projects.record_result(core, svc.task_row(task_id), {**akte, "id": akte_id})
        await projects.restart_live(core, state["project_id"])
    _back_to_chat(svc, svc.task_row(task_id), agent, akte, akte_id)
    if state.get("parent"):
        return  # Teilauftrag: das Ergebnis holt sich der Kollege selbst, keine eigene Zustellung
    try:
        await deliver(svc, task_id, akte_id)
    except Exception:  # noqa: BLE001 – Zustellung darf die fertige Akte nicht gefährden
        log.exception("Zustellung der Akte %s", akte_id)


def pdf_people(core, akte: dict, agent: dict) -> tuple[dict[str, bytes], dict[str, dict]]:
    """Profilbilder (PNG) und Eckdaten aller Beteiligten für das PDF: Mitarbeiter, Auftraggeber, Kollegen."""
    import base64

    work = (akte.get("data") or {}).get("work") or {}
    ids = {agent["id"], (work.get("requester") or {}).get("agent_id") or ""} | {
        c.get("agent_id") or "" for c in work.get("colleagues") or []}
    ids.discard("")
    avatars, agents = {}, {}
    for agent_id in ids:
        row = core.db.one("SELECT png FROM team_avatar_png WHERE agent_id = ?", (agent_id,))
        if row:
            try:
                avatars[agent_id] = base64.b64decode(row["png"])
            except (ValueError, TypeError):
                pass
        info = core.db.one("SELECT id, name, role, avatar FROM team_agents WHERE id = ?", (agent_id,))
        if info:
            agents[agent_id] = {"id": info["id"], "name": info["name"], "role": info["role"],
                                "avatar": _json(info["avatar"], {})}
    return avatars, agents


def compose(svc: "TeamService", row: dict, agent: dict, cases: list[dict], deep: dict | None, items: list[dict],
            new_items: list[dict], state: dict, handoff: dict | None = None) -> dict:
    """Markdown der Akte plus Kennzahlen und Höhepunkte für Oberfläche und PDF."""
    kind_label = KINDS.get(row["kind"], row["kind"])
    lang = servertext.user_language(svc.core, svc.core.user_by_id(row["user_id"]))  # the summary goes on as plain text
    subject = row["target"]
    stamp = dt.datetime.now().strftime("%d.%m.%Y %H:%M")
    used = round(((row["finished_at"] or now()) - (row["started_at"] or now())) / 60)
    if row["kind"] in OSINT_KIND:
        title = (f"{subject} · Runde {row['round']}" if row["round"] > 1 else subject)
    else:
        from .projects import short_title

        title = subject if len(subject) <= 90 else short_title(subject, 90)
    report = (deep or {}).get("report") or (deep or {}).get("draft") or ""
    risk = next((c.get("risk") for c in cases if c.get("risk")), "") or ""
    fazit = _section(report, "Kurzfazit") or _section(state.get("answer", ""), "Kurzfazit")
    if not fazit:
        if cases:
            first = cases[0]
            top = [i["text"] for i in sorted(items, key=lambda i: -i["weight"])[:2]]
            fazit = first.get("summary") or servertext.translate("Standardprüfung abgeschlossen.", lang)
            if top:
                fazit += f" {servertext.translate('Wichtigste Punkte', lang)}: {'; '.join(top)}."
        elif state.get("answer"):
            fazit = re.sub(r"\s+", " ", _strip_title(state["answer"]))[:420]
        else:
            fazit = servertext.translate("Keine verwertbaren Funde.", lang)
    if row["round"] > 1:
        news = (f"{len(new_items)} neue Funde seit der letzten Runde." if new_items else
                "Seit der letzten Runde nichts Neues gefunden.")
        fazit = f"{servertext.translate(news, lang)} {fazit}"
    highlights_src = new_items or sorted(items, key=lambda i: -i["weight"])
    highlights = [i["text"] for i in highlights_src[:6]]
    counts = (deep or {}).get("counts") or {}
    stats = {"minutes": used, "budget": row["budget_minutes"], "searches": counts.get("searches", 0),
             "pages": counts.get("pages", 0), "sources": counts.get("sources", 0) + sum(
                 len((c.get("result") or {}).get("sources") or []) for c in cases),
             "findings": len(items), "new": len(new_items), "cases": len(cases)}
    lines = [f"# {title}", "",
             f"*{agent['name']}{' · ' + agent['role'] if agent['role'] else ''} · {kind_label} · "
             + (f"Runde {row['round']} · " if row["round"] > 1 else "") + f"{stamp} · {used} von "
             f"{row['budget_minutes']} Minuten*", "", "## Kurzfazit", fazit, ""]
    if row["round"] > 1:
        lines += ["## Neu seit der letzten Runde"]
        lines += [f"- {i['text']}" for i in new_items[:30]] or ["- Nichts Neues."]
        lines += [""]
        if state.get("approach"):
            lines += [f"*Ansatz dieser Runde: {state['approach']}*", ""]
    if highlights and row["kind"] in OSINT_KIND:
        lines += ["## Wichtigste Funde"] + [f"- {h}" for h in highlights] + [""]
    for case in cases:
        result = case.get("result") or {}
        lines += [f"## Standardprüfung: {case.get('kind_label', '')} {case.get('target', '')}",
                  case.get("summary") or "", ""]
        facts = result.get("facts") or []
        if facts:
            lines += ["| Angabe | Wert |", "|---|---|"]
            lines += [f"| {str(f.get('label')).replace('|', '/')} | {str(f.get('value'))[:160].replace('|', '/')} |"
                      for f in facts[:16]]
            lines += [""]
        findings = [f for f in result.get("findings") or [] if f.get("severity") != "ok"][:12]
        if findings:
            lines += ["**Befunde**"] + [f"- {f.get('title')} ({f.get('severity')})" for f in findings] + [""]
    if report:
        lines += ["## Tiefenrecherche", f"*Leitfrage: {(deep or {}).get('question', '')}*", ""]
        body = _strip_title(report)
        body = re.sub(r"^##\s+", "### ", body, flags=re.MULTILINE)
        lines += [body, ""]
    elif state.get("deep_error"):
        lines += ["## Tiefenrecherche", f"Nicht gelaufen: {state['deep_error']}", ""]
    work = work_summary(svc, row, state)
    if row["kind"] not in OSINT_KIND:
        req = work["requester"]
        who = f"**Von {req['name']} ({req['role']}):**" if req.get("role") else f"**Von {req['name']}:**"
        lines += ["## Auftrag", who + " " + " ".join(req["text"].split())[:1200], ""]
    if state.get("answer"):
        answer = _strip_title(state["answer"])
        if row["kind"] not in OSINT_KIND:  # Kurzfazit steht schon oben
            answer = re.sub(r"(?ms)^## Kurzfazit\n.*?(?=^## |\Z)", "", answer).strip()
        lines += [answer, ""]
    code_info = _code_info(svc, state, handoff)
    if handoff and code_info:
        html = next((f["path"] for f in code_info["files"] if f["path"].endswith((".html", ".htm"))), "")
        lines += ["## Interaktive Übersicht", f"{handoff['agent']} (Coding-Agent) hat aus den Funden dieser Akte eine "
                  f"interaktive HTML-Übersicht gebaut: **{html}**. Sie liegt in Ægis bei dieser Akte (Vorschau und "
                  "Download) und kommt mit dem Bericht per Telegram.", ""]
    elif code_info and row["kind"] in ("code", "frei", "routine") and "## Dateien\n" not in (state.get("answer") or ""):
        lines += ["## Dateien im Projekt"] + [f"- `{f['path']}` ({max(1, round(f['size'] / 1024))} KB"
                                              + (f", {f['language']}" if f["language"] else "") + ")"
                                              for f in code_info["files"][:40]] + [""]
    handoffs = state.get("handoffs") or []
    if handoffs:
        lines += ["## Zusammenarbeit"]
        lines += [f"- {h['agent']}: {h['what']} – " + {"fertig": "geliefert", "fehler": "nicht geklappt"}.get(
            h.get("status", ""), h.get("status", "")) for h in handoffs]
        lines += [""]
        for h in handoffs:
            lines += [f"### {h['agent']}" + (f" ({h['role']})" if h.get("role") else ""),
                      f"**Auftrag von {h.get('by') or agent['name']}:** " + " ".join(
                          (h.get("instruction") or h["what"]).split())[:900]]
            if h.get("answer"):
                excerpt = re.sub(r"(?m)^#{1,6}\s*", "", h["answer"]).strip()
                lines += ["", f"**Ergebnis von {h['agent']}:**", "", excerpt[:1800] + (" …" if len(excerpt) > 1800 else "")]
            elif h.get("error"):
                lines += ["", f"**Nicht geklappt:** {h['error']}"]
            if h.get("files"):
                lines += ["", "Dateien: " + ", ".join(f"`{f}`" for f in h["files"][:12])]
            lines += [""]
    if work["steps"] and row["kind"] not in OSINT_KIND:
        tools = [w for w in work["steps"] if w["kind"] == "tool"]
        lines += ["## Arbeitsschritte", f"*{len(tools)} Werkzeugaufrufe, davon {sum(1 for w in tools if not w['ok'])} "
                  "mit Fehler.*", ""]
        number = 0
        for w in work["steps"][:80]:
            if w["kind"] == "note":
                lines.append(f"   > {w['text'][:200]}")
                continue
            number += 1
            lines.append(f"{number}. {'✓' if w['ok'] else '✗'} **{w['label']}**" + (f" – {w['detail']}" if w["detail"] else "")
                         + (f" ({w['ms'] / 1000:.1f} s)" if w["ms"] >= 1000 else ""))
        lines += [""]
    if work["tests"]:
        t = work["tests"]
        lines += ["## Tests", f"**{t.get('bestanden', 0)} bestanden, {t.get('fehlgeschlagen', 0)} fehlgeschlagen**"
                  + (" – alles grün." if t.get("ok") else "."), ""]
        lines += [f"- {r['art']}: {r['bestanden']} bestanden, {r['fehlgeschlagen']} fehlgeschlagen ({r['sekunden']} s)"
                  for r in t.get("laeufe", [])] + [""]
    if work["questions"]:
        lines += ["## Rückfragen"] + [f"- {q['question']}" + (f" – **Antwort:** {q['answer']}" if q["answer"] else
                                                                 " – noch offen") for q in work["questions"]] + [""]
    steps = state.get("steps") or []
    if steps:
        lines += ["## Arbeitsweise"]
        lines += [f"- {dt.datetime.fromtimestamp(s['ts']).strftime('%d.%m. %H:%M')} – {s['text']}" for s in steps[-20:]]
        lines += [""]
    if row["kind"] in OSINT_KIND:
        lines += ["---", "*Öffentliche Quellen, protokolliert mit Zweck und Anlass. Befunde sind Hinweise, keine "
                         "Tatsachenfeststellungen – wichtige Punkte bitte an der Quelle prüfen.*"]
    summary = re.sub(r"\*\*|`", "", fazit)[:600]  # Karten und Telegram zeigen das Kurzfazit als reinen Text
    return {"title": title, "subject": subject, "summary": summary, "markdown": "\n".join(lines).strip() + "\n",
            "risk": risk, "data": {"stats": stats, "highlights": highlights, "keys": [i["key"] for i in items],
                                   "new": [i["text"] for i in new_items[:40]], "case_ids": state.get("case_ids", []),
                                   "research_id": state.get("research_id", ""), "approach": state.get("approach", ""),
                                   "question": state.get("question", ""), "deep_error": state.get("deep_error", ""),
                                   "items": items[:80], "files": state.get("files", []),
                                   "conversation_id": state.get("conversation_id", ""), "code": code_info,
                                   "handoffs": handoffs, "hints": state.get("hints", {}), "work": work,
                                   "quick": bool(state.get("quick")), "parent": state.get("parent", "")}}


def _back_to_chat(svc: "TeamService", row: dict, agent: dict, akte: dict, akte_id: str) -> None:
    """Auftrag kam aus einem Chat (Ægis hat abgegeben): Ergebnis als Nachricht des Mitarbeiters dorthin – mit Vorschau,
    wenn er HTML gebaut hat."""
    state = _json(row["state"], {})
    conv_id = state.get("origin_conversation")
    if not conv_id or state.get("parent") or not svc.core.db.one("SELECT 1 FROM conversations WHERE id = ?", (conv_id,)):
        return
    code_info = (akte.get("data") or {}).get("code") or {}
    project = svc.core.db.one("SELECT id, name FROM team_projects WHERE id = ?", (state.get("project_id"),)) \
        if state.get("project_id") else None
    previews = [{"workspace": code_info["workspace"], "path": code_info["preview"], "files": len(code_info["files"]),
                 "project": dict(project) if project else None}] if code_info.get("preview") else []
    meta = {"agent": {"id": agent["id"], "name": agent["name"], "role": agent["role"], "avatar": agent["avatar"]},
            "previews": previews, "akte": {"id": akte_id, "title": akte["title"]}, "team_result": True}
    text = (f"**{agent['name']}:** Fertig – {akte['summary']}\n\n[Zur Akte mit Arbeitsbericht und PDF](#/akten/{akte_id})"
            if row["status"] != "fehler" else f"**{agent['name']}:** Das hat leider nicht geklappt: {row['error']}")
    text = servertext.translate(text, servertext.user_language(svc.core, svc.core.user_by_id(row["user_id"])))
    svc.core.db.x("INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                  (conv_id, "assistant", text, json.dumps(meta, ensure_ascii=False), now()))
    svc.core.db.x("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conv_id))


def work_summary(svc: "TeamService", row: dict, state: dict) -> dict:
    """Wer hat beauftragt, welche Schritte, welche Werkzeuge wie oft, Tests, Fragen, Projekt – für Akte und PDF."""
    core = svc.core
    if state.get("parent"):
        parent = core.db.one("SELECT t.agent_id, a.name, a.role FROM team_tasks t LEFT JOIN team_agents a ON "
                             "a.id = t.agent_id WHERE t.id = ?", (state["parent"],))
        text = row["instruction"].split("\n\nDaten:\n")[0]
        requester = {"kind": "agent", "name": (parent or {}).get("name") or "Kollege", "role": (parent or {}).get("role")
                     or "", "agent_id": (parent or {}).get("agent_id") or "", "text": text}
    elif state.get("auto"):
        requester = {"kind": "auto", "name": "Auto-Modus", "role": "", "agent_id": "",
                     "text": state.get("request") or row["target"]}
    else:
        name = state.get("requested_by") or core.db.val("SELECT name FROM users WHERE id = ?", (row["user_id"],)) or "Auftraggeber"
        requester = {"kind": "user", "name": name, "role": "", "agent_id": "",
                     "text": state.get("request") or row["instruction"] or row["target"]}
    steps = state.get("work_log") or []
    counts: dict[str, int] = {}
    for step in steps:
        if step["kind"] == "tool":
            counts[step["label"]] = counts.get(step["label"], 0) + 1
    questions = [{"question": q["question"], "answer": q["answer"] or ""} for q in core.db.q(
        "SELECT question, answer FROM team_questions WHERE task_id = ? ORDER BY asked_at", (row["id"],))]
    project = core.db.one("SELECT id, name FROM team_projects WHERE id = ?", (state.get("project_id"),)) \
        if state.get("project_id") else None
    return {"requester": requester, "steps": steps, "tool_counts": counts, "tests": state.get("tests") or None,
            "rounds": state.get("rounds") or [], "changes": state.get("changes") or None,
            "questions": questions, "project": dict(project) if project else None,
            "colleagues": [{k: h.get(k) for k in ("agent", "agent_id", "role", "by", "what", "instruction", "status",
                                                  "akte_id", "files", "answer", "error", "steps", "ts", "finished")}
                           for h in state.get("handoffs") or []]}


def _code_info(svc: "TeamService", state: dict, handoff: dict | None) -> dict | None:
    """Dateien aus dem Code-Arbeitsplatz für die Akte: eigener Arbeitsplatz oder der des Kollegen (Übergabe)."""
    from . import code

    workspace = (handoff or {}).get("workspace") or state.get("workspace") or ""
    if not workspace:
        return None
    files = code.listing(svc.core, workspace)
    if not files:
        return None
    by = (handoff or {}).get("agent") or ""
    entry = next((f["path"] for f in files if f["path"].lower() in ("index.html", "index.htm")), "") or \
        next((f["path"] for f in files if f["previewable"]), "")
    return {"workspace": workspace, "files": files[:60], "by": by, "preview": entry}


def _mitschrift(svc: "TeamService", agent: dict, user: dict, row: dict, akte: dict) -> None:
    """Nach jedem Auftrag: Mitschrift im Notizbuch des Mitarbeiters (Auftrag, Anlass, Vorgehen, Ergebnis)."""
    if "team_notiz" not in agent.get("tools", []):
        return
    state = _json(row["state"], {})
    lines = [f"**Auftrag:** {KINDS.get(row['kind'], row['kind'])} – {row['target']}"]
    if row["note"]:
        lines.append(f"**Anlass:** {row['note']}")
    if state.get("hints"):
        lines.append("**Anhaltspunkte:**" + hints_text(state["hints"]).split("–", 1)[-1])
    if state.get("question"):
        lines.append(f"**Leitfrage:** {state['question']}")
    if row["instruction"] and row["kind"] not in OSINT_KIND:
        lines.append(f"**Anweisung:** {' '.join(row['instruction'].split())[:600]}")
    lines += ["", "## Ergebnis", akte["summary"], "", "## Vorgehen"]
    lines += [f"- {dt.datetime.fromtimestamp(s['ts']).strftime('%d.%m. %H:%M')} {s['text']}"
              for s in (state.get("steps") or [])[-25:]]
    if state.get("handoffs"):
        lines += ["", "## Zusammenarbeit"] + [f"- {h['agent']}: {h['what']} ({h.get('status', '')})"
                                              for h in state["handoffs"]]
    lines += ["", f"Akte: {akte['title']}"]
    try:
        kind = servertext.translate(KINDS.get(row["kind"], "Auftrag"), servertext.user_language(svc.core, user))
        svc.add_note(agent, "mitschrift", f"{kind} {row['target']}"[:90],
                     "\n".join(lines), user, {"team_task": row["id"]})
    except Exception:  # noqa: BLE001 – die Mitschrift ist Beiwerk
        log.info("Mitschrift von %s nicht abgelegt", agent["name"])


def _file_into_kb(svc: "TeamService", agent: dict, user: dict, akte: dict) -> None:
    """Die Akte auch in die eigene Datenbank des Mitarbeiters – so weiß er beim nächsten Mal, was er schon fand."""
    kb_id = agent.get("kb_id") or ""
    if not kb_id or svc.core.kb is None or not svc.core.kb.get(kb_id):
        return
    name = re.sub(r"[^\w äöüÄÖÜß.-]+", "", akte["title"]).strip()[:80] or "Akte"
    try:
        svc.core.kb.file_created(kb_id, f"Akte {name} {dt.date.today().isoformat()}.md", "text/markdown",
                                 akte["markdown"].encode(), user["id"], {"team_akte": akte["title"]})
    except Exception:  # noqa: BLE001
        log.info("Akte nicht in die Datenbank von %s gelegt", agent["name"])


# --- Zustellung ------------------------------------------------------------------------------------------------
def telegram_report(svc: "TeamService", akte: dict, agent: dict, task: dict) -> str:
    stats = akte["stats"]
    hours = stats.get("minutes", 0)
    took = f"{hours // 60} Std. {hours % 60} Min." if hours >= 60 else f"{hours} Min." if hours else "unter 1 Min."
    head = f"**{agent['name']}:** Meine Akte zu {akte['subject']} ist fertig."
    if task["round"] > 1:
        head = f"**{agent['name']}:** Meine Akte zu {akte['subject']} ist fertig (Runde {task['round']})."
    facts = [f"{took} gesucht"]
    if stats.get("pages"):
        facts.append(f"{stats['pages']} Seiten gelesen")
    if stats.get("sources"):
        facts.append(f"{stats['sources']} Quellen")
    if task["round"] > 1:
        facts.append(f"{stats.get('new', 0)} neu")
    lines = [head, " · ".join(facts), "", "**Kurzfazit**", akte["summary"]]
    if akte["highlights"]:
        lines += ["", "**Wichtigste Funde**" if task["round"] <= 1 else "**Neu**"]
        lines += [f"• {h[:220]}" for h in akte["highlights"][:5]]
    base = svc.core.base_url()
    code_info = (akte.get("data") or {}).get("code") if isinstance(akte.get("data"), dict) else None
    if code_info and code_info.get("by"):
        lines += ["", f"{code_info['by']} hat dazu eine interaktive HTML-Übersicht gebaut – sie hängt mit an."]
    lines += ["", f"Die vollständige Akte hängt als PDF an und liegt in Ægis: {base}/#/akten/{akte['id']}" if base else
              "Die vollständige Akte hängt als PDF an und liegt in Ægis unter Akten."]
    return "\n".join(lines)


async def deliver(svc: "TeamService", task_id: str, akte_id: str) -> None:
    core = svc.core
    task = svc.task(task_id)
    user = core.user_by_id(task_and_user(task, core))
    if not user:
        return
    row = core.db.one("SELECT * FROM team_akten WHERE id = ?", (akte_id,))
    akte = svc.akte_out(row)
    akte["data"] = _json(row["data"], {})
    agent = svc.agent(task["agent_id"])
    quiet = task["round"] > 1 and not row["new_count"] and agent["settings"].get("quiet_rounds", True)
    if not quiet:
        core.notify(user["id"], f"{agent['name']}: Akte „{akte['title']}“ ist fertig", link=f"#/akten/{akte_id}",
                    push=False, title=agent["name"])
    bot = core.telegram
    wants = task["channel"] == "telegram" or agent["settings"].get("telegram_reports")
    if quiet or not wants or bot is None or not getattr(bot, "running", False) or not user.get("telegram_chat_id"):
        return
    chat_id = user["telegram_chat_id"]
    if task.get("auto"):  # Auto-Modus: kurze Meldung je Runde statt Bericht und PDF
        tests = akte["data"].get("work", {}).get("tests") or {}
        line = (f"Tests: {tests.get('bestanden', 0)} grün, {tests.get('fehlgeschlagen', 0)} rot.\n" if tests else "")
        await bot.send_text(chat_id, f"**{agent['name']}:** {task['target']} ist fertig. {akte['summary'][:500]}\n{line}"
                                     f"Bericht: {core.base_url()}/#/akten/{akte_id}")
        return
    await bot.send_text(chat_id, telegram_report(svc, akte, agent, task))
    if row["pdf"]:
        name = re.sub(r"[^\w äöüÄÖÜß.-]+", "", akte["title"]).strip()[:80] or "Akte"
        await bot.send_document(chat_id, f"Akte {name}.pdf", bytes(row["pdf"]), "application/pdf")
    code_info = akte["data"].get("code") or {}
    if code_info.get("preview") and code_info.get("by"):
        from . import code

        try:
            data, _ = code.read(core, code_info["workspace"], code_info["preview"])
            name = re.sub(r"[^\w äöüÄÖÜß.-]+", "", akte["subject"]).strip()[:60] or "Akte"
            await bot.send_document(chat_id, f"Übersicht {name}.html", data, "text/html")
        except code.CodeError:
            pass
    if task["kind"] in OSINT_KIND and not task["watch_id"] and _json(
            core.db.val("SELECT state FROM team_tasks WHERE id = ?", (task_id,)), {}).get("watch_requested"):
        try:
            watch = svc.create_watch(user, task_id=task_id, channel=task["channel"])
            await bot.send_text(chat_id, f"{agent['name']}: Wie gewünscht behalte ich {watch['target']} im Blick und "
                                         "melde mich, wenn ich etwas Neues finde.", False)
        except TeamError as exc:
            log.info("Beobachtung zu %s: %s", task_id, exc)
    elif task["kind"] in OSINT_KIND and not task["watch_id"]:
        what = {"person": "die Person", "firma": "die Firma", "domain": "die Domain", "ip": "die IP-Adresse"}
        await bot.send_text(chat_id, f"{agent['name']}: Soll ich {akte['subject']} im Blick behalten? Dann schaue ich in sinnvollen "
                                     "Abständen (nach 1, 3, 7 und 14 Tagen, danach monatlich) nach Neuem, probiere "
                                     f"jedes Mal einen neuen Ansatz und melde mich nur, wenn ich etwas finde. "
                                     f"Antworte einfach mit „Ja“ oder „Nein“.", False)
        svc.set_pending(user["id"], "watch", {"task_id": task_id, "agent_id": agent["id"],
                                              "subject": akte["subject"], "what": what.get(task["kind"], "")})


def task_and_user(task: dict, core) -> int:
    row = core.db.one("SELECT user_id FROM team_tasks WHERE id = ?", (task["id"],))
    return row["user_id"] if row else 0
