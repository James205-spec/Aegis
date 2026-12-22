"""Comparing and testing local models from the chat (web and Telegram): the blind A/B arena (aegis/finetune/arena.py),
fixed model tests (aegis/finetune/modeltests.py) and the judge of a training (aegis/finetune/judge.py)."""
from __future__ import annotations

from ..finetune import FinetuneError
from ..finetune.arena import ArenaError
from ..finetune.judge import JudgeError
from ..finetune.modeltests import KINDS, TestError
from .finetune_tools import _allowed, _link
from .tools import _STR, Tool, ToolContext, _obj

_LIST = {"type": "array", "items": {"type": "string"}}


def _round(ctx: ToolContext, duel: dict) -> dict:
    link = _link("/arena")
    if duel["status"] == "laeuft":
        return {"runde": "läuft", "hinweis": "Die Modelle antworten noch – gleich mit action=runde nachsehen.", "link": link}
    if duel["status"] == "fehler":
        return {"fehler": duel["error"], "link": link}
    dataset = ctx.core.finetune.dataset(duel["dataset_id"]) if duel["dataset_id"] else None
    if duel["status"] == "offen" and dataset and dataset["sensitive"]:
        # the chat model may be a cloud model – sensitive training data stays in the app
        return {"runde": "bereit", "hinweis": "Die Frage kommt aus einem sensiblen Datensatz. Beide Antworten stehen "
                                              "deshalb nur in der App – dort wählen.", "link": link}
    if duel["status"] == "offen":
        return {"runde": "bereit", "frage": duel["question"], "antwort_a": duel["answer_a"], "antwort_b": duel["answer_b"],
                "hinweis": "Beide Antworten wörtlich zeigen und fragen: A, B, unentschieden oder beide schlecht? Selbst "
                           "nicht wählen und nicht raten, welches Modell es war.", "link": link}
    return {"runde": "entschieden", "gewaehlt": duel["winner"], "a_war": duel["a"]["label"], "b_war": duel["b"]["label"],
            "trainingspaar_gespeichert": duel["pair"], "link": link}


async def model_arena(ctx: ToolContext, action: str = "rangliste", modelle: list[str] | None = None, frage: str = "",
                      datensatz: str = "", quelle: str = "", wahl: str = "", bessere_antwort: str = "") -> dict:
    arena = ctx.core.finetune.arena
    try:
        if action == "start":
            models = modelle or [m["name"] for m in await arena.models()]
            duel = await arena.start(ctx.user, models, frage, datensatz, quelle)
            return _round(ctx, await arena.wait(ctx.user, duel["id"], 100))
        if action in ("runde", "entscheiden"):
            duel = arena.current(ctx.user)
            if not duel:
                return {"fehler": "Gerade ist keine Runde offen – mit action=start beginnen."}
            if action == "runde":
                return _round(ctx, await arena.wait(ctx.user, duel["id"], 60))
            return _round(ctx, arena.decide(ctx.user, duel["id"], wahl, bessere_antwort))
        if action == "zuruecknehmen":
            last = arena.history(ctx.user, 1)
            if not last:
                return {"fehler": "Es gibt noch keine entschiedene Runde."}
            arena.undo(ctx.user, last[0]["id"])
            return {"ok": True, "hinweis": "Die letzte Wahl ist zurückgenommen, die Runde ist wieder offen.",
                    "link": _link("/arena")}
        table = arena.ranking()
        return {"rangliste": [{"platz": i, "modell": r["label"], "elo": r["elo"], "runden": r["games"],
                               "siegquote_prozent": r["win_rate"]} for i, r in enumerate(table, 1)],
                "hinweis": "" if table else "Noch keine Runde entschieden.", "link": _link("/arena")}
    except (ArenaError, FinetuneError) as exc:
        return {"fehler": str(exc)}


async def model_test(ctx: ToolContext, action: str = "ergebnisse", art: str = "werkzeuge",
                     modelle: list[str] | None = None) -> dict:
    tests = ctx.core.finetune.modeltests
    try:
        if action == "start":
            models = modelle or [m["name"] for m in await ctx.core.finetune.arena.models()]
            started = await tests.start(ctx.user, art, models)
            return {"gestartet": [t["label"] for t in started], "fragen_je_modell": started[0]["total"],
                    "hinweis": "Läuft im Hintergrund, ein Modell nach dem anderen. Stand über status.", "link": _link("/tests")}
        rows = [t for t in tests.latest() if t["kind"] == art]
        out = [{"modell": t["label"], "stand": t["status"], "punkte": t["score"], "fazit": t["result"].get("verdict", ""),
                "teile_prozent": t["result"].get("parts", {}), **({"fehler": t["error"]} if t["error"] else {})}
               for t in sorted(rows, key=lambda t: -(t["score"] or 0))]
        return {"test": KINDS[art].label if art in KINDS else art, "ergebnisse": out,
                "hinweis": "" if out else "Noch kein Modell getestet – mit action=start beginnen.", "link": _link("/tests")}
    except (TestError, ArenaError, FinetuneError) as exc:
        return {"fehler": str(exc)}


