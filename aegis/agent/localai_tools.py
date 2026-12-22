"""Lokale KI im Chat: Status, passende Modelle, Umschalten, Herunterladen, Löschen, Tempo messen.

Dazu zwei Helfer für den Agenten-Lauf (aegis/agent/runner.py):
- ``shortcut``: Eindeutige Bitten wie „Wechsle in den lokalen Modus“ oder „Zurück zum Standard“ führt Ægis direkt
  aus – ohne Sprachmodell. So geht die Bitte, in den Lokal-Modus zu wechseln, nicht erst an den Cloud-Anbieter, und
  kleine lokale Modelle ohne Werkzeuge können trotzdem zurückschalten.
- ``lean_tools`` (aus aegis/agent/lean.py): Lokale Modelle bekommen nur die Werkzeuge, die zur Nachricht passen; den
  Rest laden sie mit ``werkzeuge_laden`` nach.
"""
from __future__ import annotations

import re
from typing import Any

from ..localai import catalog
from ..localai.service import LocalAIError, local_ai
from .tools import _INT, _STR, Tool, ToolContext, _obj

_CONFIRM = {"type": "boolean", "description": "Nur true, wenn der Nutzer genau dieser Rückfrage in seiner letzten "
                                               "Nachricht zugestimmt hat; sonst weglassen."}
_NODE = {**_STR, "description": "Optional: Rechner (Name oder Kennung aus local_ai_status), sonst dieser Rechner"}


def _admin(ctx: ToolContext) -> bool:
    return ctx.user.get("role") == "admin"


def _gb(size: int | float) -> str:
    return f"{size / 1024 ** 3:.1f} GB" if size > 1024 ** 2 else f"{size:g} GB"


async def _resolve_node(ctx: ToolContext, ref: str | None) -> dict:
    service = local_ai(ctx.core)
    nodes = await service.nodes()
    text = (ref or "").strip().lower()
    if not text or text in ("hier", "dieser rechner", "dieser mac", "mac", "lokal"):
        if text == "mac" and ctx.core.sync.devices():  # auf dem Pi meint „Mac“ den gekoppelten Mac
            mac = next((n for n in nodes if n["kind"] == "geraet"), None)
            if mac:
                return mac
        return nodes[0]
    for node in nodes:
        if text in (node["id"].lower(), node["name"].lower()) or text in node["name"].lower():
            return node
    if any(word in text for word in ("ki-rechner", "ki rechner", "windows", "pc", "anderen rechner", "andere rechner")):
        agents = [n for n in nodes if n.get("via") == "aegis"] or [n for n in nodes if n["kind"] == "rechner"]
        if agents:
            return agents[0]
    raise LocalAIError(f"Einen Rechner „{ref}“ kenne ich nicht. Bekannt: " + ", ".join(n["name"] for n in nodes))


def _verdict_line(spec: catalog.Model, verdict: dict) -> dict:
    return {"modell": spec.tag, "name": spec.name, "hersteller": spec.maker, "groesse_gb": spec.size_gb,
            "braucht_gb": verdict["need_gb"], "tempo_woerter_s": verdict["speed_tps"], "bewertung": verdict["rating"],
            "werkzeuge": spec.tools, "bilder": spec.vision, "deutsch": "★" * spec.german, "hinweis": verdict["warn"] or spec.note}


async def local_ai_status(ctx: ToolContext) -> dict:
    data = await local_ai(ctx.core).overview()
    nodes = []
    for node in data["nodes"]:
        hw = node.get("hardware") or {}
        nodes.append({"rechner": node["name"], "kennung": node["id"], "erreichbar": node["online"],
                      "art": "Ægis-Gerät über den Pi" if node.get("via") == "pi" else
                      "gekoppeltes Ægis-Gerät" if node["kind"] == "geraet" else
                      {"aegis": "Ægis KI-Rechner", "mac": "gekoppelter Mac"}.get(node.get("via"), "Ollama"),
                      "ganzer_chat_dort": bool(node.get("agent_runs")) and node["kind"] != "hier",
                      "rechnet_gerade": node.get("busy", 0),
                      "hardware": hw.get("summary", "unbekannt"), "ollama": node.get("ollama") or "läuft nicht",
                      "modelle": [m["name"] for m in node.get("models") or []],
                      "empfehlung": data["recommended"].get(node["id"]), "hinweis": node.get("error") or ""})
    choice = data.get("choice") or {}
    return {
        "modus": data["mode"], "modell": data["model"] or "keins gewählt",
        **({"modell_name": data["model_label"]} if data.get("model_label") and data["model_label"] != data["model"] else {}),
        "rechnet_auf": (data.get("target") or {}).get("name", ""),
        "rechner_wahl": {"automatisch": "automatisch (schnellster)", "verteilen": "verteilen (freiester Rechner)"}
        .get(choice.get("mode"), f"fest: {data.get('choice_name') or choice.get('node')}"),
        "ersatzrechner": choice.get("fallback", True),
        "websuche_im_lokal_modus": data["allow_web"], "nachdenken": ctx.core.get("local_think"), "rechner": nodes,
        "installiert": [{"modell": i["name"], "name": i.get("label") or i["name"], "groesse": _gb(i["size"]),
                         "quelle": i["source"], **({"kopie_von": i["copy_of"]} if i.get("copy_of") else {}),
                         "training": ("trainiert" + (f" mit {', '.join(i['datasets'])}" if i.get("datasets") else ""))
                         if i.get("trained") else "frisch (ohne Training)",
                         "auf": [n["name"] for n in i["nodes"]]} for i in data["installed"]],
        "downloads": [{"modell": d["model"], "rechner": d.get("node_name"), "status": d["status"],
                       "prozent": round(100 * d["completed"] / d["total"]) if d.get("total") else 0}
                      for d in data["downloads"]],
        "seite": "#/lokal",
    }


