"""Feintuning im Chat: Hardware prüfen, Datensätze bauen, Training starten, Modelle bereitstellen und löschen.

Wie die Oberfläche (``aegis/finetune``). Langwierige oder endgültige Schritte – Training starten (lädt mehrere GB und
belegt den Mac für Minuten bis Stunden), Werkzeuge installieren/entfernen, Löschen – laufen über die Rückfrage aus
``control._confirm``: Erst wenn der Nutzer in einer späteren Nachricht zustimmt, führt Ægis sie aus.
"""
from __future__ import annotations

import datetime as _dt
import json
import random
import re
import time

from ..finetune import FinetuneError
from ..finetune import catalog
from ..finetune.nacht import report_text
from ..finetune.presets import PRESETS as _PRESET_KEYS
from ..finetune.service import PRESETS
from ..finetune.versions import VersionError
from ..finetune.versions import summary as version_summary
from .control import _CONFIRM, _confirm
from .tools import _STR, Tool, ToolContext, _obj

_LIST = {"type": "array", "items": {"type": "string"}}


def _allowed(ctx: ToolContext) -> bool:
    return ctx.core.finetune is not None and ctx.core.finetune.allowed(ctx.user)


def _link(path: str) -> str:
    return f"#/feintuning{path}"


def _minutes(seconds: int) -> str:
    if seconds < 90:
        return "etwa 1 Minute"
    if seconds < 3600:
        return f"etwa {round(seconds / 60)} Minuten"
    return f"etwa {seconds / 3600:.1f} Stunden".replace(".", ",")


def _start_time(text: str | None) -> float | None:
    """„23:00“ (nächstes Mal), „2026-11-14 23:00“ oder ISO → Zeitstempel."""
    text = (text or "").strip()
    if not text or text in ("sofort", "jetzt"):
        return None
    match = re.fullmatch(r"(\d{1,2})[:.](\d{2})(?:\s*Uhr)?", text)
    if match:
        current = _dt.datetime.now()
        start = current.replace(hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0)
        if start <= current:
            start += _dt.timedelta(days=1)
        return start.timestamp()
    try:
        return _dt.datetime.fromisoformat(text.replace(" ", "T")).timestamp()
    except ValueError:
        raise FinetuneError(f"Startzeit nicht verstanden: {text} (z. B. „23:00“ oder „2026-11-14 23:00“).") from None


def _job_brief(job: dict) -> dict:
    progress = job["progress"]
    out = {"id": job["id"], "name": job["name"], "status": job["status_label"], "basismodell": job["base_label"],
           "methode": job.get("method_label", "LoRA"),
           "datensatz": job["dataset_name"], "modellname": job["model_name"], "link": _link(f"/training/{job['id']}")}
    if job.get("device_name") or job.get("target_name"):
        out["rechner"] = job.get("device_name") or job.get("target_name")
    if job["status"] == "laeuft":
        out.update(schritt=job["phase_label"], fortschritt=f"{progress.get('iteration', 0)}/{progress.get('iters', 0)}",
                   loss=progress.get("loss"), rest=_minutes(progress.get("eta") or 0) if progress.get("eta") else "")
        if progress.get("merging") and job["phase"] == "zusammenfuehren":
            from ..finetune.zusammenfuehren import step_text

            out["fortschritt"] = step_text(progress)
        if job.get("checkpoint"):  # seit 0.64: ab hier lässt es sich fortsetzen bzw. fertigstellen
            out["zwischenstand_bei_schritt"] = job["checkpoint"]
        if job.get("finish_mode") == "beenden":
            out["wird_beendet"] = "Auf Wunsch: hört nach dem laufenden Schritt auf, danach verschmelzen und bereitstellen."
        if (job.get("silent") or 0) > 300:
            out["keine_rueckmeldung_seit"] = _minutes(job["silent"])
        if progress.get("tokens_per_sec"):
            out["tempo"] = f"{int(progress['tokens_per_sec'])} Tokens/s"
        if progress.get("technik"):  # Profi-Technik des PC-Trainings (seit 0.54)
            from ..finetune.service import technik_short

            out["technik"] = technik_short(progress["technik"])
        if job.get("phase") == "download" and progress.get("download"):
            from ..finetune.service import download_text

            out["download"] = download_text(progress["download"])  # Größe, Tempo, Restzeit – nicht der Datensatz
    if job["status"] == "wartet":
        out["hinweis"] = job.get("waiting") or "Startet, sobald ein passender Rechner frei ist (Mac mit geöffnetem Ægis " \
                                               "oder Ægis KI-Rechner mit eingerichteten Trainingswerkzeugen)."
    if job["status"] == "fertig":
        result = job["result"]
        out["bereitgestellt"] = bool(result.get("deployed"))
        if result.get("deploy_error"):
            out["bereitstellen_fehler"] = result["deploy_error"]
        if result.get("deployed"):
            out["im_chat_waehlen"] = f"ollama:{job['model_name']}"
        if job.get("copies"):  # dasselbe Modell auch auf den anderen Rechnern (Mac ↔ PC)
            out["auch_auf"] = [{"rechner": c["name"], "stand": {"ok": "bereit", "laeuft": "wird übertragen",
                                                                "fehler": "fehlgeschlagen"}.get(c["status"], c["status"]),
                                **({"fehler": c["error"]} if c["error"] else {})} for c in job["copies"]]
        if result.get("eval"):
            ev = result["eval"]
            out["bewertung"] = {"vorher": ev["before"], "nachher": ev["after"], "differenz": ev["delta"],
                                "fazit": ev.get("verdict", ""),
                                "gemessen_an": "Testfragen" if result.get("eval_on") == "test" else "Prüfbeispielen"}
        if result.get("technik"):
            from ..finetune.service import technik_short

            out["technik"] = technik_short(result["technik"])
        merged = result.get("merge") or {}
        if merged:  # made of several trainings (roadmap T13)
            out["zusammengefuehrt"] = {"verfahren": merged["label"], "aus": [
                {"training": s["name"], "anteil_prozent": round(100 * s["weight"]), "punkte_allein": s["score"],
                 "punkte_zusammengefuehrt": s.get("merged_score")} for s in merged["sources"]]}
        if result.get("stopped_early"):
            out["frueh_gestoppt"] = True
        if result.get("best_iteration"):
            out["bester_stand_bei_schritt"] = result["best_iteration"]
        tools = result.get("tool_eval") or {}
        if tools.get("count"):  # Werkzeug-Bewertung (seit 0.45)
            out["werkzeuge"] = {"vorher": tools["before"], "nachher": tools["after"],
                                "richtig": f"{tools['right_after']} von {tools['count']}", "fazit": tools["verdict"],
                                "faelle": [{"frage": r["prompt"][:120], "erwartet": r["expected"],
                                            "nachher": r["after"], "bewertung": r["note_after"]}
                                           for r in tools["rows"][:6]]}
        clicks = result.get("klick_eval") or {}
        if clicks.get("count"):  # click model (roadmap T16)
            out["klicks"] = {"vorher_prozent": clicks["before"], "nachher_prozent": clicks["after"],
                             "bildschirme": clicks["count"], "ohne_erlaubtes_ziel": clicks["traps"],
                             "davon_trotzdem_geklickt": clicks["traps_clicked"]}
        bench = result.get("tool_bench") or {}
        if bench.get("count"):  # fixed tool-calling benchmark (roadmap T4)
            out["werkzeug_test"] = {"vorher": bench["before"], "nachher": bench["after"], "fazit": bench["verdict"]}
        graded = (job.get("judge") or {}).get("result") or {}
        if graded.get("count"):  # a local model as judge (roadmap T12) – no texts, the dataset may be sensitive
            out["pruefer"] = {"modell": job["judge"]["label"], "vorher": graded["before"], "nachher": graded["after"],
                              "fazit": graded["verdict"], "zuverlaessig": graded["control"]["ok"]}
        probe = result.get("probe") or {}
        if probe:  # Probelauf nach dem Bereitstellen (seit 0.45)
            out["probelauf"] = {"stand": probe.get("status"), "hinweis": probe.get("note", ""),
                                "frage": probe.get("question", ""), "antwort": (probe.get("answer") or "")[:240]}
            if probe.get("tools"):
                out["probelauf"]["werkzeuge"] = {"stand": probe["tools"].get("status"),
                                                 "hinweis": probe["tools"].get("note", "")}
        if result.get("deploy_fallback"):
            out["bereitstellung_hinweis"] = result["deploy_fallback"]
        if job.get("gguf_text"):  # model file built by Ægis itself (roadmap T14)
            out["modelldatei"] = job["gguf_text"]
        if job.get("rebuilding"):
            out["wird_neu_komprimiert"] = job["phase_label"] or "läuft"
        elif result.get("rebuild_error"):
            out["komprimieren_fehler"] = result["rebuild_error"]
        advice = job.get("advice") or {}
        if advice.get("tips"):  # Trainingsberatung: nächster sinnvoller Schritt (umsetzen mit action „tipp“)
            out["beratung"] = {"fazit": advice["headline"],
                               "tipps": [{"tipp": t["key"], "titel": t["title"], "text": t["text"],
                                          **({"umsetzen": t["button"]} if t.get("action") and
                                             t["action"].get("kind") != "link" else {})} for t in advice["tips"]]}
    if job["status"] in ("unterbrochen", "abgebrochen", "fehler") and job.get("has_checkpoint"):
        out["zwischenstand"] = (f"bei Schritt {job['checkpoint']}" if job.get("checkpoint") else "vorhanden") + \
            " – „neu_starten“ setzt dort fort, „beenden“ stellt daraus fertig (verschmelzen und bereitstellen)."
    restarts = progress.get("restarts") or []
    if restarts:
        out["neu_angesetzt"] = [{"bei_schritt": r.get("iteration"), "ab_schritt": r.get("from"), "grund": r.get("reason")}
                                for r in restarts[-3:]]
    if progress.get("resumed"):
        out["fortgesetzt"] = {"ab_schritt": progress["resumed"].get("iteration"),
                              "genau": bool(progress["resumed"].get("exact"))}  # Optimierer, Lernrate, Datenposition
    if job["status"] == "fertig" and job["result"].get("finished_by_user"):
        out["vorzeitig_beendet"] = f"bei Schritt {job['result'].get('finished_at_iteration') or '?'} von " \
                                   f"{job['result'].get('iters') or progress.get('iters')}"
    if job.get("trained_with") and len(job["trained_with"]) > 1:
        out["trainingsdaten"] = [f"{t['dataset']} ({t['examples']} Beispiele)" for t in job["trained_with"]]
    if job["error"]:
        out["fehler"] = job["error"]
    return out


