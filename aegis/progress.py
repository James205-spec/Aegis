"""Was läuft gerade? Ein Register für alle Hintergrundvorgänge – damit man per Telegram (/status, „Wie weit ist das
Training?“) und im Chat jederzeit den Stand abfragen kann: Trainings in Prozent, Tiefenrecherchen, Aufträge des
KI-Teams, OSINT-Prüfungen, Modell-Downloads …

Neue Funktionen melden sich hier mit ``register(key, label, fn)`` an; ``fn(core, user)`` liefert eine Liste von
Einträgen ``{"titel", "prozent" (oder None), "stand", "link"}``. So bleibt die Abfrage vollständig, egal wie viel
noch dazukommt.
"""
from __future__ import annotations

import logging
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from .db import now

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.progress")

Provider = Callable[["Core", dict], list[dict]]


@dataclass
class Source:
    key: str
    label: str
    fn: Provider
    keywords: tuple[str, ...] = ()


SOURCES: dict[str, Source] = {}


def register(key: str, label: str, fn: Provider, keywords: tuple[str, ...] = ()) -> None:
    SOURCES[key] = Source(key, label, fn, keywords)


def collect(core: "Core", user: dict, only: str = "") -> list[dict]:
    """Alle laufenden Vorgänge, gruppiert nach Quelle. ``only``: Schlüssel oder Stichwort („training“)."""
    want = (only or "").lower().strip()
    groups = []
    for source in SOURCES.values():
        if want and want != source.key and not any(want in k or k in want for k in source.keywords) \
                and want not in source.label.lower():
            continue
        try:
            items = source.fn(core, user) or []
        except Exception:  # noqa: BLE001 – eine kaputte Quelle darf die Übersicht nicht verhindern
            log.exception("Fortschritt %s", source.key)
            items = []
        groups.append({"key": source.key, "label": source.label, "items": items})
    return groups


def bar(percent: float | None, width: int = 10) -> str:
    if percent is None:
        return ""
    filled = max(0, min(width, round(width * percent / 100)))
    return "▓" * filled + "░" * (width - filled)


def as_text(groups: list[dict], header: str = "Ægis: Was gerade läuft") -> str:
    lines = [header]
    empty = True
    for group in groups:
        if not group["items"]:
            continue
        empty = False
        lines += ["", f"**{group['label']}**"]
        for item in group["items"][:8]:
            pct = item.get("prozent")
            line = f"• {item['titel']}"
            if pct is not None:
                line += f" – {bar(pct)} {round(pct)} %"
            if item.get("stand"):
                line += f"\n  {item['stand']}"
            lines.append(line)
    if empty:
        lines += ["", "Gerade läuft nichts im Hintergrund."]
    return "\n".join(lines)


# --- Eingebaute Quellen ------------------------------------------------------------------------------------------------
def _team(core: "Core", user: dict) -> list[dict]:
    from .team.service import team

    out = []
    for task in team(core).list_tasks(user, active=True, limit=20):
        agent = core.db.val("SELECT name FROM team_agents WHERE id = ?", (task["agent_id"],)) or "?"
        research = task.get("research") or {}
        stand = task["phase_label"] or task["status_label"]
        if research:
            counts = research.get("counts") or {}
            stand += f" · {counts.get('pages', 0)} Seiten, {counts.get('sources', 0)} Quellen"
            if research.get("current"):
                stand += f" · gerade: {str(research['current'])[:80]}"
        if task["status"] == "laeuft":
            stand += (f" · {round(task['used_minutes'])} von {task['budget_minutes']} Min." if task["budget_minutes"]
                      else f" · seit {round(task['used_minutes'])} Min. dabei")
        out.append({"titel": f"{agent}: {task['kind_label']} {task['target']}",
                    "prozent": task["progress"] if task["status"] == "laeuft" else None, "stand": stand,
                    "link": f"#/team"})
    return out


def _research(core: "Core", user: dict) -> list[dict]:
    from .localai.research import research

    out = []
    for item in research(core).list(user, limit=20):
        if item.get("status") not in ("wartet", "laeuft"):
            continue
        if core.db.val("SELECT 1 FROM team_tasks WHERE status = 'laeuft' AND state LIKE ?",
                       (f'%"research_id": "{item["id"]}"%',)):
            continue  # gehört zu einem Team-Auftrag – steht dort schon
        counts = item.get("counts") or {}
        out.append({"titel": f"Tiefenrecherche {item.get('case_target') or item.get('question', '')[:60]}",
                    "prozent": item.get("progress"), "stand": f"{item.get('status_label', item['status'])} · "
                                                              f"{counts.get('pages', 0)} Seiten gelesen",
                    "link": "#/recherche/tief"})
    return out