async def local_ai_models(ctx: ToolContext, rechner: str | None = None, alle: bool = False,
                          werkzeuge: bool = False) -> dict:
    try:
        node = await _resolve_node(ctx, rechner)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    hw = node.get("hardware") or {}
    if not hw.get("ram_gb"):
        return {"fehler": f"Für {node['name']} kenne ich die Hardware noch nicht. Unter Lokale KI den Scanner starten "
                          "oder sie eintragen."}
    rows = []
    for spec in catalog.CATALOG:
        verdict = catalog.assess(spec, hw)
        if (verdict["fits"] or alle) and (spec.tools or not werkzeuge):
            rows.append(_verdict_line(spec, verdict))
    rows.sort(key=lambda r: (-r["tempo_woerter_s"] if r["bewertung"] != "passt nicht" else 1, r["modell"]))
    best = catalog.recommend(hw)
    return {"rechner": node["name"], "hardware": hw.get("summary"), "empfehlung": best["tag"] if best else None,
            "empfehlung_grund": (f"{best['name']}: bestes Modell, das hier mindestens in Lesetempo läuft "
                                 f"(≈ {best['speed_tps']:g} Wörter/s)") if best else "",
            "modelle": rows[:24], "hinweis": "Tempo ist eine Schätzung aus der Speicherbandbreite; „Tempo messen“ misst nach."}


async def local_ai_mode(ctx: ToolContext, modus: str, modell: str | None = None) -> dict:
    if not _admin(ctx):
        return {"fehler": "Den KI-Modus schaltet ein Administrator um."}
    try:
        result = await local_ai(ctx.core).set_mode((modus or "").strip().lower(), modell, ctx.user)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    return _mode_answer(ctx, result)


async def local_ai_choose(ctx: ToolContext, rechner: str | None = None, modell: str | None = None,
                          ersatz: bool | None = None) -> dict:
    """Welcher Rechner rechnet: automatisch, verteilen oder ein fester Rechner (Mac, KI-Rechner …)."""
    if not _admin(ctx):
        return {"fehler": "Den Rechner für das lokale Modell wählt ein Administrator."}
    service = local_ai(ctx.core)
    try:
        if ersatz is not None:
            service.set_fallback(bool(ersatz), ctx.user)
        text = (rechner or "").strip().lower()
        node = ""
        if text in ("auto", "automatisch", "schnellster", "egal"):
            node = "auto"
        elif text in ("verteilen", "verteilt", "aufteilen", "beide", "alle", "lastverteilung"):
            node = "verteilen"
        elif text:
            node = (await _resolve_node(ctx, rechner))["id"]
        model = (modell or "").strip() or service.model()
        if node and node not in ("auto", "verteilen") and model:
            found = next(n for n in await service.nodes() if n["id"] == node)
            if model not in found["model_names"]:
                if modell or not found["model_names"]:
                    return {"fehler": f"„{model}“ liegt nicht auf {found['name']}. Dort liegen: "
                                      f"{', '.join(found['model_names']) or 'noch keine Modelle'}."}
                model = found["model_names"][0]  # Rechner gewählt, Modell nicht genannt: eines von dort
        if node or modell:
            await service.choose(model, ctx.user, node=node or None)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    choice = service.choice()
    out: dict[str, Any] = {"erledigt": True, "modell": service.model(), "ersatzrechner": choice["fallback"]}
    if choice["mode"] == "fest":
        name = next((n["name"] for n in await service.nodes() if n["id"] == choice["node"]), choice["node"])
        out["rechner"] = f"fest: {name}"
    else:
        out["rechner"] = "verteilen – jede Anfrage an den Rechner, der gerade am wenigsten zu tun hat" \
            if choice["mode"] == "verteilen" else "automatisch – der schnellste erreichbare Rechner"
    try:
        out["rechnet_jetzt_auf"] = (await service.target(service.model()))["name"] if service.model() else ""
    except Exception as exc:  # noqa: BLE001 – Rechner aus
        out["hinweis"] = str(exc)
    if service.mode() != "lokal":
        out["hinweis_modus"] = "Gilt, sobald der Lokal-Modus an ist."
    return out


async def local_ai_pair(ctx: ToolContext, adresse: str, code: str, name: str | None = None) -> dict:
    """Koppelt einen Ægis KI-Rechner (z. B. Windows-PC) mit Adresse und dem Code von seiner Statusseite."""
    if not _admin(ctx):
        return {"fehler": "Rechner koppelt ein Administrator."}
    try:
        result = await local_ai(ctx.core).pair_host(adresse, code, name or "", ctx.user)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    return {"erledigt": f"{result['name']} ist gekoppelt.", "rechner": result["name"], "kennung": result["id"],
            "hardware": result["summary"], "ollama_laeuft": bool((result.get("ollama") or {}).get("online")),
            "naechster_schritt": "Unter Lokale KI ein Modell auf diesen Rechner laden und ihn als Rechner wählen "
                                 "(oder „verteilen“)."}


def _own_rechner_available(ctx: ToolContext) -> bool:
    from ..rechner import eingebaut

    return _admin(ctx) and eingebaut.available()


def _own_rechner_answer(status: dict) -> dict:
    out = {"an": status["enabled"], "laeuft": status["running"], "beim_anmelden_starten": status["autostart"],
           "grafikkarte": status.get("hardware") or "", "ollama_laeuft": status["ollama"]["online"],
           "ollama_installiert": status["ollama"]["installed"], "kann_trainieren": status["training"].get("can_train"),
           "gekoppelte_geraete": status.get("clients", 0)}
    if status["running"] and not status["ollama"]["installed"]:
        out["hinweis"] = "Ollama fehlt noch – unter Einstellungen → KI-Rechner „Ollama installieren“ (oder hier fragen)."
    if status.get("separate"):
        out["hinweis_altes_programm"] = ("Das frühere eigene Programm „Ægis KI-Rechner“ ist noch installiert und "
                                         "nicht mehr nötig – das nächste Ægis-Setup entfernt es.")
    return out