async def finetune_overview(ctx: ToolContext) -> dict:
    ft = ctx.core.finetune
    meta = await ft.meta(ctx.user)
    hw, cap = meta["hardware"], meta["capability"]
    plan_hw = meta["plan_hardware"] or hw
    models = [{"key": m["key"], "name": m["label"], "passt": m["fit"]["text"], "deutsch": m["german"],
               "trainings_tokens_pro_sekunde": m["fit"]["tokens_per_sec"], "empfohlen": m["recommended"],
               "heruntergeladen": (m["installed"] or {}).get("text", "nein")}
              for m in meta["models"]]
    return {
        "dieser_rechner": {"chip": hw.get("chip"), "arbeitsspeicher_gb": hw.get("ram_gb"),
                           "kann_feintunen": cap["can_train"], "grund": cap["reason"]},
        "berechnet_fuer": meta["plan_on"] if meta["plan_on"] not in ("", "hier") else "diesen Rechner",
        "rechner_mit_training": [{"name": d["name"], "art": "Ægis KI-Rechner (NVIDIA)" if d.get("remote") else "Mac",
                                  "online": d["online"], "werkzeuge": d["tools"], "trainiert_gerade": bool(d.get("busy")
                                                                                                         or d.get("running"))}
                                 for d in meta["devices"] if d["can_train"]],
        "parallel": "Mac und KI-Rechner trainieren gleichzeitig je ein Training – mehrere wartende Trainings verteilen "
                    "sich von selbst. Ein einzelnes Training lässt sich nicht auf mehrere Rechner aufteilen.",
        "werkzeuge_bereit": bool(meta["tools"].get("ready")),
        "basismodelle": models,
        "fertige_datensaetze": [{"key": p["key"], "name": p["name"]} for p in ft.preset_list()],
        "empfehlung": meta["recommended"],
        # Seit 0.54: damit die KI nicht behauptet, andere Programme trainierten grundsätzlich besser
        "technik": "Ægis trainiert seit 0.54 mit der Technik von Unsloth, Axolotl und LLaMA-Factory: alle 7 linearen "
                   "Module in allen Schichten (Mac und PC), auf dem PC zusätzlich Packing ohne Übersprechen, "
                   "gestückelte Verlustberechnung (spart mehrere GB), Mittel über alle gelernten Tokens beim Sammeln, "
                   "Endmarken-Prüfung, NEFTune und LoRA+ (Expertenmodus) – mit Selbstprüfung beim Start. Modelle bis 32B "
                   "passen auf 16 GB Grafikspeicher, weil eingefrorene Schichten im Arbeitsspeicher warten. "
                   "Präferenztraining (DPO, ORPO, SimPO, KTO) und Belohnungstraining mit prüfbaren Aufgaben (GRPO, Modelle bis 4B) gibt es auch. Noch nicht: eigene Triton-Kernel wie Unsloth (pro Token "
                   "etwas schneller), Multi-GPU.",
        "hinweis": "Schätzungen für 4-Bit-QLoRA. Feintuning lernt Stil, Haltung und Antwortmuster zuverlässig; "
                   "Fakten merkt sich ein kleines Modell nur teilweise – für exakte Regeln zusätzlich die "
                   "Wissensdatenbank nutzen." + ("" if plan_hw.get("apple_silicon") else
                                                  " Hier ist noch kein Mac mit Apple Silicon bekannt."),
        "datensaetze": [{"id": d["id"], "name": d["name"], "art": d["kind_label"], "beispiele": d["approved"]}
                        for d in meta["datasets"]],
        "trainings": [_job_brief(j) for j in meta["jobs"][:8]],
        "link": _link(""),
    }


