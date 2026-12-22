"""Recorded workflows (nightly list D16, 0.118.0): record a sequence once, repeat it later without the model.

What is recorded are the steps Ægis itself has just run – after „Erlauben“ or in a live session – never the owner's own
typing and clicking (that would be a key logger). A repetition is an ordinary request: the same card with every step, the
same button, the same checks on the computer. Only the planning by a language model falls away.

Because nobody looks at the screen while it is repeated, a recorded step is stricter than a planned one:

* It remembers which program was in front (``in``) and runs only there – else the workflow stops.
* A click on a point counts from the corner of the window and needs a window of the same size (``rahmen``); it waits
  for a quiet screen first. A click by name waits until the element is there.
"""
from __future__ import annotations

import contextlib
import json
import secrets
import time
from typing import TYPE_CHECKING

from . import aktionen, live, plattform, schirm
from .aktionen import ZugriffError

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

GEDULD = 8.0  # so long a step waits for its program or element
TOLERANZ = 4  # points a window may differ in size
MAX_JE_NUTZER = 100
NUR_ANSEHEN = ("bildschirm", "fenster", "programme", "elemente", "seite")
FEHLT = "Diesen Ablauf gibt es nicht."


# --- While running (called by service._schritte_ausfuehren) ------------------------------------------------------------
def rahmen(ctl: plattform.Steuerung) -> schirm.Rect | None:
    try:
        return ctl.rahmen()
    except Exception:  # noqa: BLE001 – without the frame a click still works, it just cannot be recorded
        return None


def bereit(step: dict, ctl: plattform.Steuerung, native: plattform.Steuerung, web=None) -> None:
    """Wait for the place this step was recorded at; otherwise stop instead of clicking somewhere else."""
    end = time.monotonic() + GEDULD
    while True:
        plattform.nicht_gestoppt()
        front = ctl._vorne_sicher()
        if plattform._norm_name((front or {}).get("programm")) == plattform._norm_name(step["in"]):
            break
        if time.monotonic() >= end:
            raise ZugriffError(f"Vorne ist „{(front or {}).get('programm') or 'nichts Lesbares'}“, aufgenommen wurde der "
                               f"Schritt in „{step['in']}“. Der Ablauf hält hier an.")
        time.sleep(0.1)
    if step.get("x") is not None or step.get("nach_x") is not None or step.get("ruhe"):
        live.ruhe(native, web)
    for name, role, number in ((step.get("element"), step.get("rolle", ""), step.get("nummer")), (step.get("nach"), "", 0)):
        while name:
            try:
                ctl.suchen(name, role, int(number or 0))
                break
            except ZugriffError:
                if time.monotonic() >= end:
                    raise
                plattform.nicht_gestoppt()
                time.sleep(0.25)


def stelle(step: dict, frame: schirm.Rect | None) -> schirm.Abbild | None:
    """How ``x``/``y`` of a recorded step map to the screen; ``None`` for a planned step (points of the last picture)."""
    if not step.get("rahmen"):
        return None
    if frame is None:
        raise ZugriffError("Das Fenster ließ sich nicht ausmessen – der Klick auf einen festen Punkt wäre geraten.")
    if any(abs(frame[2 + i] - step["rahmen"][i]) > TOLERANZ for i in (0, 1)):
        raise ZugriffError(f"Das Fenster ist jetzt {round(frame[2])} × {round(frame[3])} groß, bei der Aufnahme "
                           f"{step['rahmen'][0]} × {step['rahmen'][1]} – der feste Punkt stimmt nicht mehr. Fenster wieder "
                           "so groß ziehen oder den Ablauf neu aufnehmen.")
    return schirm.Abbild(1.0, frame[0], frame[1])


def im_fenster(step: dict, view: schirm.Abbild, frame: schirm.Rect) -> dict:
    """The points of a step counted from the corner of the window – what a recording keeps."""
    out: dict = {"rahmen": [round(frame[2]), round(frame[3])]}
    for x, y in (("x", "y"), ("nach_x", "nach_y")):
        if step.get(x) is not None:
            px, py = view.punkt(step[x], step[y])
            if not (frame[0] <= px <= frame[0] + frame[2] and frame[1] <= py <= frame[1] + frame[3]):
                return {}  # menu bar, dock, another window: no fixed place in this window
            out |= {x: round(px - frame[0]), y: round(py - frame[1])}
    return out


# --- Recording ---------------------------------------------------------------------------------------------------------
def _aufgenommen(step: dict, done: dict) -> tuple[dict, str]:
    """One finished step as a recorded one, or why it cannot be repeated."""
    out = {k: v for k, v in step.items() if k != "ruhe"}
    if step["aktion"] not in aktionen.EINGABEN:
        return out, ""
    if done.get("vorne"):
        out["in"] = done["vorne"]
    if step.get("x") is not None or step.get("nach_x") is not None:
        place = done.get("stelle")
        if not place:
            return out, "ohne festen Platz im Fenster"
        out |= place
    if not out.get("in"):
        return out, "Programm vorne unbekannt"
    return out, ""