async def local_ai_this_pc(ctx: ToolContext, an: bool | None = None, beim_anmelden: bool | None = None,
                           ollama: str | None = None) -> dict:
    """KI-Rechner dieses Windows-PCs (in die App eingebaut): Status, ein-/ausschalten, Autostart, Ollama."""
    service = local_ai(ctx.core)
    try:
        if ollama in ("starten", "installieren"):
            await service.own_rechner_action(f"ollama-{ollama}")
            done = "Ollama wird gestartet." if ollama == "starten" else \
                "Der Ollama-Installer wird geladen und öffnet sich gleich auf dem PC."
            return {"erledigt": done, **_own_rechner_answer(await service.own_rechner())}
        if an is None and beim_anmelden is None:
            status = await service.own_rechner()
            if not status.get("available"):
                return {"fehler": "Den eingebauten KI-Rechner gibt es nur in der Ægis-App auf einem Windows-PC."}
            return _own_rechner_answer(status)
        result = await service.set_own_rechner(an, beim_anmelden, ctx.user)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    if an is False:
        done = "Der KI-Rechner dieses PCs ist aus – Mac, Pi und iPhone rechnen nicht mehr auf diesem PC."
    elif result["running"]:
        done = "Der KI-Rechner dieses PCs läuft – der PC rechnet für Ægis, auch für Mac, Pi und iPhone."
    else:
        done = "Einstellung gespeichert, der KI-Rechner antwortet aber noch nicht (Protokoll: Ægis-Protokoll)."
    return {"erledigt": done, **_own_rechner_answer(result)}


def _mode_answer(ctx: ToolContext, result: dict) -> dict:
    from ..llm import PROVIDER_LABELS

    if result["mode"] == "lokal":
        out = {"erledigt": f"Lokal-Modus aktiv mit {result['model']}. Keine Daten gehen mehr an Cloud-Anbieter.",
               "modus": "lokal", "modell": result["model"]}
    else:
        pid = ctx.core.get("llm_provider")
        out = {"erledigt": f"Standard-Modus aktiv ({PROVIDER_LABELS.get(pid, pid)}, {ctx.core.get('llm_model')}).",
               "modus": "standard"}
    if result.get("notes"):
        out["hinweis"] = " ".join(result["notes"])
    return out


async def local_ai_download(ctx: ToolContext, modell: str, rechner: str | None = None,
                            bestaetigung: Any = None, name: str | None = None) -> dict:
    from .control import _confirm

    if not _admin(ctx):
        return {"fehler": "Modelle lädt ein Administrator herunter."}
    try:
        node = await _resolve_node(ctx, rechner)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    spec = catalog.BY_TAG.get(modell)
    size = f" ({spec.size_gb:g} GB)" if spec else ""
    verdict = catalog.assess(spec, node.get("hardware") or {}) if spec and (node.get("hardware") or {}).get("ram_gb") else None
    warn = f" Achtung: {verdict['rating_label']}." if verdict and not verdict["fits"] else ""
    named = f" als eigenes Exemplar „{name.strip()}“" if (name or "").strip() else ""
    ask = _confirm(ctx, "local_ai_download", {"modell": modell, "rechner": node["id"], "name": (name or "").strip()},
                   f"Soll ich {modell}{size} auf {node['name']}{named} herunterladen?{warn}", bestaetigung)
    if ask:
        return ask
    try:
        state = await local_ai(ctx.core).start_download(node["id"], modell, ctx.user, label=name or "")
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    if state.get("copied"):
        return {"erledigt": f"„{state['label']}“ ist angelegt ({state['as_name']}) – {modell} lag schon auf "
                            f"{node['name']}, das neue Exemplar teilt die Dateien und war sofort fertig.",
                "kennung": state["as_name"], "seite": "#/lokal"}
    return {"erledigt": f"Download von {modell}{named} auf {node['name']} gestartet. Den Fortschritt zeigt die Seite "
                        "Lokale KI.", "status": state.get("status"), "seite": "#/lokal",
            **({"kennung": state["as_name"]} if state.get("as_name") else {})}


async def _model_ref(ctx: ToolContext, text: str) -> str:
    """Modell nach Kennung oder Anzeigenamen finden („Vera-Qwen“ → vera:8b)."""
    from ..localai import models as registry

    wanted = (text or "").strip()
    names = {name for n in await local_ai(ctx.core).nodes() for name in n["model_names"]}
    if wanted in names:
        return wanted
    low = wanted.lower()
    for name in sorted(names):
        if registry.display(ctx.core, name).lower() == low or name.removesuffix(":latest") == low:
            return name
    return wanted


async def local_ai_copy(ctx: ToolContext, modell: str, name: str, rechner: str | None = None,
                        mit_training: Any = False) -> dict:
    if not _admin(ctx):
        return {"fehler": "Weitere Exemplare legt ein Administrator an."}
    node_id = ""
    if rechner:
        try:
            node_id = (await _resolve_node(ctx, rechner))["id"]
        except LocalAIError as exc:
            return {"fehler": str(exc)}
    keep = mit_training is True or str(mit_training).strip().lower() in ("true", "ja", "1")
    try:
        result = await local_ai(ctx.core).copy_model(await _model_ref(ctx, modell), name, node_id, ctx.user,
                                                     with_training=keep)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    where = ", ".join(result["nodes"] + result.get("downloading", []))
    if result.get("fresh"):
        text = (f"„{result['label']}“ ist frisch angelegt (Kennung {result['model']}, auf {where}) – aus dem "
                f"Basismodell {result['copy_of']}, ohne das Training von {modell}. Es lässt sich von vorne trainieren.")
        if result.get("downloading"):
            text += f" Das Basismodell lag dort nicht mehr und wird gerade neu geladen ({', '.join(result['downloading'])})."
    else:
        text = (f"„{result['label']}“ ist angelegt (Kennung {result['model']}, auf {where}). Das Exemplar teilt die "
                "Dateien mit dem Original und kostet keinen zusätzlichen Platz.")
        if result.get("with_training"):
            text += " Das Training des Originals ist mitkopiert" + (
                f" ({', '.join(result['datasets'])})." if result.get("datasets") else ".")
    out = {"erledigt": text, "kennung": result["model"], "seite": "#/lokal", "frisch": bool(result.get("fresh")),
           "tipp": "Unter AI Team lässt es sich einem Mitarbeiter zuweisen (Werkzeug team_mitarbeiter, lokales_modell)."}
    if result["errors"]:
        out["hinweis"] = "Nicht überall angelegt: " + "; ".join(result["errors"])
    return out