async def finetune_dataset(ctx: ToolContext, action: str = "zeigen", dataset: str = "", name: str = "",
                           kind: str = "richtlinien", knowledge_bases: list[str] | None = None, text: str = "",
                           character: dict | None = None, teacher: str = "", sensitive: bool | None = None,
                           examples: list[dict] | None = None, replace: bool = False,
                           umformulierungen: int = 2, abgrenzung: int = 8, zustaendig: str = "", anzahl: int = 5,
                           dateiname: str = "", arten: list[str] | None = None, methoden: list[str] | None = None,
                           version: str | int = "", vergleich_mit: str | int = "",
                           whatsapp_kontakte: list[str] | None = None, gespraeche: list[str] | None = None,
                           vorlage: str = "", assistent: str = "", umfang: str = "", adressen: list[str] | str | None = None,
                           bereich: str = "seiten", max_seiten: int = 20, suche: str = "",
                           hf_datensatz: str = "", nur_deutsch: bool = True, ab_zeile: int = 0,
                           hf_teil: str = "", zuordnung: dict | str | None = None, nur_zugeordnet: bool = False,
                           filter: str = "", gedanken_behalten: bool = False, laenge: int = 0,
                           als_testfragen: bool = False, spalten: dict | None = None,
                           bestaetigung: bool | None = None) -> dict:
    ft = ctx.core.finetune
    config, _sep, split = (hf_teil or "").partition("/")
    if isinstance(zuordnung, str) and zuordnung.strip().startswith("{"):
        try:
            zuordnung = json.loads(zuordnung)
        except ValueError:
            return {"fehler": "zuordnung ist kein gültiges JSON."}
    options = {"zuordnung": zuordnung, "nur_zugeordnet": nur_zugeordnet, "filter": filter,
               "gedanken": gedanken_behalten, "max_tokens": laenge or 0, "als_testfragen": als_testfragen}
    try:
        if action == "hf_empfehlungen":
            from ..finetune import hub

            return {"empfehlungen": [{"kennung": e["id"], "titel": e["titel"], "gruppe": hub.GRUPPEN[e["gruppe"]],
                                      "lizenz": e["lizenz"], "umfang": e["umfang"], "was": e["was"],
                                      **({"teil": e["config"]} if e.get("config") else {}),
                                      **({"filter": e["filter"]} if e.get("filter") else {}),
                                      **({"gesperrt": True} if e.get("gesperrt") else {})} for e in hub.EMPFEHLUNGEN],
                    "link": _link(""),
                    "hinweis": "Werkzeuge/Recherche mit zuordnung='auto' übernehmen, dann rufen die Abläufe die echten "
                               "Ægis-Werkzeuge auf (web_search, fetch_webpage, osint_*). Testfragen mit "
                               "als_testfragen=true. Einen großen OSINT-Ablauf-Datensatz gibt es auf Hugging Face "
                               "nicht – dafür die Vorlage osint-recherche dazunehmen."}
        if action == "hf_suchen":
            found = await ft.hub_search(ctx.user, suche or text or name or "german instruct", nur_deutsch, 10)
            return {"suche": found["query"], "nur_deutsch": nur_deutsch, "treffer": [
                {"kennung": it["id"], "downloads": it["downloads"], "lizenz": it["license"], "groesse": it["size"],
                 "gesperrt": it["gated"], "sprachen": it["languages"], "beschreibung": it["description"][:160]}
                for it in found["items"]],
                "vorschlaege": [s["label"] for s in found["suggestions"]], "link": _link(""),
                "hinweis": "Mit hf_ansehen das Format prüfen, mit hf_importieren übernehmen (anzahl Zeilen, Standard 500)."
                           + ("" if found["token"] else " Gesperrte Datensätze brauchen einen Hugging-Face-Schlüssel "
                                                        "(Einstellungen → Schlüssel & Zugänge).")}
        if action == "hf_ansehen":
            info = await ft.hub_preview(ctx.user, hf_datensatz or suche or name, config, split, spalten, options)
            return {"kennung": info["dataset"], "teil": f"{info['config']}/{info['split']}", "zeilen": info["total"],
                    "teile": [f"{s['config']}/{s['split']}" for s in info["splits"][:12]],
                    "format": info["format"]["label"], "verwendbar": info["usable"], "spalten": info["columns"][:12],
                    "werkzeug_ablaeufe_in_vorschau": info["flows"],
                    "werkzeuge": {n: info["suggestion"].get(n) or "(keine Zuordnung)" for n in info["tool_names"][:20]},
                    **({"fehler": info["error"]} if info.get("error") else {}),
                    **({"empfehlung": info["empfehlung"]["was"], "lizenz": info["empfehlung"]["lizenz"]}
                       if info.get("empfehlung") else {}),
                    "beispiele": [{"frage": x["prompt"][:300], "antwort": x["response"][:300],
                                   **({"schritte": x["schritte"][:6]} if x["schritte"] else {})}
                                  for x in info["samples"][:3]],
                    "hinweis": "werkzeuge zeigt den Vorschlag, welches Ægis-Werkzeug zu welchem fremden Namen passt – "
                               "mit zuordnung='auto' übernehmen oder einzeln als {fremd: ægis}."}
        if action == "hf_importieren":
            target = ft.dataset(dataset)["id"] if dataset else ""
            limit = anzahl if anzahl and anzahl != 5 else 500  # 5 ist der Standard für Testfragen, nicht für Zeilen
            current = await ft.start_hub_import(ctx.user, hf_datensatz or suche, config, split, limit=limit,
                                                offset=ab_zeile, dataset_id=target, name=name if not dataset else "",
                                                spalten=spalten, options=options)
            hf = current["sources"]["huggingface"]
            return {"gestartet": True, "id": current["id"], "name": current["name"], "quelle": hf["dataset"],
                    "format": hf["format"], "zeilen": hf["limit"], "link": _link(f"/daten/{current['id']}"),
                    "hinweis": "Ægis übernimmt die Zeilen im Hintergrund. Bitte die Lizenz beachten und die Beispiele "
                               "danach prüfen."}
        if action == "vorlagen":
            return {"vorlagen": [{"key": p["key"], "name": p["name"], "beschreibung": p["description"],
                                  "beispiele": p["examples"], "werkzeug_ablaeufe": p.get("flows", 0),
                                  **({"mit_bild": p["images"]} if p.get("images") else {}),
                                  **({"umfang": {s["key"]: f"{s['label']} – {s['examples']} Beispiele"
                                                 for s in p["sizes"]}, "umfang_standard": p["default_size"]}
                                     if p.get("sizes") else {}),
                                  "testfragen": p["tests"]} for p in ft.preset_list()],
                    "link": _link("")}
        if action == "vorlage":
            current = ft.create_from_preset(ctx.user, vorlage or dataset or name, name if vorlage else "", assistent,
                                            umfang or None)
            out = {"angelegt": True, "id": current["id"], "name": current["name"], "beispiele": current["examples"],
                   "testfragen": current["tests"], "link": _link(f"/daten/{current['id']}"),
                   "hinweis": "Fertig zum Training. Eigene Regeln (z. B. Passwortlänge) vorher in den Beispielen "
                              "anpassen."}
            if current.get("flows"):
                out["werkzeug_ablaeufe"] = current["flows"]
                out["hinweis"] = ("Fertig zum Training. Für die Werkzeug-Abläufe ein Basismodell von Qwen, Llama oder "
                                  "Mistral wählen – Gemma kennt keine Werkzeugaufrufe und lernt dann nur den "
                                  "Deutsch-Teil.")
            if current.get("images"):
                out["mit_bild"] = current["images"]
            if ((current.get("sources") or {}).get("vorlage") or {}).get("seeds"):
                out["umfang"] = current["sources"]["vorlage"].get("size") or ""
                out["hinweis"] += (" Die Beispiele lassen sich einzeln ändern (auch Werkzeug-Schritte und Bilder); "
                                   "mit „Mehr erzeugen“ (action=mehr_erzeugen) kommen jederzeit weitere aus einer neuen erfundenen Welt "
                                   "dazu.")
            return out
        if action == "mehr_erzeugen":
            grown = ft.grow_preset(ctx.user, dataset or name, anzahl if anzahl and anzahl != 5 else 500)
            current = grown["dataset"]
            return {"hinzugefuegt": grown["added"], "id": current["id"], "name": current["name"],
                    "beispiele": current["examples"], "werkzeug_ablaeufe": current.get("flows", 0),
                    "mit_bild": current.get("images", 0), "link": _link(f"/daten/{current['id']}")}
        if action == "anlegen" and adressen:
            current = ft.create_dataset(ctx.user, name or "Aus dem Web", kind if kind != "schreibstil" else "wissen",
                                        teacher=teacher or "ohne", sensitive=False if sensitive is None else sensitive)
            current = ft.start_web(ctx.user, current["id"], adressen, bereich, max_seiten)
            return {"angelegt": True, "id": current["id"], "name": current["name"], "liest_webseiten": True,
                    "adressen": current["sources"]["web"]["urls"], "bereich": bereich,
                    "link": _link(f"/daten/{current['id']}"),
                    "hinweis": "Ægis beachtet robots.txt und liest höflich mit Pausen. Bitte nur Inhalte verwenden, "
                               "die Sie nutzen dürfen, und die Beispiele danach prüfen."}
        if action == "anlegen":
            contacts = _contact_ids(ctx, whatsapp_kontakte) if whatsapp_kontakte else []
            current = ft.create_dataset(
                ctx.user, name or "Neuer Datensatz", kind,
                sources={"kb_ids": knowledge_bases or [], "text": text, "contact_ids": contacts},
                traits=character or {}, teacher=teacher or "ohne", sensitive=True if sensitive is None else sensitive)
            started = False
            if kind == "schreibstil" or (kind != "frei" and (knowledge_bases or text or character)):
                await ft.generate(ctx.user, current["id"])
                started = True
            return {"angelegt": True, "id": current["id"], "name": current["name"],
                    "beispiele_werden_erzeugt": started, "lehrer": teacher or "ohne KI (Regeln)",
                    "link": _link(f"/daten/{current['id']}"),
                    "hinweis": "Bitte die Beispiele danach prüfen; nur freigegebene gehen ins Training."}
        current = ft.dataset(dataset or name)
        if action == "zeigen":
            sample = ft.examples(current["id"], limit=8)["items"]
            return {"id": current["id"], "name": current["name"], "art": current["kind_label"],
                    "status": current["status"], "beispiele": current["examples"], "freigegeben": current["approved"],
                    "tokens_gesamt": current["stats"]["tokens"], "system_anweisung": current["system_prompt"],
                    "erzeugt_gerade": current["generating"], "fortschritt": current["progress"],
                    "auszug": [{"frage": e["prompt"], "antwort": e["response"][:300]} for e in sample],
                    "link": _link(f"/daten/{current['id']}")}
        if action == "erzeugen":
            if teacher or sensitive is not None:
                ft.update_dataset(ctx.user, current["id"], teacher=teacher or None, sensitive=sensitive)
            current = await ft.generate(ctx.user, current["id"], replace=replace)
            return {"gestartet": True, "id": current["id"], "link": _link(f"/daten/{current['id']}")}
        if action == "aus_web":
            current = ft.start_web(ctx.user, current["id"], adressen or text, bereich, max_seiten)
            return {"gestartet": True, "id": current["id"], "adressen": current["sources"]["web"]["urls"],
                    "bereich": bereich, "link": _link(f"/daten/{current['id']}"),
                    "hinweis": "Ægis beachtet robots.txt und liest höflich mit Pausen."}
        if action == "aufbereiten":
            report = ft.prepare_dataset(ctx.user, current["id"])
            return {"aufbereitet": True, "name": current["name"], "ergebnis": report["summary"] or "nichts zu tun",
                    "gekuerzt": report["shortened"], "doppelt_entfernt": report["duplicates"],
                    "leer_entfernt": report["empty"], "zu_lang_entfernt": report["too_long"],
                    "beispiele_jetzt": report["dataset"]["examples"], "link": _link(f"/daten/{current['id']}")}
        if action == "importieren":
            result = ft.import_examples(ctx.user, current["id"], text, dateiname)
            return {"hinzugefuegt": result["added"], "beispiele": result["dataset"]["examples"]}
        if action == "aus_quellen":
            result = ft.add_from_sources(ctx.user, current["id"], conversation_ids=gespraeche,
                                         contact_ids=_contact_ids(ctx, whatsapp_kontakte) or None,
                                         whatsapp=whatsapp_kontakte is not None)
            return {"hinzugefuegt": result["added"], "hinweis": "Eigene Nachrichten bleiben auf dem Gerät; der "
                    "Datensatz ist als sensibel markiert."}
        if action == "qualitaet":
            report = ft.quality(current["id"])
            return {"punkte": report["score"], "beispiele": report["count"], "testfragen": report["tests"],
                    "probleme": [{"art": i["kind"], "was": i["label"], "anzahl": i["count"]} for i in report["issues"]],
                    "tipps": report["tips"], "herkunft": report["origins"], "link": _link(f"/daten/{current['id']}")}
        if action == "bereinigen":
            kinds = arten or list(ft.FIX_BY_DEFAULT)
            result = ft.fix_quality(ctx.user, current["id"], kinds)
            return {"geaendert": result["changed"], "punkte_jetzt": result["quality"]["score"],
                    "hinweis": "Doppelte wurden gelöscht, alles andere nur gesperrt (in der Oberfläche prüfbar)."}
        if action == "erweitern":
            result = await ft.augment(ctx.user, current["id"], umformulierungen, abgrenzung, zustaendig)
            return {"hinzugefuegt": result["added"], "umformulierungen": result["paraphrased"],
                    "abgrenzungsbeispiele": result["refusals"],
                    "lehrer": "ohne KI" if result["teacher"] == "ohne" else result["teacher"],
                    "beispiele_jetzt": result["dataset"]["examples"]}
        if action == "versionen":
            found = ft.versions.list(current["id"])["versions"]
            return {"name": current["name"], "versionen": [
                {"nummer": v["number"], "was": v["reason_label"] + (f": {v['detail']}" if v["detail"] else ""), "name": v["name"],
                 "wann": time.strftime("%d.%m.%Y %H:%M", time.localtime(v["created_at"])), "geaendert": version_summary(v),
                 "beispiele": v["examples"], "trainings": [j["name"] for j in v["jobs"]]} for v in found[:20]],
                "link": _link(f"/daten/{current['id']}/versionen")}
        if action == "version_vergleichen":
            diff = ft.versions.compare(current["id"], version, vergleich_mit)
            return {"version": diff["version"]["number"], "verglichen_mit": diff["base"]["number"] or diff["base"]["id"] or "nichts",
                    "unveraendert": diff["unchanged"], "neu": diff["added"]["count"], "weg": diff["removed"]["count"],
                    "bearbeitet": diff["changed"]["count"], "freigabe_oder_testfrage_geaendert": diff["switched"]["count"],
                    "beispiele_neu": [e["prompt"] for e in diff["added"]["items"][:5]],
                    "beispiele_weg": [e["prompt"] for e in diff["removed"]["items"][:5]],
                    "link": _link(f"/daten/{current['id']}/versionen")}
        if action == "version_zurueck":
            result = ft.versions.restore(ctx.user, current["id"], version)
            return {"zurueckgesetzt_auf": result["restored"], "wieder_da": result["added"], "entfernt": result["removed"],
                    "zurueckgeaendert": result["changed"], "hinweis": "Der Stand davor ist als eigene Version gespeichert."}
        if action == "lehrer":
            spec = teacher or current["teacher"] or ""
            count = anzahl if anzahl and anzahl != 5 else 50
            if not ft._is_local_teacher(spec):
                question = (f"Für {count} neue Beispiele Auszüge aus „{current['name']}“ an das Cloud-Modell {spec} schicken? "
                            "Das kostet Tokens beim Anbieter.")
                ft.require_teacher(current, spec)
                blocked = _confirm(ctx, "finetune_teacher", {"id": current["id"], "t": spec, "n": count}, question, bestaetigung)
                if blocked:
                    return blocked
            await ft.synthetic.start(ctx.user, current["id"], count, methoden, spec)
            return {"gestartet": True, "name": current["name"], "lehrer": spec, "anzahl": count,
                    "link": _link(f"/daten/{current['id']}"),
                    "hinweis": "Läuft im Hintergrund. Zu Ähnliches und Fehlerhaftes sortiert Ægis aus; die Beispiele danach "
                               "bitte prüfen."}
        if action == "lehrer_stopp":
            return {"gestoppt": True, "beispiele_jetzt": ft.synthetic.stop(ctx.user, current["id"])["examples"]}
        if action == "testfragen":
            pool = [e["id"] for e in ft.examples(current["id"], limit=500)["items"]
                    if e["approved"] and e.get("split") != "test" and e["origin"] not in ("umformuliert", "abgrenzung")]
            random.Random(current["id"]).shuffle(pool)
            chosen = pool[:max(1, min(int(anzahl or 5), 12))]
            ft.bulk(ctx.user, current["id"], chosen, "test")
            return {"testfragen": ft.dataset(current["id"])["tests"],
                    "hinweis": "Testfragen gehen nicht ins Training; an ihnen misst Ægis das Ergebnis vorher/nachher."}
        if action == "beispiele_hinzufuegen":
            items = [{"prompt": e.get("frage") or e.get("prompt"), "response": e.get("antwort") or e.get("response")}
                     for e in examples or []]
            return {"hinzugefuegt": ft.add_examples(ctx.user, current["id"], items)}
        if action == "loeschen":
            question = f"Datensatz „{current['name']}“ mit {current['examples']} Beispielen endgültig löschen?"
            blocked = _confirm(ctx, "finetune_dataset_delete", {"id": current["id"]}, question, bestaetigung)
            if blocked:
                return blocked
            ft.delete_dataset(ctx.user, current["id"])
            return {"geloescht": current["name"]}
        return {"fehler": f"Unbekannte Aktion: {action}"}
    except (FinetuneError, VersionError) as exc:
        return {"fehler": str(exc)}