def vorschlag(core: "Core", user: dict, zugriff_id: str = "", conversation_id: str = "") -> dict:
    """The steps that could be saved: of one request – or, inside a live session, of all its requests so far."""
    from . import service

    if zugriff_id:
        row = service._row(core, zugriff_id)
    else:
        row = core.db.one("SELECT * FROM desktop_zugriffe WHERE user_id = ? AND conversation_id = ? AND conversation_id != '' "
                          "AND status IN ('erledigt', 'fehler') AND started_at IS NOT NULL ORDER BY created_at DESC",
                          (user["id"], conversation_id))
    if not row or row["user_id"] != user["id"]:
        raise ZugriffError("Diese Zugriffsanfrage gibt es nicht." if zugriff_id else
                           "In diesem Chat ist noch kein Desktop-Zugriff gelaufen, den ich aufnehmen könnte.")
    rows = [row]
    session = service._sitzung_von(core, row)
    if session:
        rows = core.db.q("SELECT * FROM desktop_zugriffe WHERE user_id = ? AND host = ? AND (id = ? OR decided_via = ?) "
                         "AND created_at <= ? ORDER BY created_at", (user["id"], row["host"], session["zugriff_id"],
                                                                     service.VIA_SITZUNG + session["id"], row["created_at"]))
    steps: list[dict] = []
    for one in rows:
        asked = json.loads(one["schritte"] or "[]")
        done = json.loads(one["ergebnis"] or "{}").get("schritte") or []
        first = True
        for step, result in zip(asked, done):
            if not result.get("ok") or step["aktion"] == "ablauf" or step.get("nachher"):
                continue
            kept, why = _aufgenommen(step, result)
            if first and kept.get("in") and steps:
                kept["ruhe"] = True  # between two requests the model was thinking – now the screen has to settle by itself
            first = False
            steps.append({"schritt": kept, "text": aktionen.beschreiben(kept), "grund": why,
                          "empfohlen": not why and step["aktion"] not in NUR_ANSEHEN})
    if steps and steps[-1]["schritt"]["aktion"] in NUR_ANSEHEN and any(s["empfohlen"] for s in steps):
        steps[-1]["empfohlen"] = True  # the look at the end is the result
    device = core.db.one("SELECT * FROM desktop_geraete WHERE host = ?", (row["host"],))
    return {"host": row["host"], "geraet": device["name"] if device else row["host"], "schritte": steps,
            "anlass": row["anlass"]}


def _name(name: str) -> str:
    out = " ".join(str(name or "").split()).strip("„“\"' .")[:80]
    if not out:
        raise ZugriffError("Wie soll der Ablauf heißen?")
    return out


def speichern(core: "Core", user: dict, name: str, zugriff_id: str = "", conversation_id: str = "",
              auswahl: list[int] | None = None, ersetzen: bool = False) -> dict:
    """Save steps that ran under a name. ``auswahl``: positions in ``vorschlag``; without it the recommended ones."""
    name = _name(name)
    found = vorschlag(core, user, zugriff_id, conversation_id)
    rows = found["schritte"]
    chosen = [i for i, s in enumerate(rows) if s["empfohlen"]] if auswahl is None else sorted(set(auswahl))
    if any(i < 0 or i >= len(rows) for i in chosen):
        raise ZugriffError("Diesen Schritt gibt es in der Aufnahme nicht.")
    if bad := next((rows[i] for i in chosen if rows[i]["grund"]), None):
        raise ZugriffError(f"„{bad['text']}“ lässt sich nicht wiederholen ({bad['grund']}).")
    steps = [rows[i]["schritt"] for i in chosen]
    if not any(s["aktion"] in aktionen.HANDELN for s in steps):
        raise ZugriffError("Darin ist kein Schritt, der etwas tut – nichts zum Wiederholen.")
    if len(steps) > aktionen.MAX_ABLAUF:
        raise ZugriffError(f"Höchstens {aktionen.MAX_ABLAUF} Schritte je Ablauf – das sind {len(steps)}.")
    steps = aktionen.schritte([{"aktion": "ablauf", "name": name}, *steps])[1:]
    old = next((r for r in _rows(core, user) if r["name"].lower() == name.lower()), None)
    if old and not ersetzen:
        raise ZugriffError(f"Einen Ablauf „{old['name']}“ gibt es schon. Anderer Name, oder den alten ersetzen?")
    if not old and len(_rows(core, user)) >= MAX_JE_NUTZER:
        raise ZugriffError(f"Es gibt schon {MAX_JE_NUTZER} Abläufe – erst alte löschen.")
    t = time.time()
    text = json.dumps(steps, ensure_ascii=False)
    if old:
        core.db.x("UPDATE desktop_ablaeufe SET name = ?, host = ?, schritte = ?, updated_at = ? WHERE id = ?",
                  (name, found["host"], text, t, old["id"]))
        ablauf_id = old["id"]
    else:
        ablauf_id = secrets.token_urlsafe(9)
        core.db.x("INSERT INTO desktop_ablaeufe(id, user_id, host, name, schritte, created_at, updated_at) "
                  "VALUES(?,?,?,?,?,?,?)", (ablauf_id, user["id"], found["host"], name, text, t, t))
    core.audit("zugriff_ablauf_gespeichert", f"{name} ({len(steps)} Schritte)", user)
    return get(core, user, ablauf_id)