async def local_ai_rename(ctx: ToolContext, modell: str, name: str = "") -> dict:
    if not _admin(ctx):
        return {"fehler": "Modelle benennt ein Administrator um."}
    try:
        result = local_ai(ctx.core).rename_model(await _model_ref(ctx, modell), name, ctx.user)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    return {"erledigt": f"{result['model']} heißt jetzt überall „{result['label']}“ (vorher „{result['previous']}“).",
            "kennung": result["model"]}


async def local_ai_delete(ctx: ToolContext, modell: str, rechner: str | None = None, bestaetigung: Any = None) -> dict:
    from .control import _confirm

    if not _admin(ctx):
        return {"fehler": "Modelle löscht ein Administrator."}
    node_id = ""
    where = "allen Rechnern"
    if rechner:
        try:
            node = await _resolve_node(ctx, rechner)
        except LocalAIError as exc:
            return {"fehler": str(exc)}
        node_id, where = node["id"], node["name"]
    ask = _confirm(ctx, "local_ai_delete", {"modell": modell, "rechner": node_id},
                   f"Soll ich {modell} komplett von {where} löschen? Die Dateien sind danach weg; zum Nutzen müsste es "
                   "neu heruntergeladen werden.", bestaetigung)
    if ask:
        return ask
    try:
        result = await local_ai(ctx.core).delete_model(node_id, modell, ctx.user)
    except LocalAIError as exc:
        return {"fehler": str(exc)}
    text = f"{modell} ist gelöscht ({', '.join(result['removed_from'])})."
    if result.get("note"):
        text += " " + result["note"]
    return {"erledigt": text, **({"noch_auf": result["still_on"]} if result["still_on"] else {})}


async def local_ai_measure(ctx: ToolContext, modell: str | None = None, rechner: str | None = None) -> dict:
    if not _admin(ctx):
        return {"fehler": "Das Tempo misst ein Administrator."}
    service = local_ai(ctx.core)
    model = modell or service.model()
    if not model:
        return {"fehler": "Welches Modell soll ich messen?"}
    try:
        node = await _resolve_node(ctx, rechner) if rechner else await service.target(model)
        measured = await service.measure(node["id"], model)
    except (LocalAIError, Exception) as exc:  # noqa: BLE001 – LLMError, Netz
        return {"fehler": str(exc)}
    return {"modell": model, "rechner": measured["node_name"], "woerter_pro_sekunde": measured["tokens_per_second"],
            "lesen_pro_sekunde": measured["prompt_per_second"], "ladezeit_s": measured["load_seconds"]}


async def local_ai_routing(ctx: ToolContext, aktion: str = "status", frage: str | None = None) -> dict:
    """Modell-Routing: Stand, an/aus, ausprobieren, wofür sich welches Modell eignet."""
    from ..localai import routing

    aktion = (aktion or "status").strip().lower()
    if aktion in ("an", "aus"):
        if not _admin(ctx):
            return {"fehler": "Das Modell-Routing schaltet ein Administrator um."}
        ctx.core.set("local_routing", "1" if aktion == "an" else "0", ctx.user["id"])
        ctx.core.audit("lokal_routing", aktion, ctx.user)
        return {"erledigt": "Modell-Routing ist an – passt eine Frage klar besser zu einem anderen lokalen Modell, "
                            "antwortet dieses." if aktion == "an" else
                            "Modell-Routing ist aus – es antwortet immer das gewählte Modell."}
    if aktion == "testen":
        if not (frage or "").strip():
            return {"fehler": "Welche Frage soll ich zuordnen?"}
        result = await routing.explain(ctx.core, frage)
        choice = result["choice"]
        return {"frage": frage, "erkannt": result["areas"] or ["nichts Besonderes"],
                "antworten_wuerde": (choice or {}).get("label") or result["current_label"],
                "wechsel": bool(choice), "grund": (choice or {}).get("reason", ""),
                "rangliste": [{"modell": r["label"], "passt": f"{round(r['score'] * 100)} %", "bereich": r["area"]}
                              for r in result["ranking"]], "routing_an": result["enabled"]}
    profiles = await routing.overview(ctx.core)
    return {"routing_an": ctx.core.get_bool("local_routing"),
            "modelle": [{"modell": p["label"], "kennung": p["model"],
                         "staerken": [d["label"] for d in p["domains"]] or ["allgemein"],
                         "trainiert_mit": [f"{d['name']} ({d['examples']} Beispiele)" for d in p["datasets"]],
                         "ki_team": p["team"]} for p in profiles]}