def _training(core: "Core", user: dict) -> list[dict]:
    ft = core.finetune
    if ft is None:
        return []
    out = []
    autopilot = getattr(ft, "autopilot", None)
    for run in (autopilot.runs(user) if autopilot else []):  # Autopilot (seit 0.55): Stufe, laufendes Training, letzte Entscheidung
        if run["status"] != "laeuft":
            continue
        bits = [f"Stufe {run['stage_label']}"]
        active = next((j for j in run["jobs"] if j["status"] in ("laeuft", "wartet")), None)
        if active:
            bits.append(f"{active['name']} {active['percent']:.0f} %".replace(".", ","))
        best = next((j for j in run["jobs"] if j["best"] and j["score"] is not None), None)
        if best:
            bits.append(f"bisher bestes {best['score']:.0f} Punkte")
        decided = [e["text"] for e in run["log"] if e["kind"] in ("entscheidung", "ergebnis", "verworfen")]
        if decided:
            bits.append(decided[-1][:140])
        out.append({"titel": f"Autopilot {run['name']}", "prozent": float(run["percent"]), "stand": " · ".join(bits),
                    "link": f"#/feintuning/autopilot/{run['id']}", "art": "autopilot"})
    for job in ft.jobs(user):
        if job.get("rebuilding"):  # finished, but its model file is being built again (T14)
            out.append({"titel": f"Modell {job['name']} neu komprimieren", "prozent": None,
                        "stand": job.get("phase_label") or "läuft", "link": f"#/feintuning/training/{job['id']}"})
            continue
        if job["status"] not in ("wartet", "laeuft"):
            continue
        prog = job.get("progress") or {}
        iters = prog.get("iters") or (job.get("params") or {}).get("iters") or 0
        done = prog.get("iteration") or 0
        pct = round(100 * done / iters, 1) if iters and job["status"] == "laeuft" else None
        bits = [job.get("phase_label") or job.get("status_label") or job["status"]]
        if job.get("phase") == "download" and prog.get("download"):
            from .finetune.service import download_percent, download_text

            pct = download_percent(prog["download"])  # Prozent des Downloads, nicht der Trainingsschritte
            bits = [download_text(prog["download"])]
            if job.get("device_name"):
                bits.append(f"auf {job['device_name']}")
            out.append({"titel": f"Training {job['name']}", "prozent": pct, "stand": " · ".join(bits),
                        "link": "#/feintuning"})
            continue
        if job.get("phase") == "selbstpruefung" and prog.get("selfplay"):  # Präferenztraining: eigene Antworten
            sp = prog["selfplay"]
            bits.append(f"{sp.get('asked', 0)} von {sp.get('total', 0)} eigenen Antworten geprüft, "
                        f"{sp.get('wrong', 0)} daneben")
        elif (job.get("params") or {}).get("merge"):  # several trainings become one (roadmap T13): no training steps
            from .finetune.zusammenfuehren import step_text

            step = prog.get("merging") or [0, 0]
            pct = round(100 * step[0] / step[1], 1) if step[1] and job.get("phase") == "zusammenfuehren" else None
            bits += [step_text(prog)] if pct is not None else []
        elif iters:
            bits.append(f"Schritt {done} von {iters}")
        if prog.get("val_loss") is not None:
            bits.append(f"Val-Loss {prog['val_loss']:.3f}" if isinstance(prog["val_loss"], (int, float))
                        else f"Val-Loss {prog['val_loss']}")
        if job["status"] == "laeuft" and prog.get("tokens_per_sec"):
            bits.append(f"{int(prog['tokens_per_sec']):,} Tokens/s".replace(",", "."))
        if job["status"] == "laeuft" and prog.get("technik"):  # Profi-Technik des PC-Trainings (seit 0.54)
            from .finetune.service import technik_short

            short = technik_short(prog["technik"])
            if short:
                bits.append(short)
        if job.get("device_name"):
            bits.append(f"auf {job['device_name']}")
        if job["status"] == "wartet" and job.get("waiting"):
            bits.append(str(job["waiting"])[:120])
        out.append({"titel": f"Training {job['name']}", "prozent": pct, "stand": " · ".join(bits),
                    "link": "#/feintuning"})
    return out