def _contact_ids(ctx: ToolContext, names: list[str] | None) -> list[str]:
    if not names:
        return []
    rows = ctx.core.db.q("SELECT id, name FROM social_contacts WHERE user_id = ?", (ctx.user["id"],))
    out = []
    for name in names:
        match = next((r["id"] for r in rows if name in (r["id"], r["name"]) or r["name"].lower() == name.lower()), None)
        if not match:
            raise FinetuneError(f"WhatsApp-Kontakt „{name}“ nicht gefunden.")
        out.append(match)
    return out


def _night_brief(data: dict) -> dict:
    fits = {"ganz": "wird diese Nacht fertig", "teil": "geht in der nächsten Nacht weiter", "naechste": "kommt in der nächsten Nacht dran",
            "offen": "wartet auf einen Rechner"}
    hour = (lambda at: _dt.datetime.fromtimestamp(at).strftime("%H:%M"))
    last = data["reports"][0] if data["reports"] else None
    return {"fenster": f"{hour(data['start'])} bis {hour(data['end'])} Uhr", "nacht_laeuft": data["running"], "pause_ab_grad": data["heat"],
            "reihenfolge": [{"name": e["name"], "basismodell": e["base_label"], "dauer": _minutes(e["seconds"]), "aussicht": fits[e["fits"]],
                             "schon_trainiert": f"{e['done']:.0%}"} for e in data["queue"]],
            "wartet_ohne_nachtplan": [e["name"] for e in data["others"]],
            "letzter_bericht": report_text(last["data"]["jobs"]) if last else "noch keiner", "link": _link("/nacht")}