async def local_ai_sync(ctx: ToolContext, aktion: str = "anzeigen", modell: str | None = None,
                        modus: str | None = None) -> dict:
    """Modelle angleichen: alle Geräte haben dieselben lokalen Modelle und Trainings (2026-12-01)."""
    from ..localai import angleich as mirror

    service = local_ai(ctx.core)
    if aktion != "anzeigen" and not _admin(ctx):
        return {"fehler": "Modelle angleichen stellt ein Administrator ein."}
    try:
        if aktion == "modus":
            if modus not in mirror.MODES:
                return {"fehler": "Modus: auto (im Hintergrund holen), fragen (nur anbieten) oder aus."}
            ctx.core.set("local_mirror", modus, ctx.user["id"])
            ctx.core.audit("lokal_angleichen_modus", modus, ctx.user)
        elif aktion == "holen" and modell:
            ref = await _model_ref(ctx, modell)
            result = await service.angleich.fetch(ref or modell, ctx.user)
            if result.get("status") == "schon_da":
                return {"erledigt": f"{modell} liegt schon auf {service.device_label()}."}
            return {"erledigt": f"{result['label']} " + ("ist jetzt auch hier." if result["status"] == "fertig"
                                                          else f"wird auf {service.device_label()} geladen.")}
        elif aktion in ("holen", "alle"):
            result = await service.angleich.fetch_all(ctx.user)
            return {"geholt": [r["label"] for r in result["started"]],
                    "nicht_geholt": [f"{s['label']}: {s['reason']}" for s in result["skipped"]]}
        elif aktion == "trainings":
            done = await ctx.core.finetune.sync_trainings(force=True) if ctx.core.finetune else []
            status = ctx.core.finetune.training_status() if ctx.core.finetune else []
            return {"uebernommen": [d["model"] for d in done],
                    "trainings": [{"modell": t["model"], "training": t["dataset"] or t["name"],
                                   "trainiert_auf": t["trained_on"], "hier": t["here"], "stand": t["status"],
                                   "liegt_auf_dem_pi": t.get("on_pi", False),
                                   **({"prozent": t["progress"]} if t.get("progress") is not None else {}),
                                   **({"fehler": t["error"]} if t["error"] else {})} for t in status]}
    except (LocalAIError, ValueError) as exc:
        return {"fehler": str(exc)}
    plan = await service.angleich.plan(fresh=True)
    trainings = [t for t in (ctx.core.finetune.training_status() if ctx.core.finetune else []) if not t["here"]
                 and not any(m["name"] == t["model"] for m in plan["missing"])]
    text = mirror.text(plan)
    if trainings:
        text += "\nTrainings, die hier noch fehlen: " + ", ".join(
            f"{t['model']} ({t['dataset'] or t['name']}, trainiert auf {t['trained_on']})" for t in trainings)
    return {"zusammenfassung": text, "modus": plan["mode"], "geraet": plan["device"],
            "fehlt": [{"modell": m["name"], "name": m["label"], "art": m["kind"], "auf": m["on"],
                       **({"hinweis": m["reason"]} if m["reason"] else {})} for m in plan["missing"]],
            "link": f"{ctx.core.base_url()}/#/lokal"}