def _osint(core: "Core", user: dict) -> list[dict]:
    where = "" if user.get("role") == "admin" else " AND user_id = ?"
    args: tuple[Any, ...] = () if user.get("role") == "admin" else (user["id"],)
    rows = core.db.q("SELECT id, kind, target, created_at FROM osint_cases WHERE status = 'laeuft'" + where
                     + " ORDER BY created_at DESC LIMIT 10", args)
    return [{"titel": f"OSINT-Prüfung {r['target']}", "prozent": None,
             "stand": f"läuft seit {max(1, round((now() - r['created_at']) / 60))} Min.", "link": f"#/recherche/{r['id']}"}
            for r in rows]


def _downloads(core: "Core", user: dict) -> list[dict]:
    from .localai.service import local_ai

    out = []
    for item in local_ai(core).download_list():
        if item.get("status") != "laedt":
            continue
        total, completed = item.get("total") or 0, item.get("completed") or 0
        out.append({"titel": f"Download {item.get('model')}" + (f" auf {item['node_name']}" if item.get("node_name") else ""),
                    "prozent": round(100 * completed / total, 1) if total else None,
                    "stand": f"{completed / 1e9:.1f} von {total / 1e9:.1f} GB" if total else item.get("phase", ""),
                    "link": "#/labor"})
    return out


def _projects(core: "Core", user: dict) -> list[dict]:
    """Projekte im Auto-Modus, laufende Projektaufgaben, offene Fragen und Testserver."""
    from .team import live, projects, questions

    out = []
    for row in projects.list_rows(core, user):
        state = projects._json(row["state"], {})  # noqa: SLF001
        running = projects.active_task(core, row["id"])
        open_q = len(questions.open_for(core, project_id=row["id"]))
        if not (row["auto"] or running or open_q or live.running(row["id"]) or state.get("paused")):
            continue
        parts = []
        if running:
            parts.append("Kai arbeitet" + (" (Auto-Runde)" if '"auto": true' in (running["state"] or "") else ""))
        if row["auto"]:
            parts.append(f"Auto-Modus, {state.get('rounds', 0)} Runden")
        if state.get("paused"):
            parts.append(f"pausiert: {state['paused']}")
        tests = state.get("last_tests")
        if tests:
            parts.append(f"Tests {tests.get('bestanden', 0)}/{tests.get('bestanden', 0) + tests.get('fehlgeschlagen', 0)} grün")
        if open_q:
            parts.append(f"{open_q} offene Fragen" if open_q > 1 else "1 offene Frage")
        if live.running(row["id"]):
            parts.append("Localhost läuft")
        percent = None
        if running and running["started_at"]:
            if running["budget_minutes"]:
                percent = min(99, round(100 * (time.time() - running["started_at"]) / 60 / running["budget_minutes"]))
            else:  # Programmieren ohne Zeitbudget: Fortschritt aus den Runden
                percent = int(json.loads(running["state"] or "{}").get("progress") or 5)
        out.append({"titel": f"Projekt {row['name']}", "prozent": percent, "stand": " · ".join(parts),
                    "link": f"#/projekte/{row['id']}"})
    return out


def _anfragen(core: "Core", user: dict) -> list[dict]:
    from . import anfragen  # Telegram-Nachrichten, an denen Ægis gerade arbeitet (auf Mac/PC: vom Pi geholt)

    return anfragen.progress_items(core, user)


register("anfragen", "Anfragen über Telegram", _anfragen, ("telegram", "anfrage", "nachricht", "chat"))
register("team", "KI-Team", _team, ("team", "auftrag", "agent", "mitarbeiter", "vera", "kai", "recherche"))
register("projekte", "Projekte", _projects, ("projekt", "app", "auto", "localhost", "kai", "programm"))
register("training", "Feintuning", _training, ("training", "feintuning", "trainier", "lora", "modell"))
register("research", "Tiefenrecherchen", _research, ("recherche", "tiefenrecherche", "suche"))
register("osint", "OSINT-Prüfungen", _osint, ("osint", "prüfung", "recherche"))
register("downloads", "Modell-Downloads", _downloads, ("download", "modell", "lädt"))


def _knowledge(core: "Core", user: dict) -> list[dict]:
    """Dokumente, die gerade ins Firmenwissen eingelesen werden (Texterkennung, Abschnitte, Bedeutungssuche)."""
    if core.kb is None:
        return []
    out = []
    for kb in core.kb.list_for(user):
        pending, total = kb.get("pending") or 0, kb.get("documents") or 0
        if not pending:
            continue
        out.append({"titel": f"Wissen: {kb['name']}", "prozent": round(100 * (total - pending) / total) if total else None,
                    "stand": (f"{pending} von {total} Dokumenten werden eingelesen" if total != 1
                              else "1 Dokument wird eingelesen"),
                    "link": f"#/wissen/{kb['id']}"})
    return out