# --- List, rename, delete, repeat -------------------------------------------------------------------------------------
def _rows(core: "Core", user: dict) -> list[dict]:
    return core.db.q("SELECT * FROM desktop_ablaeufe WHERE user_id = ? ORDER BY name COLLATE NOCASE", (user["id"],))


def _out(core: "Core", row: dict) -> dict:
    steps = json.loads(row["schritte"] or "[]")
    device = core.db.one("SELECT name FROM desktop_geraete WHERE host = ?", (row["host"],))
    return {"id": row["id"], "name": row["name"], "host": row["host"], "geraet": device["name"] if device else row["host"],
            "schritte": [aktionen.beschreiben(s) for s in steps], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "zuletzt": row["zuletzt"], "anzahl": row["anzahl"]}


def liste(core: "Core", user: dict) -> list[dict]:
    return [_out(core, r) for r in _rows(core, user)]


def _row(core: "Core", user: dict, ablauf_id: str) -> dict:
    row = core.db.one("SELECT * FROM desktop_ablaeufe WHERE id = ? AND user_id = ?", (ablauf_id, user["id"]))
    if not row:
        raise ZugriffError(FEHLT)
    return row


def get(core: "Core", user: dict, ablauf_id: str) -> dict:
    return _out(core, _row(core, user, ablauf_id))


def finden(core: "Core", user: dict, name: str) -> dict:
    """By name: exact, else the only one that contains it."""
    rows = _rows(core, user)
    if not rows:
        raise ZugriffError("Es ist noch kein Ablauf gespeichert. Nach einem Zugriff: „Speichere das als Ablauf …“.")
    want = " ".join(str(name or "").lower().split()).strip("„“\"' .")
    hits = [r for r in rows if r["name"].lower() == want] or [r for r in rows if want and want in r["name"].lower()]
    if len(hits) != 1:
        names = ", ".join(f"„{r['name']}“" for r in (hits or rows)[:20])
        raise ZugriffError(f"Welcher Ablauf? {names}" if hits or not want else f"Einen Ablauf „{name}“ gibt es nicht. Da sind: {names}")
    return hits[0]


def umbenennen(core: "Core", user: dict, ablauf_id: str, name: str) -> dict:
    row, name = _row(core, user, ablauf_id), _name(name)
    if any(r["name"].lower() == name.lower() and r["id"] != row["id"] for r in _rows(core, user)):
        raise ZugriffError(f"Einen Ablauf „{name}“ gibt es schon.")
    core.db.x("UPDATE desktop_ablaeufe SET name = ?, updated_at = ? WHERE id = ?", (name, time.time(), row["id"]))
    return get(core, user, row["id"])


def loeschen(core: "Core", user: dict, ablauf_id: str) -> None:
    row = _row(core, user, ablauf_id)
    core.db.x("DELETE FROM desktop_ablaeufe WHERE id = ?", (row["id"],))
    core.audit("zugriff_ablauf_geloescht", row["name"], user)


def starten(core: "Core", user: dict, ablauf_id: str, conversation_id: str = "", channel: str = "web",
            wer: str = "Ægis") -> dict:
    """An ordinary request with all steps of the workflow – it runs after „Erlauben“ (or inside a live session)."""
    from . import service

    row = _row(core, user, ablauf_id)
    steps = [{"aktion": "ablauf", "name": row["name"], "id": row["id"]}, *json.loads(row["schritte"])]
    asked = service.create(core, user, row["host"], steps, "", conversation_id, channel, wer, aufgenommen=True)
    with contextlib.suppress(Exception):  # only a count
        core.db.x("UPDATE desktop_ablaeufe SET zuletzt = ?, anzahl = anzahl + 1 WHERE id = ?", (time.time(), row["id"]))
    return asked