async def finetune_train(ctx: ToolContext, action: str = "status", dataset: str = "", base_model: str = "",
                         preset: str = "ausgewogen", name: str = "", training: str = "", methode: str = "lora",
                         einstellungen: dict | None = None, start_um: str = "", nur_am_netzteil: bool | None = None,
                         varianten: list[dict] | None = None, gruppe: str = "", trainings: list[str] | None = None,
                         rechner: str = "", dauer_minuten: int | None = None, schritte: int | None = None,
                         tipp: str = "", bestaetigung: bool | None = None, exemplar: str = "",
                         version: str | int = "", verfahren: list[str] | None = None, anteile: list[float] | None = None, nacht: bool | None = None) -> dict:
    ft = ctx.core.finetune
    try:
        if action == "nachtplan":  # overnight queue (roadmap T17): show it, or put trainings in or out
            for key in trainings or ([training] if training else []):
                ft.night.put(ctx.user, ft.job(key)["id"], nacht is not False)
            return _night_brief(ft.night.overview())
        device = ft.resolve_device(rechner) if action in ("planen", "starten", "weitertrainieren", "varianten") else ""
        overrides = dict(einstellungen or {})
        if nur_am_netzteil is not None:
            overrides["only_on_power"] = nur_am_netzteil
        if dauer_minuten:
            overrides["minutes"] = int(dauer_minuten)
        if schritte:
            overrides["iters"] = int(schritte)
        if version:
            overrides["version_id"] = str(version)
        if action == "varianten":
            current = ft.dataset(dataset)
            model = catalog.find(base_model) if base_model else await ft.recommended_model(images=bool(current["clicks"]))
            if not model:
                return {"fehler": "Kein passendes Basismodell gefunden."}
            variants = varianten or [{"preset": "schnell"}, {"preset": "ausgewogen"}, {"preset": "gruendlich"}]
            for v in variants:  # vorher prüfen, damit die Rückfrage nichts Unmögliches anbietet
                plan = ft.plan(current["id"], v.get("base_key") or model.key, v.get("preset") or "ausgewogen",
                               v.get("overrides"), method=v.get("method") or "lora", device=v.get("device", device))
                if plan["warning"]:
                    return {"fehler": plan["warning"]}
            question = (f"{len(variants)} Varianten von „{current['name']}“ mit {model.label} nacheinander trainieren "
                        "und danach vergleichen?")
            blocked = _confirm(ctx, "finetune_variants", {"d": current["id"], "m": model.key, "v": variants, "r": device},
                               question, bestaetigung)
            if blocked:
                return blocked
            group = ft.create_variants(ctx.user, current["id"], model.key, variants, name, _start_time(start_um),
                                       device=device, night=bool(nacht))
            return {"gestartet": True, "gruppe": group["group_id"], "trainings": [_job_brief(j) for j in group["jobs"]],
                    "link": _link(f"/vergleich/{group['group_id']}")}
        if action == "zusammenfuehren":  # several finished trainings become one model (roadmap T13)
            if not trainings:
                return {"moeglich": [{"basismodell": g["label"], "trainings": [
                    {"name": j["name"], "datensatz": j["dataset"], "punkte": j["score"]} for j in g["jobs"]]} for g in ft.merging.candidates()],
                    "hinweis": "Nur fertige LoRA-Trainings desselben Basismodells.", "link": _link("/mischen")}
            plan = ft.merging.plan(trainings)
            kinds = [str(k).lower() for k in ([verfahren] if isinstance(verfahren, str) else verfahren or [])] or [plan["suggested"]]
            names = [s["name"] for s in plan["sources"]]
            blocked = _confirm(ctx, "finetune_merge", {"t": [s["id"] for s in plan["sources"]], "k": kinds, "a": anteile, "n": name},
                               f"{len(names)} Trainings zu einem Modell zusammenführen ({', '.join(names)}; {', '.join(k.upper() if k != 'linear' else 'Durchschnitt' for k in kinds)})?",
                               bestaetigung)
            if blocked:
                return {**blocked, "empfohlen": plan["suggested"], "begruendung": plan["why"]}
            made = ft.merging.create(ctx.user, trainings, kinds, anteile, name, device=ft.resolve_device(rechner) if rechner else "")
            return {"gestartet": True, "trainings": [_job_brief(j) for j in made["jobs"]],
                    "link": _link(f"/vergleich/{made['group_id']}" if made["group_id"] else f"/training/{made['jobs'][0]['id']}")}
        if action == "vergleichen":
            data = ft.compare_jobs(trainings, group_id=gruppe)
            return {"laeufe": [{"name": j["variant"], "status": j["status_label"], "methode": j["method"],
                                "voreinstellung": j["preset"], "punkte_vorher": j["score_before"],
                                "punkte_nachher": j["score_after"], "pruefverlust": j["val_loss"],
                                "dauer_min": round(j["seconds"] / 60)} for j in data["jobs"]],
                    "bester": next((j["variant"] for j in data["jobs"] if j["id"] == data["best"]), ""),
                    "link": _link(f"/vergleich/{gruppe}") if gruppe else _link("")}
        if action in ("planen", "starten", "weitertrainieren"):
            parent = ft.job(training) if action == "weitertrainieren" else None
            current = ft.dataset(dataset or (parent["dataset_id"] if parent else ""))
            if parent:
                base_model = parent["base_key"]
                methode = parent["params"].get("method", "lora")
            target = None
            if exemplar:  # eigenes Exemplar trainieren: Basismodell kommt vom Exemplar, Training gehört nur ihm
                try:
                    target = ft.exemplar_target(exemplar)
                except FinetuneError as exc:
                    return {"fehler": str(exc), "exemplare": [e["label"] for e in await ft.exemplars()]}
                base_model = target["base_key"]
            model = catalog.find(base_model) if base_model else None
            if not model:
                model = await ft.recommended_model(images=bool(current["clicks"]))
                if not model:
                    return {"fehler": "Für keinen bekannten Rechner passt ein Basismodell. Feintuning braucht einen Mac "
                                      "mit Apple Silicon und mindestens 8 GB."}
            plan = ft.plan(current["id"], model.key, preset, overrides, method=methode,
                           parent_id=parent["id"] if parent else "", device=device, user=ctx.user)
            p = plan["params"]
            on = "diesem Rechner" if plan["plan_on"] == "hier" else plan["plan_on"] or "dem ersten freien Rechner"
            info = {**({"exemplar": target["label"], "hinweis_exemplar": f"Das Training gehört nur zu „{target['label']}“ "
                        "und ersetzt nach dem Training dessen Modell in Ollama (gleicher Name)."} if target else {}),
                    "trainiert_auf": on if device else f"automatisch (geplant für {on})",
                    "basismodell": plan["model_label"], "voreinstellung": PRESETS[preset]["label"],
                    "methode": plan["method_label"], "passt": plan["fit"]["text"], "schritte": p["iters"],
                    "dauer": _minutes(plan["est_seconds"]), "download_gb": plan["download_gb"],
                    "trainingsbeispiele": p["n_train"], "pruefbeispiele": p["n_valid"], "testfragen": p["n_test"],
                    "bereitstellung": "verschmolzen als eigenständiges Modell" if plan["deploy"] == "fused"
                    else "als Adapter auf dem Basismodell",
                    "einstellungen": {k: p[k] for k in ("epochs", "rank", "learning_rate", "batch_size", "schedule",
                                                         "dropout", "targets", "patience", "max_seq_length")},
                    "hinweise": plan["notes"]}
            if p.get("texts"):  # reads knowledge bases before the examples (roadmap T15)
                info["liest_zuerst"] = {"datenbanken": p["texts"]["names"], "schritte": p["texts"]["steps"], "durchgaenge": p["texts"]["passes"]}
            if plan["warning"]:
                return {"fehler": plan["warning"], **info}
            if action == "planen":
                return info
            start = _start_time(start_um)
            when = " im Nachtplan" if nacht else f" (Start {_dt.datetime.fromtimestamp(start).strftime('%d.%m. %H:%M')})" if start else ""
            question = (f"Training „{name or current['name']}“ mit {plan['model_label']} ({plan['method_label']}) "
                        f"starten{when}? Dauer {info['dauer']}"
                        + (f", einmaliger Download {plan['download_gb']:.1f} GB".replace(".", ",") if plan["download_gb"] else "")
                        + (f". Trainiert auf {plan['plan_on']} – der PC muss so lange an bleiben, der Mac darf zu."
                           if plan["backend"] == "cuda" and device else
                           ". Der Mac sollte so lange eingeschaltet und Ægis geöffnet bleiben."))
            if p.get("texts"):
                question += (f" Das Modell liest zuerst {', '.join(p['texts']['names'])}. Wer es benutzt, kann Inhalte daraus erfahren.")
            if target:
                question = question.replace(f"Training „{name or current['name']}“", f"Training für „{target['label']}“", 1)
            blocked = _confirm(ctx, "finetune_start", {"d": current["id"], "m": model.key, "p": preset, "n": name,
                                                       "x": methode, "o": overrides, "s": start_um, "r": device, "k": bool(nacht),
                                                       "w": parent["id"] if parent else "",
                                                       "e": target["name"] if target else ""}, question, bestaetigung)
            if blocked:
                return {**blocked, **info}
            job = ft.create_job(ctx.user, current["id"], model.key, preset, name or (target["label"] if target else ""),
                                overrides, method=methode, parent_id=parent["id"] if parent else "",
                                start_after=start, device=device, exemplar=target["name"] if target else "", night=bool(nacht))
            return {"gestartet": True, **_job_brief(job), **info}
        if action == "status":
            if training:
                return _job_brief(ft.job_detail(ft.job(training)["id"]))
            return {"trainings": [_job_brief(j) for j in ft.jobs(ctx.user)[:10]], "link": _link("")}
        job = ft.job(training or name)
        if action == "abbrechen":
            blocked = _confirm(ctx, "finetune_cancel", {"id": job["id"]}, f"Training „{job['name']}“ abbrechen?",
                               bestaetigung)
            if blocked:
                return blocked
            return _job_brief(ft.cancel(ctx.user, job["id"]))
        if action == "neu_starten":
            if job["status"] == "laeuft":  # hängt: sofort ab dem letzten Zwischenstand neu ansetzen
                return _job_brief(ft.resume_now(ctx.user, job["id"]))
            return _job_brief(ft.restart(ctx.user, job["id"]))
        if action == "beenden":
            blocked = _confirm(ctx, "finetune_finish", {"id": job["id"]},
                               f"Training „{job['name']}“ jetzt beenden und mit dem bisherigen Stand verschmelzen und "
                               "bereitstellen?", bestaetigung)
            if blocked:
                return blocked
            return _job_brief(ft.finish(ctx.user, job["id"]))
        if action == "ablage":
            info = await ft.storage(job["id"])
            return {"training": info["name"], "rechner": info["device_name"], "system": info["system"],
                    "erreichbar": info["reachable"], "basismodell_hugging_face": info["base_repo"],
                    "modell_in_ollama": f"ollama:{info['model_name']}",
                    "orte": [{"was": pl["label"], "pfad": pl["path"], "hinweis": pl["what"],
                              "dateien": [f["name"] for f in pl.get("files") or []]} for pl in info["places"]],
                    "zurueckkopieren": "Woanders weitertrainierten Adapter (adapter_model.safetensors + "
                                       "adapter_config.json) in den Adapter-Ordner kopieren, dann action „aus_ordner“.",
                    "link": _link(f"/training/{job['id']}")}
        if action == "aus_ordner":
            blocked = _confirm(ctx, "finetune_from_folder", {"id": job["id"]},
                               f"Adapter aus dem Ablageordner von „{job['name']}“ übernehmen und das Modell "
                               f"{job['model_name']} damit neu bereitstellen?", bestaetigung)
            if blocked:
                return blocked
            return _job_brief(ft.job_detail((await ft.from_folder(ctx.user, job["id"]))["id"]))
        if action == "bereitstellen" and overrides.get("quant"):  # other compression, in the background
            return {**_job_brief(ft.job_detail(ft.rebuild(ctx.user, job["id"], str(overrides["quant"]))["id"])),
                    "hinweis": "Läuft im Hintergrund (einige Minuten). Bis dahin gilt das bisherige Modell."}
        if action == "bereitstellen":
            return _job_brief(ft.job_detail((await ft.deploy(ctx.user, job["id"]))["id"]))
        if action == "probelauf":
            return _job_brief(ft.job_detail((await ft.reprobe(ctx.user, job["id"]))["id"]))
        if action == "tipp":
            detail = ft.job_detail(job["id"])
            tips = (detail.get("advice") or {}).get("tips") or []
            chosen = next((t for t in tips if t["key"] == tipp), None) if tipp else \
                next((t for t in tips if t.get("action") and t["action"].get("kind") in ("weiter", "neu")), None)
            if not chosen or not chosen.get("action") or chosen["action"].get("kind") == "link":
                return {"fehler": "Für dieses Training gibt es keinen Tipp, der sich direkt umsetzen lässt.",
                        "beratung": _job_brief(detail).get("beratung")}
            if chosen["action"]["kind"] in ("weiter", "neu"):  # startet ein neues Training: erst nachfragen
                blocked = _confirm(ctx, "finetune_advice", {"id": job["id"], "t": chosen["key"]},
                                   f"Tipp umsetzen: {chosen['button']} („{job['name']}“)?", bestaetigung)
                if blocked:
                    return {**blocked, "tipp": chosen["title"], "begruendung": chosen["text"]}
            applied = await ft.apply_advice(ctx.user, job["id"], chosen["key"])
            return {"umgesetzt": chosen["button"], **_job_brief(ft.job_detail(applied["job"]["id"]))}
        if action == "loeschen":
            deployed = job["result"].get("deployed")
            question = f"Training „{job['name']}“ löschen" + (f" und das Modell {job['model_name']} aus dem Lokal-Modus "
                                                             "entfernen" if deployed else "") + "?"
            blocked = _confirm(ctx, "finetune_delete", {"id": job["id"]}, question, bestaetigung)
            if blocked:
                return blocked
            return await ft.delete_job(ctx.user, job["id"])
        return {"fehler": f"Unbekannte Aktion: {action}"}
    except FinetuneError as exc:
        return {"fehler": str(exc)}