LOCAL_TOOLS = [
    Tool("local_ai_angleichen", "Modelle auf allen Geräten gleich halten",
         "Modelle angleichen: Mac, PC und Pi haben dieselben lokalen Modelle. Was ein Gerät lädt oder als Exemplar "
         "anlegt, holt jedes andere Gerät im Hintergrund nach (Modus auto), bietet es nur an (fragen) oder nicht (aus); "
         "trainierte Exemplare bekommen überall das neueste Training. aktion anzeigen = was auf DIESEM Gerät fehlt, "
         "holen (mit modell = nur dieses, ohne = alle), modus (auto|fragen|aus, gilt je Gerät), trainings = Stand der "
         "Trainings und fehlende sofort übernehmen.",
         _obj({"aktion": {"type": "string", "enum": ["anzeigen", "holen", "alle", "modus", "trainings"]},
               "modell": {**_STR, "description": "Kennung oder Name des Modells (für holen)"},
               "modus": {"type": "string", "enum": ["auto", "fragen", "aus"]}}),
         local_ai_sync, "Lokale KI"),
    Tool("local_ai_routing", "Modell-Routing lokaler Modelle",
         "Modell-Routing: Ægis wählt für jede Frage das lokale Modell, das nach seinen Trainingsdaten, seinem Namen und "
         "seinem Einsatz im KI-Team am besten passt (z. B. das auf Mac & Windows trainierte statt des Code-Modells). "
         "aktion status = wofür sich welches Modell eignet, testen = welches Modell eine Frage beantworten würde, an/aus "
         "= Routing schalten (nur Administratoren).",
         _obj({"aktion": {"type": "string", "enum": ["status", "testen", "an", "aus"]},
               "frage": {**_STR, "description": "Beispielfrage für aktion testen"}}),
         local_ai_routing, "Lokale KI"),
    Tool("local_ai_status", "Lokale KI: Überblick",
         "Zeigt den KI-Modus (Standard = Cloud-Anbieter, Lokal = Modell auf eigenem Rechner), das lokale Modell, die "
         "Rechner mit Hardware, Ollama-Status, installierte Modelle und laufende Downloads.",
         _obj({}), local_ai_status, "Lokale KI"),
    Tool("local_ai_models", "Lokale KI: passende Modelle",
         "Welche lokalen Sprachmodelle passen zur Hardware eines Rechners und wie schnell laufen sie (Wörter je "
         "Sekunde, geschätzt)? Mit Empfehlung.",
         _obj({"rechner": _NODE, "alle": {"type": "boolean", "description": "Auch Modelle, die nicht passen"},
               "werkzeuge": {"type": "boolean", "description": "Nur Modelle, die Werkzeuge nutzen können"}}),
         local_ai_models, "Lokale KI"),
    Tool("local_ai_mode", "KI-Modus umschalten",
         "Schaltet zwischen Standard (Cloud-Anbieter) und Lokal (eigenes Modell, keine Daten verlassen das Haus) um. "
         "Optional mit Modell (Ollama-Kennung, z. B. qwen3:8b). Nur Administratoren.",
         _obj({"modus": {"type": "string", "enum": ["lokal", "standard"]},
               "modell": {**_STR, "description": "Optional: Ollama-Kennung des lokalen Modells"}}, ["modus"]),
         local_ai_mode, "Lokale KI", available=_admin),
    Tool("local_ai_choose", "Rechner für das lokale Modell wählen",
         "Legt fest, welcher Rechner das lokale Modell ausführt: „automatisch“ (schnellster erreichbarer), "
         "„verteilen“ (jede Anfrage an den Rechner, der gerade am wenigsten zu tun hat – Mac und KI-Rechner rechnen "
         "parallel) oder ein fester Rechner (Name, z. B. „Mac“, „PC“ oder der KI-Rechner). Ist ein anderes Gerät mit "
         "Ægis fest gewählt (z. B. der PC, während man am Mac arbeitet), läuft dort der ganze Chat: Datenbanken, "
         "Werkzeuge und Nachdenken auf dem PC, zurück kommt nur die Antwort. Optional Modell und ob ein "
         "Ersatzrechner einspringt, wenn der gewählte aus ist. Nur Administratoren.",
         _obj({"rechner": {**_STR, "description": "automatisch | verteilen | Name oder Kennung eines Rechners"},
               "modell": {**_STR, "description": "Optional: Ollama-Kennung"},
               "ersatz": {"type": "boolean", "description": "Optional: Ersatzrechner mit demselben Modell erlauben"}}),
         local_ai_choose, "Lokale KI", available=_admin),
    Tool("local_ai_pair", "Ægis KI-Rechner koppeln",
         "Koppelt einen PC mit dem Ægis KI-Rechner (in der Windows-App eingebaut) als weiteren Rechner für lokale Modelle: "
         "Adresse (z. B. 192.168.178.40 oder pc.tail1234.ts.net) und den 8-stelligen Code von der Statusseite des "
         "PCs. Nur Administratoren.",
         _obj({"adresse": _STR, "code": _STR, "name": {**_STR, "description": "Optional: Anzeigename"}},
              ["adresse", "code"]),
         local_ai_pair, "Lokale KI", available=_admin),
    Tool("local_ai_this_pc", "KI-Rechner dieses PCs",
         "Nur in der Ægis-App auf einem Windows-PC: Der KI-Rechner ist eingebaut (kein eigenes Programm). Zeigt, ob er "
         "läuft, schaltet ihn ein oder aus (an), legt fest, ob er beim Anmelden startet (beim_anmelden), und startet "
         "oder installiert Ollama (ollama). Ohne Angaben: nur Status. Nur Administratoren.",
         _obj({"an": {"type": "boolean", "description": "Optional: KI-Rechner ein (true) oder aus (false)"},
               "beim_anmelden": {"type": "boolean", "description": "Optional: beim Anmelden an Windows starten"},
               "ollama": {"type": "string", "enum": ["starten", "installieren"],
                          "description": "Optional: Ollama starten oder installieren"}}),
         local_ai_this_pc, "Lokale KI", available=_own_rechner_available),
    Tool("local_ai_download", "Lokales Modell herunterladen",
         "Lädt ein lokales Modell (Ollama-Kennung) auf einen Rechner. Mit name entsteht ein eigenes Exemplar mit diesem "
         "Namen – so lässt sich dasselbe Modell mehrmals laden (liegt es schon da, ist das eine Kopie in Sekunden). "
         "Fragt vorher nach. Nur Administratoren.",
         _obj({"modell": _STR, "rechner": _NODE, "bestaetigung": _CONFIRM,
               "name": {**_STR, "description": "Optional: Name des eigenen Exemplars, z. B. „Vera-Qwen“"}}, ["modell"]),
         local_ai_download, "Lokale KI", available=_admin),
    Tool("local_ai_copy", "Lokales Modell noch einmal anlegen",
         "Legt von einem installierten lokalen Modell ein weiteres Exemplar mit eigenem Namen an (z. B. eins je "
         "KI-Mitarbeiter). Teilt die Dateien, dauert Sekunden, kostet keinen Platz. Ist das Modell feingetunt, entsteht "
         "das neue Exemplar standardmäßig FRISCH aus dem Basismodell (ohne Training, zum Neuanfangen); nur mit "
         "mit_training=true wird das Training mitkopiert. Nur Administratoren.",
         _obj({"modell": {**_STR, "description": "Kennung oder Name des vorhandenen Modells"},
               "name": {**_STR, "description": "Name des neuen Exemplars"}, "rechner": _NODE,
               "mit_training": {"type": "boolean", "description": "Nur true, wenn der Nutzer ausdrücklich eine Kopie MIT "
                                "dem bisherigen Training will. Standard: frisch ohne Training."}},
              ["modell", "name"]),
         local_ai_copy, "Lokale KI", available=_admin),
    Tool("local_ai_rename", "Lokales Modell umbenennen",
         "Gibt einem lokalen Modell einen neuen Namen, der überall in Ægis erscheint (Lokale KI, Chat, KI-Team). Die "
         "Ollama-Kennung bleibt. Leerer Name = zurück zum Katalognamen. Nur Administratoren.",
         _obj({"modell": {**_STR, "description": "Kennung oder bisheriger Name"}, "name": _STR}, ["modell"]),
         local_ai_rename, "Lokale KI", available=_admin),
    Tool("local_ai_delete", "Lokales Modell löschen",
         "Löscht ein lokales Modell komplett von einem oder allen Rechnern. Fragt vorher nach. Nur Administratoren.",
         _obj({"modell": _STR, "rechner": _NODE, "bestaetigung": _CONFIRM}, ["modell"]),
         local_ai_delete, "Lokale KI", available=_admin),
    Tool("local_ai_measure", "Tempo eines lokalen Modells messen",
         "Misst, wie viele Wörter je Sekunde ein lokales Modell auf einem Rechner schafft. Nur Administratoren.",
         _obj({"modell": _STR, "rechner": _NODE}), local_ai_measure, "Lokale KI", available=_admin),
]


# --- Tiefenrecherche (stundenlang mit dem lokalen Modell, immer zu einer OSINT-Recherche) ---------------------------
def _osint_ok(ctx: ToolContext) -> bool:
    from ..osint import service as osint

    return osint.allowed(ctx.core, ctx.user)


def _research_line(item: dict) -> dict:
    counts = item["counts"]
    return {"id": item["id"], "recherche": item["case_id"], "gegenstand": item.get("case_target", ""),
            "frage": item["question"], "status": item["status_label"],
            "fortschritt": f"{item['used_minutes']:.0f} von {item['budget_minutes']} Minuten",
            "teilfragen": f"{counts['answered']} von {counts['questions']} bearbeitet", "suchen": counts["searches"],
            "seiten_gelesen": counts["pages"], "funde": counts["notes"], "quellen": counts["sources"],
            "gerade": item["current"],
            "link": f"#/recherche/{item['case_id']}"}


