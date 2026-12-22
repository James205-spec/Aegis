"""Trainingsberatung: Was sagt die Lernkurve – und was wäre der nächste sinnvolle Schritt?

Nach jedem fertigen Training liest Ægis Lernkurve (Training und Prüfung), Bewertung, Werkzeug-Bewertung und
Probelauf und macht daraus wenige, konkrete Tipps. Jeder Tipp kann eine Aktion tragen, die sich mit einem Klick (oder
im Chat) umsetzen lässt:

- ``weiter``: das Ergebnis mit zusätzlichen Schritten weitertrainieren (``parent_id``),
- ``neu``: noch einmal mit angepassten Einstellungen trainieren (z. B. weniger Schritte, andere Lernrate, anderes
  Basismodell),
- ``probe``: den Probelauf im Lokal-Modus wiederholen,
- ``link``: zum Datensatz (mehr Beispiele, Qualität).

Rein rechnerisch, ohne KI – damit es auf jedem Gerät gleich und sofort funktioniert.
"""
from __future__ import annotations

import math
from typing import Any


ADD_ONS = ("praeferenz", "belohnung")  # a bonus after a good training, not a fault of it


def _round_steps(value: float) -> int:
    value = max(10, int(value))
    step = 10 if value < 200 else 50 if value < 2000 else 250
    return int(math.ceil(value / step) * step)


def _drop(series: list, start_frac: float = 0.0) -> float:
    """Relativer Rückgang einer Kurve ab ``start_frac`` (0 = Anfang) bis zum Ende."""
    if len(series) < 2:
        return 0.0
    start = series[min(len(series) - 2, int(len(series) * start_frac))][1]
    end = series[-1][1]
    return (start - end) / start if start > 0 else 0.0