register("wissen", "Wissen einlesen", _knowledge, ("wissen", "dokument", "einlesen", "upload", "datenbank"))


def _mail(core: "Core", user: dict) -> list[dict]:
    from .mail.abruf import progress_items  # E-Mails vom Mac/PC abrufen und einordnen (aegis/mail)

    return progress_items(core, user)


def _recordings(core: "Core", user: dict) -> list[dict]:
    from .plaud import abruf

    return abruf.progress_items(core, user)


register("aufnahmen", "Aufnahmen", _recordings, ("aufnahme", "plaud", "mitschrift", "rekorder"))
register("mail", "E-Mails", _mail, ("mail", "e-mail", "rechnung", "postfach"))


def _zugriff(core: "Core", user: dict) -> list[dict]:
    from .zugriff.service import progress_items  # Desktop-Zugriff: Anfragen, die auf „Erlauben“ warten oder laufen

    return progress_items(core, user)


register("zugriff", "Desktop-Zugriff", _zugriff, ("zugriff", "desktop", "bildschirm", "mac", "pc"))


def _ueberschreibung(core: "Core", user: dict) -> list[dict]:
    from .ueberschreibung import progress_items  # Sicherheitsregeln gerade aufgehoben – bis wann

    return progress_items(core, user)


register("ueberschreibung", "Sicherheits-Überschreibung", _ueberschreibung,
         ("sicherheit", "ueberschreibung", "überschreibung", "regeln"))


def _angleichen(core: "Core", user: dict) -> list[dict]:
    """Trainings, die dieses Gerät gerade von einem anderen Gerät übernimmt (Modelle angleichen, seit 0.61.0)."""
    finetune = getattr(core, "finetune", None)
    if finetune is None:
        return []
    out = []
    for item in finetune.training_status():
        if item["here"] or item["status"] != "laeuft":
            continue
        out.append({"titel": f"Training übernehmen: {item['model']}", "prozent": item.get("progress"),
                    "stand": f"{item['dataset'] or item['name']} – trainiert auf {item['trained_on']}, kommt "
                             f"{'vom Pi ' if item.get('on_pi') else ''}auf dieses Gerät", "link": "#/lokal"})
    for item in finetune.training_status():  # seit 0.68.0: das Trainingspaket wandert gerade auf den Pi
        if item.get("upload") == "laeuft":
            out.append({"titel": f"Training ablegen: {item['model']}", "prozent": item.get("upload_progress"),
                        "stand": f"{item['dataset'] or item['name']} – wird auf den Pi gelegt, damit jedes Gerät es "
                                 "holen kann", "link": "#/lokal"})
    return out


register("angleichen", "Modelle angleichen", _angleichen, ("angleich", "gleich", "geräte", "übernehm"))


def _backup(core: "Core", user: dict) -> list[dict]:
    from .sicherung import progress_items

    return progress_items(core, user)


def _arena(core: "Core", user: dict) -> list[dict]:
    from .finetune.arena import running  # blind A/B arena (roadmap T2): two models answering or waiting for a pick

    return running(core, user)


def _voice(core: "Core", user: dict) -> list[dict]:
    from .stimme_lokal import progress_items

    return progress_items(core, user)


register("stimme", "Lokale Stimme", _voice, ("stimme", "vorlesen", "piper"))
register("sicherung", "Sicherung", _backup, ("sicherung", "backup", "festplatte"))
register("arena", "Modell-Arena", _arena, ("arena", "blindtest", "vergleich"))


def _modeltests(core: "Core", user: dict) -> list[dict]:
    from .finetune.modeltests import running  # fixed question sets for local models (roadmap T4)

    return running(core, user)


register("modelltests", "Modelltests", _modeltests, ("modelltest", "werkzeug-test", "test"))


def _judge(core: "Core", user: dict) -> list[dict]:
    from .finetune.judge import running  # a local model grading the answers of a training (roadmap T12)

    return running(core, user)


register("pruefer", "Prüfer", _judge, ("prüfer", "pruefer", "bewertung"))


def _datasets(core: "Core", user: dict) -> list[dict]:
    from .finetune.synthetic import running  # datasets being written: teacher model (roadmap T6), web, Hugging Face

    return running(core, user)


register("datensaetze", "Datensätze", _datasets, ("datensatz", "beispiele", "lehrer"))