def _latest_case(ctx: ToolContext) -> str:
    from ..osint import service as osint

    cases = [c for c in osint.list_cases(ctx.core, ctx.user, limit=10)
             if c["kind"] in ("company", "domain", "personcheck") and c["status"] != "laeuft"]
    return cases[0]["id"] if cases else ""


async def deep_research(ctx: ToolContext, recherche: str | None = None, frage: str | None = None,
                        minuten: int | None = None) -> dict:
    from ..localai.research import ResearchError, research

    case_id = (recherche or "").strip() or _latest_case(ctx)
    if not case_id:
        return {"fehler": "Die Tiefenrecherche hängt an einer OSINT-Recherche. Prüfe zuerst die Firma, Domain oder "
                          "Person (osint_company, osint_domain, osint_person) – mit tiefenrecherche_minuten startet "
                          "sie danach von selbst."}
    try:
        item = research(ctx.core).start(ctx.user, case_id, frage or "", int(minuten or 60),
                                        channel=getattr(ctx, "channel", "") or "chat")
    except ResearchError as exc:
        return {"fehler": str(exc)}
    waiting = research(ctx.core).running not in (None, item["id"])
    return {"gestartet": _research_line(item),
            "hinweis": ("Die Tiefenrecherche läuft im Hintergrund mit der lokalen KI und baut auf der Recherche zu "
                        f"{item.get('case_target') or 'diesem Gegenstand'} auf" +
                        (" – sie beginnt, sobald die laufende fertig ist" if waiting else "") +
                        f". Zeitbudget {item['budget_minutes']} Minuten. Ægis meldet sich, wenn der Bericht fertig ist; "
                        "er erscheint in der Recherche und im PDF. Stoppen mit „Tiefenrecherche beenden“.")}


async def deep_research_status(ctx: ToolContext, id: str | None = None) -> dict:
    from ..localai.research import ResearchError, research

    service = research(ctx.core)
    if id:
        try:
            item = service.get(id, ctx.user)
        except ResearchError as exc:
            return {"fehler": str(exc)}
        sources = {s["n"]: s["url"] for s in item["sources"]}
        return {"recherche": _research_line(item), "plan": [f"{p['q']} ({p['status']})" for p in item["plan"]],
                "letzte_schritte": [entry["text"] for entry in item["log"][-8:]],
                "neueste_funde": [f"{n['text']} [{n['src']}] {sources.get(n['src'], '')}".strip()
                                  for n in item["notes"][-12:]],
                "bericht_fertig": bool(item["report"]),
                "hinweis": "Die Funde stehen schon jetzt als Zwischenstand in der Recherche und im PDF – nenne die "
                           "wichtigsten mit Quelle, wenn der Nutzer nach dem Stand fragt."}
    items = service.list(ctx.user, limit=10)
    return {"recherchen": [_research_line(i) for i in items], "bereit": service.ready() or "ja"}


async def deep_research_stop(ctx: ToolContext, id: str | None = None, verwerfen: bool = False) -> dict:
    from ..localai.research import ResearchError, research

    service = research(ctx.core)
    if not id:
        open_items = [i for i in service.list(ctx.user, limit=20) if i["status"] in ("laeuft", "wartet")]
        if not open_items:
            return {"fehler": "Es läuft gerade keine Tiefenrecherche."}
        id = open_items[0]["id"]
    try:
        item = service.stop(id, ctx.user, cancel=bool(verwerfen))
    except ResearchError as exc:
        return {"fehler": str(exc)}
    return {"erledigt": ("Die Tiefenrecherche wird verworfen." if verwerfen else
                         "Die Suche endet jetzt – der Bericht aus dem bisherigen Stand wird geschrieben."),
            "recherche": _research_line(item)}


async def deep_research_report(ctx: ToolContext, id: str | None = None) -> dict:
    from ..localai.research import ResearchError, research

    service = research(ctx.core)
    if not id:
        items = [i for i in service.list(ctx.user, limit=20) if i["status"] != "abgebrochen"]
        done = [i for i in items if i["status"] == "fertig"] or [i for i in items if i["counts"]["notes"]]
        if not done:
            return {"fehler": "Es gibt noch keinen Bericht und noch keine Funde."}
        id = done[0]["id"]
    try:
        item = service.get(id, ctx.user)
    except ResearchError as exc:
        return {"fehler": str(exc)}
    text = item["report"] or item["draft"]
    if not text:
        return {"fehler": "Die Tiefenrecherche hat noch keine Funde notiert.", "recherche": _research_line(item)}
    return {"bericht": text[:14000], "gekuerzt": len(text) > 14000, "link": f"#/recherche/{item['case_id']}",
            "zwischenstand": not item["report"],
            "hinweis": ("Gib den Bericht zusammengefasst oder vollständig wieder, mit den Quellen als Links. Er steht "
                        "auch in der Recherche und im PDF-Bericht der Recherche.") if item["report"] else
                       ("Die Tiefenrecherche läuft noch bzw. hat keinen fertigen Bericht – das ist der Zwischenstand mit "
                        "allen bisherigen Funden. Gib die wichtigsten mit Quelle wieder und sage, dass es ein "
                        "Zwischenstand ist.")}