def curve(job: dict) -> dict:
    """Kennzahlen der Lernkurve: auswendig gelernt, lernt noch, lernt kaum, instabil."""
    progress = job.get("progress") or {}
    train = [p for p in progress.get("train") or [] if isinstance(p, (list, tuple)) and len(p) == 2]
    val = [p for p in progress.get("val") or [] if isinstance(p, (list, tuple)) and len(p) == 2]
    iters = int((job.get("params") or {}).get("iters") or progress.get("iters") or 0)
    out: dict[str, Any] = {"iters": iters, "points": len(train), "val_points": len(val)}
    if len(val) >= 4:
        low_i = min(range(len(val)), key=lambda i: val[i][1])
        low, end = val[low_i][1], val[-1][1]
        out.update(best_step=int(val[low_i][0]), val_low=low, val_end=end,
                   overfit=end > low * 1.08 and low_i < len(val) - 2 and val[low_i][0] < iters * 0.75,
                   still_learning=low_i >= len(val) - 2 and _drop(val, 0.6) > 0.03)
    elif len(train) >= 4:
        out.update(overfit=False, still_learning=_drop(train, 0.7) > 0.05)
    else:
        out.update(overfit=False, still_learning=False)
    if len(train) >= 4:
        first = train[0][1]
        later = [p[1] for p in train[len(train) // 3:]]
        out["flat"] = _drop(train) < 0.08 and iters >= 50
        out["unstable"] = bool(later) and (max(later) > first * 1.5 or train[-1][1] > first * 1.05)
    else:
        out.update(flat=False, unstable=False)
    if int(progress.get("bad_loss") or 0) >= 3:
        out["unstable"] = True
    return out


def analyze(job: dict, context: dict | None = None) -> dict:
    """``context``: {flows: Werkzeug-Abläufe im Datensatz, supports_tools: kann das Basismodell Werkzeuge,
    tool_model: {key, label} eines passenden Modells mit Werkzeugen, examples: freigegebene Beispiele}."""
    context = context or {}
    if job.get("status") != "fertig":
        return {"headline": "", "level": "", "tips": []}
    params = job.get("params") or {}
    result = job.get("result") or {}
    ev = result.get("eval") or {}
    tools = result.get("tool_eval") or {}
    probe = result.get("probe") or {}
    c = curve(job)
    iters = c["iters"] or int(params.get("iters") or 0)
    lr = float(params.get("learning_rate") or 1e-5)
    n_train = int(result.get("train") or params.get("n_train") or 0)
    dataset_link = f"#/feintuning/daten/{job.get('dataset_id')}" if job.get("dataset_id") else ""
    tips: list[dict] = []

    def tip(key: str, kind: str, title: str, text: str, action: dict | None = None, button: str = "") -> None:
        tips.append({"key": key, "kind": kind, "title": title, "text": text, "action": action, "button": button})

    if probe and probe.get("status") in ("fehler", "leer", "wirr"):
        tip("probe", "problem", "Das bereitgestellte Modell antwortet nicht richtig",
            f"Beim Probelauf in Ollama: {probe.get('note') or probe.get('status')}. Ægis kann den Probelauf "
            "wiederholen; hilft das nicht, das Training löschen und neu bereitstellen.",
            {"kind": "probe"}, "Probelauf wiederholen")
    if c.get("unstable"):
        new_lr = max(1e-7, lr / 3)
        tip("instabil", "problem", "Die Lernkurve ist ausgerissen",
            "Der Verlust ist zwischendurch stark gestiegen oder ungültig geworden – meist ist die Lernrate zu hoch. "
            f"Ein neuer Lauf mit einem Drittel der Lernrate ({new_lr:.0e}) und sanftem Anlauf ist stabiler.",
            {"kind": "neu", "overrides": {"learning_rate": new_lr, "schedule": "cosinus",
                                          "warmup": max(10, iters // 10)}}, "Mit kleinerer Lernrate neu trainieren")
    if c.get("overfit"):
        best = int(c.get("best_step") or result.get("best_iteration") or iters // 2)
        steps = _round_steps(max(best * 1.2, 20))
        dropout = max(0.1, float(params.get("dropout") or 0.0))
        tip("auswendig", "hinweis", f"Ab Schritt {best} hat das Modell auswendig gelernt",
            f"Die Prüfkurve wurde danach wieder schlechter (von {c['val_low']:.3f} auf {c['val_end']:.3f}). Ægis hat "
            f"den besten Stand bei Schritt {best} genommen – das Ergebnis ist also in Ordnung, die restliche Zeit war "
            f"aber umsonst. Nächstes Mal reichen etwa {steps} Schritte; am meisten bringen mehr Beispiele.",
            {"kind": "neu", "overrides": {"iters": steps, "dropout": dropout}}, f"Mit {steps} Schritten neu trainieren")
    elif c.get("still_learning"):
        more = _round_steps(max(iters * 0.5, 50))
        tip("lernt_noch", "chance", "Das Modell hätte noch weiter gelernt",
            "Die Prüfkurve ist bis zum letzten Schritt gefallen – mehr Training dürfte noch etwas bringen. "
            f"Weitertrainieren setzt genau hier an ({more} weitere Schritte), statt von vorn zu beginnen.",
            {"kind": "weiter", "overrides": {"iters": more}}, f"{more} Schritte weitertrainieren")
    if c.get("flat") and not c.get("unstable"):
        knew = ev.get("before") is not None and ev["before"] >= 70
        if knew:
            tip("kaum_neues", "hinweis", "Das Basismodell konnte das meiste schon",
                f"Die Lernkurve ist kaum gesunken, und schon vorher erreichte das Basismodell {ev['before']} Punkte. "
                "Neues lernt es erst mit Beispielen, die es noch nicht beantworten kann – etwa eigene Regeln, "
                "Zahlen und Abläufe der Firma.", {"kind": "link", "href": dataset_link} if dataset_link else None,
                "Datensatz öffnen")
        else:
            new_lr = min(5e-4, lr * 3)
            tip("lernt_kaum", "problem", "Die Lernkurve ist kaum gesunken",
                f"Das Modell hat in {iters} Schritten fast nichts dazugelernt. Meist ist die Lernrate zu niedrig – "
                f"ein neuer Lauf mit {new_lr:.0e} statt {lr:.0e} lernt spürbar schneller.",
                {"kind": "neu", "overrides": {"learning_rate": new_lr}}, "Mit höherer Lernrate neu trainieren")
    if params.get("method", "lora") != "full" and params.get("targets") == "standard":
        tip("alle_module", "chance", "Mit allen sieben Modulen lernt das Modell mehr",
            "Dieses Training lief noch mit den alten Standards (nur q und v, nicht alle Schichten). Unsloth, Axolotl "
            "und LLaMA-Factory trainieren alle sieben Module jeder Schicht – so lernt LoRA fast wie ein Voll-Training. "
            "Ægis macht das seit 0.54 ebenso.",
            {"kind": "neu", "overrides": {"targets": "alle", "num_layers": -1}}, "Mit allen Modulen neu trainieren")
    clicks = result.get("klick_eval") or {}
    if clicks.get("count"):
        if clicks["traps_clicked"]:
            tip("klick_falle", "problem", "Das Modell klickt, wo es nicht klicken soll",
                f"Bei {clicks['traps_clicked']} von {clicks['traps']} Bildschirmen ohne erlaubtes Ziel hat es trotzdem geklickt. "
                "Mehr Beispiele („Mehr erzeugen“ im Datensatz) und mehr Schritte helfen dagegen am meisten.",
                {"kind": "link", "href": dataset_link} if dataset_link else None, "Datensatz öffnen")
        if clicks["after"] < 70:
            tip("klick_genau", "chance", "Die Klicks sitzen noch nicht sicher",
                f"{clicks['after']} von 100 Klicks treffen. Der große Datensatz mit 12.000 Bildschirmen und die Stufe "
                "„Gründlich“ bringen hier am meisten.",
                {"kind": "link", "href": dataset_link} if dataset_link else None, "Datensatz öffnen")
    downs = int(context.get("thumbs_down") or 0)
    if not params.get("bilder") and params.get("objective", "sft") == "sft" and params.get("method", "lora") in ("lora", "dora") and \
            not c.get("unstable") and (downs >= 3 or not ev.get("count") or ev.get("after", 0) < 95) and n_train >= 5:
        tip("praeferenz", "chance", "Mit Präferenzen schärfen: Zahlen und Ehrlichkeit",
            "Ein kurzes Präferenztraining (DPO) setzt hier an: Das Modell beantwortet Trainingsfragen selbst, seine "
            "Fehler werden zu Gegenbeispielen, dazu kommen Antworten mit falschen Zahlen, erfundenen Zusätzen oder "
            "Ausweichen. So lernt es, die richtige Antwort klar vorzuziehen – Paare muss niemand schreiben.",
            {"kind": "weiter", "overrides": {"objective": "dpo"}}, "Mit Präferenzen schärfen") if downs < 3 else tip(
            "praeferenz", "chance", f"Aus {downs} Daumen runter lernen",
            f"Zu {downs} Antworten dieses Modells gibt es einen Daumen runter ohne bessere Antwort. Als Beispiel taugen sie nicht, "
            "aber KTO lernt auch aus einzelnen Daumen: Gute Antworten werden wahrscheinlicher, schlechte seltener.",
            {"kind": "weiter", "overrides": {"objective": "kto"}}, "Aus den Daumen lernen")
    checkable = int(context.get("checkable") or 0)
    if checkable >= 30 and params.get("objective", "sft") == "sft" and params.get("method", "lora") in ("lora", "dora") and not \
            c.get("unstable") and (tools["after"] < 90 if tools.get("count") else ev.get("count") and ev.get("after", 0) < 90):
        tip("belohnung", "chance", "Mit Belohnungen nachschärfen",
            f"{checkable} Beispiele kann ein Programm selbst prüfen (Werkzeugaufrufe, Rechnungen, Quellen, Zahlen). Beim "
            "Belohnungstraining (GRPO) versucht das Modell jede Aufgabe mehrmals, und die besseren Versuche setzen sich durch. "
            "Hilft vor allem, wenn es die Antwort manchmal schon trifft.",
            {"kind": "weiter", "overrides": {"objective": "grpo"}}, "Mit Belohnungen trainieren")
    if ev.get("count"):
        if ev.get("delta", 0) <= -3 and not c.get("overfit"):
            tip("schlechter", "problem", "Die Testfragen fallen schlechter aus als vorher",
                f"Vorher {ev['before']}, nachher {ev['after']} Punkte. Häufige Ursachen: Beispiele, die sich "
                "widersprechen, zu kurze Antworten oder Testfragen zu Themen, die im Datensatz nicht vorkommen. Die "
                "Qualitätsprüfung im Datensatz zeigt solche Stellen.",
                {"kind": "link", "href": dataset_link} if dataset_link else None, "Qualität prüfen")
        elif ev.get("after", 0) < 50 and ev.get("delta", 0) < 10 and n_train and n_train < 150:
            tip("mehr_beispiele", "chance", f"Mit {n_train} Trainingsbeispielen lernt es noch nicht verlässlich",
                "Die Bewertung hat sich kaum bewegt. Ab etwa 150 guten Beispielen wird ein Training deutlich "
                "verlässlicher – „Erweitern“ (Umformulierungen), öffentliche Datensätze oder Webseiten helfen schnell.",
                {"kind": "link", "href": dataset_link} if dataset_link else None, "Datensatz erweitern")
    flows = int(context.get("flows") or 0)
    tool_model = context.get("tool_model") or {}
    if flows and context.get("supports_tools") is False and tool_model:
        tip("werkzeuge_modell", "chance", f"{job.get('base_label') or 'Dieses Modell'} hat die Werkzeug-Abläufe übersprungen",
            f"Der Datensatz enthält {flows} Werkzeug-Abläufe, aber dieses Basismodell kennt keine Werkzeugaufrufe. "
            f"Mit {tool_model['label']} lernt es auch das Tool Calling.",
            {"kind": "neu", "base_key": tool_model["key"]}, f"Mit {tool_model['label']} trainieren")
    if tools.get("count"):
        if tools.get("after", 0) < 60:
            small = float(context.get("params_b") or 0) and float(context.get("params_b") or 0) < 3
            text = (f"Werkzeuge: {tools['right_after']} von {tools['count']} Prüffällen richtig "
                    f"({tools['before']} → {tools['after']} Punkte). ")
            if small and tool_model:
                text += f"Kleine Modelle tun sich mit Werkzeugen schwer – {tool_model['label']} ist die sichere Wahl."
                action, button = {"kind": "neu", "base_key": tool_model["key"]}, f"Mit {tool_model['label']} trainieren"
            elif c.get("still_learning") or iters < 600:
                more = _round_steps(max(iters * 0.5, 100))
                text += "Mehr Training mit den Abläufen hilft meist am meisten."
                action, button = {"kind": "weiter", "overrides": {"iters": more}}, f"{more} Schritte weitertrainieren"
            else:
                text += "Mehr eigene Werkzeug-Abläufe (z. B. als JSONL importiert) bringen hier am meisten."
                action, button = ({"kind": "link", "href": dataset_link} if dataset_link else None), "Datensatz öffnen"
            if not any(t["key"] == "lernt_noch" for t in tips) or action is None or action["kind"] != "weiter":
                tip("werkzeuge", "chance", "Die Werkzeugaufrufe sitzen noch nicht", text, action, button)
    if probe.get("tools") and probe["tools"].get("status") == "nicht_unterstuetzt":
        tip("werkzeuge_ollama", "problem", "Ollama erkennt bei diesem Modell keine Werkzeuge",
            "Das Modell ist bereitgestellt, Ollama lehnt Werkzeuge aber ab („does not support tools“). Erneut "
            "bereitstellen übernimmt die Chat-Vorlage des Basismodells – dann klappt es meist.",
            {"kind": "deploy"}, "Erneut bereitstellen")

    problems = [t for t in tips if t["kind"] == "problem"]
    delta = ev.get("delta")
    if problems:
        level = "schlecht" if any(t["key"] in ("probe", "instabil", "schlechter") for t in problems) else "mittel"
        headline = problems[0]["title"]
    elif delta is not None and delta >= 10 and (ev.get("after") or 0) >= 60:
        level, headline = "gut", f"Das Training hat gut funktioniert (+{delta} Punkte)"
    elif delta is not None and delta > 0:
        level, headline = "mittel", f"Etwas besser als vorher (+{delta} Punkte) – da geht noch mehr"
    elif [t for t in tips if t["key"] not in ADD_ONS]:
        level, headline = "mittel", [t for t in tips if t["key"] not in ADD_ONS][0]["title"]
    else:
        level, headline = "gut", "Lernkurve unauffällig"
    if level == "gut" and all(t["key"] in ADD_ONS for t in tips):  # Präferenzen sind eine Zugabe, kein Mangel
        tip("ausprobieren", "gut", "Jetzt im Chat ausprobieren",
            "Die Lernkurve ist sauber gefallen, ohne auswendig zu lernen. Am besten ein paar echte Fragen stellen – "
            "fällt etwas auf, kommt es als neues Beispiel in den Datensatz, und „Weitertrainieren“ setzt hier an.",
            {"kind": "link", "href": f"#/chat?modell=ollama:{job.get('model_name')}"} if job.get("model_name") and
            result.get("deployed") else None, "Im Chat ausprobieren")
    order = {"problem": 0, "hinweis": 1, "gut": 1.5, "chance": 2}
    tips.sort(key=lambda t: order.get(t["kind"], 9))
    return {"headline": headline, "level": level, "tips": tips[:4], "curve": c}