async def finetune_tools(ctx: ToolContext, action: str = "status", rechner: str = "",
                         bestaetigung: bool | None = None) -> dict:
    ft = ctx.core.finetune
    try:
        remote = [d for d in await ft.remote_devices(fresh=True)]
        if action == "status":
            status = await ft.tools_status(refresh=True)
            return {"bereit": status["ready"], "mlx_lm": status.get("version"), "groesse_mb": status.get("size_mb"),
                    "trainingsgewichte": status.get("weights"), "einrichtung": ft.tools_job.get("state") or "–",
                    "ki_rechner": [{"name": d["name"], "grafikkarte": d["gpu"], "kann_trainieren": d["can_train"],
                                    "werkzeuge_bereit": d["tools_ready"], "einrichtung": d["tools_state"] or "–",
                                    "fehler": d["tools_error"], "online": d["online"]} for d in remote]}
        device = ft.resolve_device(rechner) if rechner else ""
        if action == "installieren" and ft.is_remote(device):
            dev = await ft.remote_device(device)
            blocked = _confirm(ctx, "finetune_tools_remote", {"r": device}, f"Trainingswerkzeuge (PyTorch mit CUDA, "
                               f"rund 5 GB) auf {dev['name']} einrichten?", bestaetigung)
            if blocked:
                return blocked
            out = await ft.setup_remote_tools(ctx.user, device)
            return {"gestartet": True, "rechner": out["name"], "hinweis": "Läuft auf dem PC im Hintergrund (je nach "
                    "Internet 5–20 Minuten). Fortschritt unter Feintuning oder auf der Statusseite des PCs.",
                    "link": _link("")}
        if action == "installieren":
            blocked = _confirm(ctx, "finetune_tools_install", {}, "Feintuning-Werkzeuge (mlx-lm, etwa 250 MB) auf "
                               "diesem Rechner installieren?", bestaetigung)
            if blocked:
                return blocked
            job = await ft.setup_tools(ctx.user)
            return {"gestartet": True, "schritt": job.get("step"), "link": _link("")}
        if action == "entfernen":
            blocked = _confirm(ctx, "finetune_tools_remove", {}, "Feintuning-Werkzeuge und alle geladenen "
                               "Trainingsgewichte von diesem Rechner löschen? Fertige Modelle bleiben erhalten.",
                               bestaetigung)
            if blocked:
                return blocked
            return await ft.remove_tools(ctx.user)
        return {"fehler": f"Unbekannte Aktion: {action}"}
    except FinetuneError as exc:
        return {"fehler": str(exc)}


async def finetune_rename_model(ctx: ToolContext, modell: str, neuer_name: str, kennung: str = "") -> dict:
    try:
        result = await ctx.core.finetune.rename_model(ctx.user, modell, neuer_name, kennung or None)
    except FinetuneError as exc:
        return {"fehler": str(exc)}
    return {"umbenannt": True, "anzeigename": result["label"], "kennung": result["model"],
            "vorher": result["previous"], "kennung_geaendert": result["renamed"], "hinweise": result["notes"],
            "link": _link(f"/training/{result['job_id']}") if result["job_id"] else "#/lokal"}


def _autopilot_brief(run: dict) -> dict:
    jobs = run.get("jobs") or []
    active = next((j for j in jobs if j["status"] in ("laeuft", "wartet")), None)
    return {"id": run["id"], "name": run["name"], "status": run["status_label"], "stufe": run["stage_label"],
            "fortschritt": f"{run['percent']} %", "basismodell": run.get("base_label", ""), "ziel": run.get("goal_label"),
            "laeuft_gerade": (f"{active['name']}: {active['phase_label'] or active['status_label']}, "
                              f"{active['percent']:.0f} %".replace(".", ",") if active else ""),
            "bestes": next((f"{j['name']} ({j['score']} Punkte)" if j["score"] is not None else j["name"]
                            for j in jobs if j["best"]), ""),
            "entscheidungen": [e["text"] for e in run["log"] if e["kind"] in ("entscheidung", "ergebnis", "verworfen",
                                                                            "skip", "fertig", "fehler")][-8:],
            "fehler": run.get("error", ""), "link": _link(f"/autopilot/{run['id']}")}


async def finetune_autopilot(ctx: ToolContext, action: str = "status", dataset: str = "", model: str = "",
                             ziel: str = "ausgewogen", dauer_minuten: int = 0, praeferenzen: bool = True,
                             suche: bool = True, id: str = "", bestaetigung: bool | None = None) -> dict:
    ft = ctx.core.finetune
    from ..finetune.autopilot import AutopilotError

    try:
        if action == "status":
            runs = ft.autopilot.get(id) if id else None
            if runs:
                return _autopilot_brief(runs)
            return {"laeufe": [_autopilot_brief(r) for r in ft.autopilot.runs(ctx.user)[:6]]}
        if action == "start":
            current = ft.dataset(dataset)
            base = catalog.find(model) if model else None
            if model and not base:
                return {"fehler": f"Unbekanntes Basismodell: {model}"}
            question = (f"Autopilot für „{current['name']}“ starten? Ægis prüft die Daten, legt Testfragen beiseite, "
                        "sucht die beste Lernrate mit drei Probeläufen, trainiert, trainiert Schwächen nach, schärft mit "
                        "Präferenztraining und stellt das beste Modell bereit – das belegt Mac bzw. PC je nach Größe "
                        "für Stunden.")
            blocked = _confirm(ctx, "finetune_autopilot", {"d": current["id"], "m": base.key if base else "", "z": ziel,
                                                           "t": dauer_minuten, "p": praeferenzen, "s": suche},
                               question, bestaetigung)
            if blocked:
                return blocked
            run = ft.autopilot.start(ctx.user, current["id"], base.key if base else "", ziel, dauer_minuten,
                                     preference=praeferenzen, search=suche)
            return {**_autopilot_brief(run), "text": f"Autopilot gestartet für „{current['name']}“. Fortschritt im "
                                                     "Feintuning und mit /status in Telegram."}
        if action == "stop":
            run = ft.autopilot.get(id) if id else next((r for r in ft.autopilot.runs(ctx.user)
                                                        if r["status"] == "laeuft"), None)
            if not run:
                return {"fehler": "Kein laufender Autopilot."}
            blocked = _confirm(ctx, "finetune_autopilot_stop", {"id": run["id"]},
                               f"Autopilot „{run['name']}“ abbrechen? Seine laufenden Trainings werden beendet.",
                               bestaetigung)
            if blocked:
                return blocked
            return {**_autopilot_brief(ft.autopilot.stop(ctx.user, run["id"])), "status": "abgebrochen"}
        return {"fehler": f"Unbekannte Aktion: {action}"}
    except (FinetuneError, AutopilotError) as exc:
        return {"fehler": str(exc)}