RESEARCH_TOOLS = [
    Tool("deep_research", "OSINT: Tiefenrecherche starten",
         "Hängt an eine fertige OSINT-Recherche (Firma, Domain, Person) eine lange, selbstständige Internetrecherche "
         "mit der lokalen KI (Minuten bis Stunden): Sie beginnt mit dem, was die Prüfung schon weiß, bildet "
         "Teilfragen, sucht viel, liest Seiten vollständig und schreibt einen Bericht mit Quellen, der in der "
         "Recherche und im PDF erscheint. Ohne Kennung nimmt sie die neueste Recherche. Für eine neue Prüfung "
         "stattdessen osint_company/osint_domain/osint_person mit tiefenrecherche_minuten aufrufen.",
         _obj({"recherche": {**_STR, "description": "Kennung der OSINT-Recherche (Fallnummer)"},
               "frage": {**_STR, "description": "Optional: Leitfrage, z. B. „Gibt es Hinweise auf Zahlungsprobleme?“"},
               "minuten": {**_INT, "description": "Zeitbudget in Minuten (5 bis 720, Standard 60)"}}),
         deep_research, "OSINT", available=_osint_ok),
    Tool("deep_research_status", "OSINT: Stand der Tiefenrecherche",
         "Zeigt laufende und fertige Tiefenrecherchen oder den Stand einer bestimmten (Plan, letzte Schritte).",
         _obj({"id": _STR}), deep_research_status, "OSINT", available=_osint_ok),
    Tool("deep_research_stop", "OSINT: Tiefenrecherche beenden",
         "Beendet eine laufende Tiefenrecherche: Standard = jetzt den Bericht aus dem bisherigen Stand schreiben; "
         "verwerfen=true bricht ohne Bericht ab.",
         _obj({"id": _STR, "verwerfen": {"type": "boolean"}}), deep_research_stop, "OSINT", available=_osint_ok),
    Tool("deep_research_report", "OSINT: Bericht der Tiefenrecherche",
         "Liefert den Bericht einer Tiefenrecherche (Standard: der neueste) – läuft sie noch, den Zwischenstand mit "
         "allen bisherigen Funden und Quellen.",
         _obj({"id": _STR}), deep_research_report, "OSINT", available=_osint_ok),
]
LOCAL_TOOLS += RESEARCH_TOOLS


# --- Direkt ausführen, ohne Sprachmodell ----------------------------------------------------------------------
_VERB = re.compile(r"\b(wechs[el]\w*|schalt\w*|geh\w*|stell\w*|aktivier\w*|nutz\w*|verwend\w*|benutz\w*|mach\w*|"
                   r"start\w*|zurück|switch|deaktivier\w*|beend\w*|verlass\w*|arbeite\w*|lauf\w*)\b", re.I)
_LOCAL = re.compile(r"\blokal\w*|\boffline\b|\bauf\s+(?:dem|meinem)\s+(?:mac|rechner)\b", re.I)
_STANDARD = re.compile(r"\b(standard\w*|cloud|normal\w*)\b", re.I)
_MISTRAL = re.compile(r"\bmistral\b", re.I)  # „zurück zu Mistral“ = Standard; „Mistral Small lokal“ = Lokal
_OFF = re.compile(r"\b(aus|beend\w*|verlass\w*|deaktivier\w*|abschalt\w*|ausschalt\w*)\b", re.I)
_TAG = re.compile(r"\b([a-z][\w.\-]*:[\w.\-]+)\b", re.I)


def parse_switch(text: str) -> tuple[str, str] | None:
    """(„lokal“|„standard“, Modell) für eine eindeutige Umschalt-Bitte – sonst None (dann entscheidet das Modell)."""
    clean = " ".join((text or "").split())
    if not clean or len(clean) > 140 or clean.rstrip().endswith("?") or not _VERB.search(clean):
        return None
    if re.search(r"\b(was|wie|warum|wieso|welche\w*|erklär\w*|kannst du)\b", clean, re.I):
        return None
    if re.search(r"recherch|such|durchforst|research", clean, re.I):  # „Starte eine lokale Tiefenrecherche …“
        return None
    local = bool(_LOCAL.search(clean))
    standard = bool(_STANDARD.search(clean)) or (not local and bool(_MISTRAL.search(clean)))
    if local and not standard:
        if _OFF.search(clean) and re.search(r"lokal\w*\s+modus", clean, re.I):
            return "standard", ""
        tag = _TAG.search(clean)
        model = tag.group(1) if tag else ""
        if not model:
            low = clean.lower()
            model = next((m.tag for m in catalog.CATALOG if m.name.lower() in low), "")
        return "lokal", model
    if standard and not local:
        return "standard", ""
    return None


async def shortcut(ctx: ToolContext, text: str) -> dict | None:
    """Führt eine eindeutige Umschalt-Bitte aus. Liefert {text, step} oder None."""
    parsed = parse_switch(text)
    if not parsed:
        return None
    mode, model = parsed
    service = local_ai(ctx.core)
    if mode == service.mode() and (not model or model == service.model()):
        return {"text": f"Ægis arbeitet schon im **{'Lokal' if mode == 'lokal' else 'Standard'}-Modus**"
                        + (f" mit **{service.model()}**." if mode == "lokal" else "."), "ok": True}
    output = await local_ai_mode(ctx, mode, model or None)
    if output.get("fehler"):
        return {"text": f"Das geht gerade nicht: {output['fehler']}", "ok": False, "output": output}
    if mode == "lokal":
        overview_target = ""
        try:
            target = await service.target(service.model())
            overview_target = f" auf **{target['name']}**"
        except Exception:  # noqa: BLE001
            pass
        web = "" if ctx.core.get_bool("local_allow_web") else " Die Websuche ist im Lokal-Modus aus."
        reply = (f"Erledigt – ich arbeite jetzt im **Lokal-Modus** mit **{service.model()}**{overview_target}. "
                 f"Ab sofort verlässt kein Text mehr das Haus.{web}\n\nZurück geht es mit „Wechsle zum Standard-Modus“.")
    else:
        reply = f"Erledigt – zurück im **Standard-Modus**. {output['erledigt'].removeprefix('Standard-Modus aktiv ')}"
    if output.get("hinweis"):
        reply += f"\n\n{output['hinweis']}"
    return {"text": reply, "ok": True, "output": output}


# --- Schlanke Werkzeugauswahl für lokale Modelle: aegis/agent/lean.py ---------------------------------------------
def lean_tools(tools: list[Tool], text: str, history: str = "", knowledge: bool = True) -> list[Tool]:
    from .lean import lean_tools as pick  # spät importiert: lean.py braucht tools.py, das diese Datei lädt

    return pick(tools, text, history, knowledge)