async def training_judge(ctx: ToolContext, action: str = "ergebnis", training: str = "", modell: str = "") -> dict:
    ft = ctx.core.finetune
    try:
        job = ft.job(training) if training else \
            next((j for j in ft.jobs() if j["status"] == "fertig" and j["result"].get("compare")), None)
        if not job:
            return {"fehler": "Es gibt noch kein fertiges Training."}
        link = _link(f"/training/{job['id']}")
        if action == "start":
            run = await ft.judge.start(ctx.user, job["id"], modell)
            return {"gestartet": run["label"], "training": job["name"],
                    "hinweis": "Läuft im Hintergrund auf dem eigenen Rechner. Stand über status.", "link": link}
        run = ft.judge.stop(ctx.user, job["id"]) if action == "stopp" else ft.judge.latest(job["id"])
        if not run:
            return {"training": job["name"], "hinweis": "Noch nicht geprüft – mit action=start beginnen.", "link": link}
        r = run["result"]
        if not r.get("count"):
            return {"training": job["name"], "pruefer": run["label"], "stand": run["status"],
                    "geprueft": f"{run['done']} von {run['total']}", **({"fehler": run["error"]} if run["error"] else {}),
                    "link": link}
        # only numbers: questions and answers may come from a sensitive dataset, the chat model may be a cloud model
        return {"training": job["name"], "pruefer": run["label"], "vorher": r["before"], "nachher": r["after"],
                "fragen": r["count"], "besser": r["better"], "schlechter": r["worse"], "fazit": r["verdict"],
                "teile_nachher_prozent": r["parts_after"],
                "zuverlaessig": "ja" if r["control"]["ok"] else "nein, auch eine falsche Kontrollantwort bekam gute Noten",
                "hinweis": "Die Begründung je Antwort steht in der App.", "link": link}
    except (JudgeError, ArenaError, FinetuneError) as exc:
        return {"fehler": str(exc)}


EVALUATION_TOOLS: list[Tool] = [
    Tool("training_judge", "Training prüfen lassen",
         "Ein zweites lokales Modell bewertet die Antworten eines Trainings auf die Testfragen (vorher und nachher, Inhalt, "
         "Vollständigkeit, Sprache, 0 bis 100 Punkte). Läuft nur lokal im Hintergrund. action=start beginnt, ergebnis zeigt "
         "Punkte und Fazit, stopp bricht ab.",
         _obj({"action": {"type": "string", "enum": ["start", "ergebnis", "stopp"]},
               "training": {**_STR, "description": "Name oder Kennung, leer = das neueste fertige"},
               "modell": {**_STR, "description": "start: lokales Modell als Prüfer, leer = das passendste"}}, ["action"]),
         training_judge, "Feintuning", available=_allowed),
    Tool("model_test", "Modelle testen",
         "Testet lokale Modelle mit festen Fragen und Punkten von 0 bis 100, im Hintergrund und nur lokal. art=werkzeuge: "
         "ruft das Modell die echten Ægis-Werkzeuge richtig auf (richtiges Werkzeug, richtige Angaben, gültiges JSON, kein "
         "Aufruf, wenn keiner nötig ist)? action=start testet die genannten Modelle (leer = alle), ergebnisse zeigt die "
         "Tabelle.",
         _obj({"action": {"type": "string", "enum": ["start", "ergebnisse"]},
               "art": {"type": "string", "enum": list(KINDS), "default": "werkzeuge"},
               "modelle": {**_LIST, "description": "start: Namen lokaler Modelle"}}, ["action"]),
         model_test, "Feintuning", available=_allowed),
    Tool("model_arena", "Modell-Arena (Blindtest)",
         "Blindvergleich lokaler Modelle: Zwei Modelle beantworten dieselbe Frage, ohne dass man weiß, welches welche "
         "Antwort gab. Die Wahl zählt für die Rangliste (Elo) und wird ein Trainingspaar fürs Präferenztraining. "
         "action=start beginnt eine Runde (frage, oder datensatz mit quelle training/test), runde zeigt die offene, "
         "entscheiden speichert die Wahl des NUTZERS (nie selbst wählen), zuruecknehmen nimmt die letzte Wahl zurück, "
         "rangliste zeigt die Tabelle.",
         _obj({"action": {"type": "string", "enum": ["start", "runde", "entscheiden", "zuruecknehmen", "rangliste"]},
               "modelle": {**_LIST, "description": "start: Namen von mindestens zwei lokalen Modellen (leer = alle)"},
               "frage": {**_STR, "description": "start: eigene Frage"},
               "datensatz": {**_STR, "description": "start: Fragen aus diesem Datensatz nehmen"},
               "quelle": {"type": "string", "enum": ["training", "test"],
                          "description": "start mit datensatz: Trainingsfragen (ergibt Trainingspaare) oder Testfragen "
                                         "(zählt nur für die Rangliste)"},
               "wahl": {"type": "string", "enum": ["a", "b", "gleich", "beide_schlecht"]},
               "bessere_antwort": {**_STR, "description": "Nur bei beide_schlecht: so wäre es richtig gewesen"}},
              ["action"]),
         model_arena, "Feintuning", available=_allowed),
]