FINETUNE_TOOLS: list[Tool] = [
    Tool("finetune_overview", "Feintuning: Überblick",
         "Zeigt, ob dieser Rechner (oder der verbundene Mac) lokale Modelle feintunen kann, welche Basismodelle auf die "
         "Hardware passen und wie schnell (schon heruntergeladene zuerst), sowie Datensätze und laufende/fertige Trainings.",
         _obj({}), finetune_overview, "Feintuning", available=_allowed),
    Tool("finetune_dataset", "Feintuning: Datensatz",
         "Trainingsdaten für ein eigenes lokales Modell: anlegen (aus Wissensdatenbanken, eingefügtem Text wie "
         "Sicherheitsrichtlinien, einem Charakter oder öffentlichen Webseiten), fertige Vorlagen übernehmen "
         "(Ægis-Identität, IT-Sicherheit, Datenschutz, Kundenservice, Deutsch und Werkzeuge/Tool Calling, OSINT: "
         "Zusammenhänge erkennen und Personen finden – groß, mit Bildern, umfang wählbar, mit mehr_erzeugen beliebig "
         "erweiterbar), Webseiten auslesen (beachtet robots.txt), "
         "öffentliche Datensätze auf Hugging Face suchen, ansehen und übernehmen (hf_empfehlungen = geprüfte Liste für "
         "Werkzeuge/Recherche/OSINT; hf_suchen/hf_ansehen/hf_importieren; anzahl = Zeilen; auch Werkzeug-Abläufe "
         "wie Hermes, xLAM, ToolACE, Toucan und Recherche-Verläufe, fremde Werkzeugnamen per zuordnung auf "
         "Ægis-Werkzeuge), fürs Training aufbereiten (säubern, Doppeltes/Leeres löschen, zu Langes kürzen), "
         "zeigen, Beispiele erzeugen, neue Beispiele von einem Lehrer-Modell schreiben lassen (lehrer), eigene Beispiele "
         "hinzufügen, löschen.",
         _obj({"action": {"type": "string", "enum": ["anlegen", "vorlagen", "vorlage", "mehr_erzeugen", "aus_web",
                                                     "hf_empfehlungen", "hf_suchen",
                                                     "hf_ansehen", "hf_importieren", "aufbereiten", "zeigen",
                                                     "erzeugen", "beispiele_hinzufuegen",
                                                     "importieren", "aus_quellen", "qualitaet", "bereinigen",
                                                     "erweitern", "lehrer", "lehrer_stopp", "versionen",
                                                     "version_vergleichen", "version_zurueck", "testfragen", "loeschen"]},
               "dataset": {**_STR, "description": "Name oder Kennung eines bestehenden Datensatzes"},
               "name": {**_STR, "description": "Name beim Anlegen"},
               "kind": {"type": "string", "enum": ["richtlinien", "charakter", "wissen", "schreibstil", "frei"]},
               "knowledge_bases": {**_LIST, "description": "Namen der Wissensdatenbanken als Quelle"},
               "text": {**_STR, "description": "Eingefügter Text, z. B. Richtlinien"},
               "character": {"type": "object", "description": "Bei kind=charakter: name, beschreibung, "
                             "eigenschaften (Liste), tonfall, tabus (Liste), beispiele [{frage, antwort}]"},
               "teacher": {**_STR, "description": "Lehrer-Modell: 'ohne' (Regeln), 'ollama:<tag>' (lokal) oder "
                           "'mistral:<modell>' (Cloud, nur wenn nicht sensibel)"},
               "sensitive": {"type": "boolean", "description": "Sensibel: nur ohne KI oder mit lokalem Lehrer"},
               "examples": {"type": "array", "items": {"type": "object"}, "description": "[{frage, antwort}]"},
               "replace": {"type": "boolean"},
               "umformulierungen": {"type": "integer", "description": "erweitern: Umformulierungen je Frage (0–5)"},
               "abgrenzung": {"type": "integer", "description": "erweitern: Beispiele, bei denen das Modell ehrlich "
                              "sagt, dass die Unterlagen nichts dazu sagen (0–30)"},
               "zustaendig": {**_STR, "description": "erweitern: an wen die Abgrenzung verweist, z. B. IT-Hotline"},
               "anzahl": {"type": "integer", "description": "testfragen: wie viele Beispiele als Testfragen beiseite; "
                          "hf_importieren: wie viele Zeilen (Standard 500, höchstens 50000); mehr_erzeugen: wie viele Beispiele"},
               "dateiname": {**_STR, "description": "importieren: Dateiname (bestimmt das Format: .csv, .jsonl, .md)"},
               "version": {**_STR, "description": "version_vergleichen/version_zurueck: Nummer der Version, z. B. 4; "
                           "vergleichen ohne vergleich_mit = gegen die Version davor"},
               "vergleich_mit": {**_STR, "description": "version_vergleichen: Nummer oder 'aktuell' (heutiger Stand)"},
               "methoden": {**_LIST, "description": "lehrer: neu (neue Fragen im selben Stil), schwerer (vorhandene "
                            "Fragen anspruchsvoller); leer = beides. Dazu teacher und anzahl"},
               "arten": {**_LIST, "description": "bereinigen: doppelt, aehnlich, kurz, lang, echo, geheimnis, "
                         "persoenlich, widerspruch, fastgleich, leck (Testfrage im Training), "
                         "sprache, ausreisser, format"},
               "whatsapp_kontakte": {**_LIST, "description": "Schreibstil: Namen eigener WhatsApp-Kontakte (leer = alle)"},
               "gespraeche": {**_LIST, "description": "aus_quellen: Kennungen eigener Ægis-Gespräche"},
               "vorlage": {"type": "string", "enum": list(_PRESET_KEYS),
                           "description": "vorlage: welche Vorlage (deutsch-werkzeuge = deutscher Satzbau und Tool "
                                          "Calling mit den Ægis-Werkzeugen; osint-recherche = OSINT mit erfundenen "
                                          "Personen/Firmen, Werkzeug-Abläufen und Bildern; desktop-bedienen = Mac "
                                          "und Windows sicher bedienen mit desktop_zugriff und Bildschirmen)"},
               "umfang": {"type": "string", "enum": ["kompakt", "gross", "sehr-gross"],
                          "description": "vorlage osint-recherche: kompakt (~800), gross (~3000, Standard), "
                                         "sehr-gross (~9000 Beispiele); desktop-bedienen: kompakt (~1300), gross "
                                         "(~4000, Standard), sehr-gross (~11000)"},
               "assistent": {**_STR, "description": "vorlage: Name des Assistenten in der Identitäts-Vorlage "
                             "(Standard „Ægis“)"},
               "adressen": {**_LIST, "description": "anlegen/aus_web: Webadressen (öffentliche Seiten)"},
               "bereich": {"type": "string", "enum": ["seiten", "bereich"], "description": "aus_web: nur diese "
                           "Seiten oder zusätzlich verlinkte Seiten im selben Ordner der Website"},
               "max_seiten": {"type": "integer", "description": "aus_web: höchstens so viele Seiten (1–200)"},
               "suche": {**_STR, "description": "hf_suchen: Suchbegriff auf Hugging Face, am besten englisch, z. B. "
                         "'german instruct', 'customer support', 'cybersecurity qa'"},
               "nur_deutsch": {"type": "boolean", "description": "hf_suchen: nur deutschsprachige Datensätze (Standard)"},
               "hf_datensatz": {**_STR, "description": "hf_ansehen/hf_importieren: Kennung, z. B. "
                                "'mayflowergmbh/dolly-15k_de'"},
               "ab_zeile": {"type": "integer", "description": "hf_importieren: ab dieser Zeile (für weitere Teile)"},
               "hf_teil": {**_STR, "description": "hf_ansehen/hf_importieren: Teil als 'config/split', z. B. "
                           "'func_calling/train'"},
               "zuordnung": {**_STR, "description": "hf_*: fremde Werkzeugnamen → Ægis-Werkzeuge: 'auto' oder JSON "
                             "wie {\"crawl_page\": \"fetch_webpage\", \"*\": \"auto\"}"},
               "nur_zugeordnet": {"type": "boolean", "description": "hf_importieren: nur Abläufe, deren Aufrufe alle "
                                  "einem Ægis-Werkzeug zugeordnet sind"},
               "filter": {**_STR, "description": "hf_*: nur Abläufe mit diesen Wörtern im Werkzeugnamen, z. B. 'search'"},
               "gedanken_behalten": {"type": "boolean", "description": "hf_*: <think>-Überlegungen behalten"},
               "laenge": {"type": "integer", "description": "hf_importieren: höchstens so viele Token je Beispiel "
                          "(Standard 2048, für Recherche-Verläufe 4096–16384)"},
               "als_testfragen": {"type": "boolean", "description": "hf_importieren: als Testfragen übernehmen"},
               "spalten": {"type": "object", "description": "hf_*: Spalten von Hand: {art: pair|chat|xlam|tags|"
                           "glaive, frage, antwort, verlauf, werkzeuge, aufrufe, system}"},
               "bestaetigung": _CONFIRM}, ["action"]),
         finetune_dataset, "Feintuning", available=_allowed),
    Tool("finetune_train", "Feintuning: Training",
         "Training eines lokalen Modells planen (Dauer, Passung), starten (auch zeitgesteuert oder nur am "
         "Netzteil), weitertrainieren, mehrere Varianten starten und vergleichen, Status zeigen, abbrechen, neu "
         "starten, im Lokal-Modus bereitstellen oder löschen. „beenden“ beendet ein laufendes Training vorzeitig und "
         "verschmilzt/stellt trotzdem bereit (bei einem unterbrochenen: aus dem Zwischenstand); „neu_starten“ setzt "
         "ab dem letzten Zwischenstand fort – auch, wenn ein Training hängt. „ablage“ zeigt, wo Adapter und Modell auf "
         "dem Mac bzw. Windows-PC liegen (zum Woanders-Trainieren), „aus_ordner“ übernimmt einen zurückkopierten "
         "Adapter. Ohne base_model nimmt Ægis das empfohlene Modell. "
         "„rechner“ legt fest, wo trainiert wird (Mac oder Ægis KI-Rechner mit NVIDIA); ohne Angabe nimmt der erste "
         "freie passende Rechner das Training – so laufen mehrere Trainings gleichzeitig auf Mac und PC. "
         "Ein LoRA-Modell vom Mac lässt sich auf dem PC weitertrainieren und umgekehrt (weitertrainieren mit "
         "„rechner“); fertige Modelle landen von selbst auf Mac und PC („auch_auf“ im Status). Der Status eines "
         "fertigen Trainings enthält die Bewertung, die Werkzeug-Bewertung (Tool Calling vorher/nachher), den "
         "Probelauf im Lokal-Modus und eine Beratung mit Tipps; „tipp“ setzt einen Tipp um (z. B. weitertrainieren "
         "oder mit anderen Einstellungen neu trainieren), „probelauf“ prüft das bereitgestellte Modell erneut. "
         "„zusammenfuehren“ macht aus 2–6 fertigen LoRA-Trainings desselben Basismodells (trainings) ohne neues Lernen ein Modell und "
         "prüft es an den Testfragen aller Datensätze; ohne trainings zeigt es, was sich zusammenführen lässt.",
         _obj({"action": {"type": "string", "enum": ["planen", "starten", "weitertrainieren", "varianten",
                                                     "vergleichen", "zusammenfuehren", "nachtplan", "status", "abbrechen", "neu_starten",
                                                     "beenden", "ablage", "aus_ordner",
                                                     "bereitstellen", "probelauf", "tipp", "loeschen"]},
               "dataset": _STR, "base_model": {**_STR, "description": "z. B. mistral-7b, llama3.2-3b, gemma2-2b, "
                                               "qwen3-8b, gemma3-12b; für Klickziele qwen3-vl-2b oder qwen3-vl-4b"},
               "exemplar": {**_STR, "description": "Eigenes Exemplar aus Lokale KI (Name oder Kennung, z. B. „Vera“): "
                            "das Training gehört nur ihm und ersetzt danach sein Modell. Dann kein base_model nötig."},
               "preset": {"type": "string", "enum": list(PRESETS)}, "name": _STR,
               "methode": {"type": "string", "enum": list(catalog.METHODS),
                           "description": "lora (Standard), dora (genauer, langsamer), full (nur bis 3B)"},
               "einstellungen": {"type": "object", "description": "Expertenmodus: epochs, rank, learning_rate, "
                                 "batch_size, max_seq_length, dropout, scale, warmup, patience (frühes Stoppen), "
                                 "schedule (konstant|cosinus), targets (standard|attention|alle – Standard: alle), "
                                 "optimizer (adam|adamw), weight_decay, keep_best, seed, packing (PC, Standard an), "
                                 "neftune (0–15, z. B. 5: Rauschen gegen Auswendiglernen), loraplus (0–32, z. B. 16: "
                                 "B-Matrizen lernen schneller, nur PC), quant (auto|q4_K_M|q5_K_M|q8_0: Komprimierung "
                                 "der Modelldatei; mit action „bereitstellen“ auch nachträglich), objective (sft|dpo|orpo|simpo|kto|grpo: "
                                 "Präferenztraining; orpo auch ohne Vorgänger, die übrigen mit „weitertrainieren“; kto lernt aus "
                                 "einzelnen Daumen hoch/runter; grpo = Belohnungstraining: mehrere Versuche je prüfbarer Aufgabe, ein "
                                 "Programm vergibt die Punkte, bis 4B, auch ohne Vorgänger), beta, gamma, samples (grpo: Versuche), texts (Liste von "
                                 "Wissensdatenbanken, die das Modell vor den Beispielen liest), text_passes (0.5–5, Standard 2)"},
               "version": {**_STR, "description": "mit einer festen Version des Datensatzes trainieren (Nummer)"},
               "nacht": {"type": "boolean", "description": "starten, weitertrainieren, varianten: in den Nachtplan statt sofort. nachtplan: "
                         "genannte wartende trainings hinein (true) oder heraus (false); ohne trainings zeigt es Plan und Nachtbericht"},
               "start_um": {**_STR, "description": "Startzeit, z. B. „23:00“ oder „2026-11-14 23:00“"},
               "nur_am_netzteil": {"type": "boolean", "description": "Erst starten, wenn der Mac am Netzteil hängt"},
               "dauer_minuten": {"type": "integer", "description": "Wunschdauer des Trainings in Minuten (z. B. 60, "
                                 "240, 480 für über Nacht) – Ægis rechnet die Schritte aus"},
               "schritte": {"type": "integer", "description": "Feste Zahl an Trainingsschritten (Experten)"},
               "varianten": {"type": "array", "items": {"type": "object"},
                             "description": "varianten: [{preset, method, overrides, label}] – 2 bis 6"},
               "gruppe": {**_STR, "description": "vergleichen: Kennung einer Varianten-Gruppe"},
               "trainings": {**_LIST, "description": "vergleichen, zusammenfuehren: Namen oder Kennungen von Trainings"},
               "verfahren": {"type": "array", "items": {"type": "string", "enum": ["linear", "slerp", "ties", "dare"]},
                             "description": "zusammenfuehren: linear (Durchschnitt), slerp (genau zwei), ties (verschiedene Themen), dare; "
                                            "mehrere = je ein Modell zum Vergleich; ohne Angabe das passende"},
               "anteile": {"type": "array", "items": {"type": "number"}, "description": "zusammenfuehren: Anteil je Training, z. B. [2, 1]"},
               "training": {**_STR, "description": "Name, Kennung oder Modellname eines Trainings"},
               "tipp": {**_STR, "description": "tipp: Kennung eines Tipps aus „beratung“ (z. B. lernt_noch, "
                        "auswendig, lernt_kaum, instabil, werkzeuge); ohne Angabe der erste umsetzbare"},
               "rechner": {**_STR, "description": "Wo trainiert wird: automatisch (Standard), mac, oder der Name "
                           "eines KI-Rechners (z. B. „KI-PC Büro“, „ki-rechner“)"},
               "bestaetigung": _CONFIRM}, ["action"]),
         finetune_train, "Feintuning", available=_allowed),
    Tool("finetune_autopilot", "Feintuning: Autopilot",
         "Trainiert ein lokales Modell vollautomatisch so gut wie möglich: Daten aufbereiten und prüfen, Testfragen "
         "beiseitelegen, Basismodell wählen, Lernrate, Rang und Länge mit Probeläufen suchen (Mac und PC parallel), "
         "Haupttraining, schwache Themen gezielt nachtrainieren, Präferenztraining (DPO: eigene Fehler und verfälschte "
         "Antworten als Gegenbeispiele) und am Ende den besten Stand bereitstellen. Jeder Schritt, der nicht besser "
         "macht, wird verworfen; alle Entscheidungen stehen mit Begründung im Protokoll. status zeigt Stufe, "
         "laufendes Training und Entscheidungen.",
         _obj({"action": {"type": "string", "enum": ["start", "status", "stop"]},
               "dataset": {**_STR, "description": "start: Name oder Kennung des Datensatzes"},
               "model": {**_STR, "description": "start: Basismodell (leer = Ægis wählt)"},
               "ziel": {"type": "string", "enum": ["ausgewogen", "gruendlich", "intensiv"],
                        "description": "start: wie gründlich (intensiv = maximal, oft Stunden)"},
               "dauer_minuten": {"type": "integer", "description": "start: Zeitlimit für den ganzen Lauf (0 = ohne)"},
               "praeferenzen": {"type": "boolean", "description": "start: Präferenztraining am Ende (Standard an)"},
               "suche": {"type": "boolean", "description": "start: Einstellungssuche mit Probeläufen (Standard an)"},
               "id": {**_STR, "description": "status/stop: Kennung eines Laufs (leer = alle bzw. der laufende)"},
               "bestaetigung": _CONFIRM}, ["action"]),
         finetune_autopilot, "Feintuning", available=_allowed),
    Tool("finetune_rename_model", "Lokales Modell umbenennen",
         "Gibt einem lokalen Modell einen neuen Namen, z. B. „Ægis“: Anzeigename in Lokale KI und im Chat, dazu die "
         "Ollama-Kennung (aus „Ægis“ wird „aegis“). Feingetunte Modelle; andere lokale Modelle nur für Admins. Ist "
         "das Modell im Lokal-Modus aktiv, bleibt es aktiv.",
         _obj({"modell": {**_STR, "description": "Bisherige Kennung (z. B. aegis-sicherheit:v1) oder Name des "
                          "Trainings"},
               "neuer_name": {**_STR, "description": "Neuer Anzeigename, z. B. Ægis"},
               "kennung": {**_STR, "description": "Optional: technische Kennung, sonst aus dem Namen gebildet"}},
              ["modell", "neuer_name"]),
         finetune_rename_model, "Feintuning", available=_allowed),
    Tool("finetune_tools", "Feintuning: Werkzeuge",
         "Status der Feintuning-Werkzeuge (mlx-lm) auf diesem Rechner und auf gekoppelten KI-Rechnern (PyTorch mit "
         "CUDA), installieren oder samt Trainingsgewichten entfernen (nur Administratoren).",
         _obj({"action": {"type": "string", "enum": ["status", "installieren", "entfernen"]},
               "rechner": {**_STR, "description": "installieren: Name des KI-Rechners (sonst dieser Mac)"},
               "bestaetigung": _CONFIRM}, ["action"]),
         finetune_tools, "Feintuning", available=lambda ctx: _allowed(ctx) and ctx.user.get("role") == "admin"),
]

