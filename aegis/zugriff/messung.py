"""How fast is the desktop access? (nightly list D12, 0.111.0)

Three answers to that:

* ``zeiten`` – what the log says: every step stores its duration (``ms``); here it becomes a table per kind of step.
* ``messen`` – a measurement on this computer at the press of a button. Only looks (picture, controls, front window), never
  types or clicks, and nothing of it is stored.
* ``python -m aegis.zugriff.messung`` – a small benchmark of everyday tasks on the simulated computer (and a web form in a
  real Chromium, if ``AEGIS_ZUGRIFF_BROWSER`` names one): the way before 0.88 against today. It counts what the model
  has to do as well, because that is where most of the time goes: every turn of the model costs seconds, not milliseconds.
"""
from __future__ import annotations

import io
import json
import os
import statistics
import time
from typing import TYPE_CHECKING, Callable

from . import aktionen, plattform

if TYPE_CHECKING:  # pragma: no cover
    from ..core import Core

LETZTE = 300  # so many of the latest accesses count
RUNDEN = 5


def dauer_text(ms: float) -> str:
    """„85 ms“, „1,3 s“"""
    if ms < 1:
        return "< 1 ms"
    return f"{round(ms)} ms" if ms < 1000 else f"{ms / 1000:.1f} s".replace(".", ",")


def _neunzig(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))]


def zeiten(core: "Core", user: dict) -> list[dict]:
    """Duration per kind of step from the user's log, most frequent first. Waiting is the model's wish, not our speed."""
    values: dict[tuple[str, bool], list[float]] = {}
    for row in core.db.q("SELECT ergebnis FROM desktop_zugriffe WHERE user_id = ? AND ergebnis IS NOT NULL "
                         "ORDER BY created_at DESC LIMIT ?", (user["id"], LETZTE)):
        for step in json.loads(row["ergebnis"] or "{}").get("schritte") or []:
            if step.get("ok") and isinstance(step.get("ms"), (int, float)) and step["aktion"] in aktionen.AKTIONEN and \
                    step["aktion"] != "warten":
                values.setdefault((step["aktion"], bool(step.get("web"))), []).append(step["ms"])
    out = [{"aktion": act, "web": web, "text": aktionen.AKTIONEN[act][1], "anzahl": len(ms),
            "ms": round(statistics.median(ms)), "ms_90": round(_neunzig(ms))} for (act, web), ms in values.items()]
    return sorted(out, key=lambda r: -r["anzahl"])


def kurz(rows: list[dict], count: int = 4) -> str:
    """One line for Telegram and the chat: „Klicken 85 ms · Bildschirmfoto 140 ms“."""
    return " · ".join(f"{r['text']}{' (Webseite)' if r['web'] else ''} {dauer_text(r['ms'])}" for r in rows[:count])


def _mal(fn: Callable[[], object], runden: int = RUNDEN) -> float:
    ms = []
    for _ in range(runden):
        start = time.perf_counter()
        fn()
        ms.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(ms), 1)


def messen(ctl: plattform.Steuerung) -> list[dict]:
    """Measure this computer: median of five looks each. The helper is started first, so its start does not count."""
    if isinstance(ctl, plattform._MitHelfer):
        ctl.vorwaermen()
    rows = []
    for key, fn in (("foto", lambda: ctl.bildschirm()), ("foto_fenster", lambda: ctl.bildschirm("fenster")),
                    ("elemente", lambda: ctl.elemente()), ("vorne", lambda: ctl.vorne())):
        try:
            rows.append({"was": key, "ms": _mal(fn)})
        except aktionen.ZugriffError as exc:  # e.g. macOS has not allowed it yet
            rows.append({"was": key, "ms": None, "fehler": str(exc)})
    return rows


# --- Benchmark of everyday tasks --------------------------------------------------------------------------------------
AUFGABEN = {
    "Calculator: 12 × 7": [{"aktion": "oeffnen", "programm": "Rechner"}, {"aktion": "tippen", "text": "12*7="},
                           {"aktion": "elemente", "nachher": True}],
    "Text editor: write and save a letter": [
        {"aktion": "oeffnen", "programm": "TextEdit"}, {"aktion": "einfuegen", "text": "Sehr geehrte Frau Lindner, " * 40},
        {"aktion": "tasten", "tasten": "Cmd+S"}, {"aktion": "tippen", "text": "Brief"},
        {"aktion": "tasten", "tasten": "Enter"}, {"aktion": "elemente", "nachher": True}],
    "Settings: change a switch": [
        {"aktion": "oeffnen", "programm": "Systemeinstellungen"}, {"aktion": "klicken", "element": "Eintrag 2"},
        {"aktion": "klicken", "element": "Vollbild"}, {"aktion": "elemente", "nachher": True}],
}
FENSTER_DAUER = 0.25  # the simulated program needs this long until its window is there


def _altes_foto(ctl: plattform.Steuerung) -> int:
    """A picture the way it was made before 0.98: PNG of the whole screen in Retina resolution, then scaled."""
    from PIL import Image

    image = ctl.aufnahme()[0]
    retina, raw, small = image.resize((image.width * 2, image.height * 2)), io.BytesIO(), io.BytesIO()
    retina.save(raw, "PNG")
    picture = Image.open(io.BytesIO(raw.getvalue()))
    picture.resize(image.size, Image.Resampling.LANCZOS).save(small, "PNG")
    return len(small.getvalue())


def _frueher(ctl: plattform.Steuerung, steps: list[dict]) -> dict:
    """Before: one look and one action per turn of the model, points instead of names, a fixed pause after opening."""
    start, turns, size = time.perf_counter(), 0, 0
    for step in steps:
        if step.get("nachher"):
            continue
        turns += 1  # look at the picture, decide, act
        size += _altes_foto(ctl)
        if step["aktion"] == "oeffnen":
            ctl.oeffnen(step["programm"])
            time.sleep(plattform.PAUSE_OHNE_SICHT)
        elif step["aktion"] == "klicken":
            hit = ctl.suchen(step["element"])
            ctl.klicken(round(hit["mx"]), round(hit["my"]))
        elif step["aktion"] == "tasten":
            ctl.tasten(aktionen.tasten(step["tasten"]))
        else:
            ctl.tippen(step["text"])
    size += _altes_foto(ctl)  # did it work?
    return {"ms": (time.perf_counter() - start) * 1000, "antworten": turns + 1, "kb": size / 1024}


def _heute(ctl: plattform.Steuerung, steps: list[dict]) -> dict:
    """Today: all steps in one request, controls by name, one list of changes at the end – through the real code."""
    from types import SimpleNamespace

    from . import service

    core = SimpleNamespace(config=SimpleNamespace(data_dir=os.environ.get("AEGIS_DATA_DIR") or "data"))
    row = {"decided_via": "chat", "user_id": 0}
    start = time.perf_counter()
    done = service._schritte_ausfuehren(core, row, {}, aktionen.schritte(steps))
    ms = (time.perf_counter() - start) * 1000
    if done["fehler"]:
        raise RuntimeError(done["fehler"])
    return {"ms": ms, "antworten": 2, "kb": sum(len(str(s.get("ergebnis") or "")) for s in done["schritte"]) / 1024}


def benchmark(antwort: float = 3.0) -> list[dict]:
    """Every task in both ways on the simulated Mac. ``antwort``: seconds one answer of the model takes (assumed)."""
    rows = []
    for name, steps in AUFGABEN.items():
        row: dict = {"aufgabe": name}
        for way, fn in (("frueher", _frueher), ("heute", _heute)):
            ctl = plattform.FakeSteuerung("mac")
            ctl.verzoegerung = FENSTER_DAUER
            plattform.set_steuerung(ctl)
            try:
                row[way] = fn(ctl, steps)
            finally:
                plattform.set_steuerung(None)
            row[way]["gesamt_s"] = row[way]["ms"] / 1000 + row[way]["antworten"] * antwort
        rows.append(row)
    return rows


def tabelle(rows: list[dict], antwort: float) -> str:
    lines = [f"| Task | Turns of the model | Computer | Data to the model | Total at {antwort:g} s per turn |",
             "|---|---|---|---|---|"]
    for r in rows:
        a, b = r["frueher"], r["heute"]
        lines.append(f"| {r['aufgabe']} | {a['antworten']} → {b['antworten']} | {a['ms']:,.0f} → {b['ms']:,.0f} ms | "
                     f"{a['kb']:,.0f} → {b['kb']:,.1f} KB | {a['gesamt_s']:.1f} → {b['gesamt_s']:.1f} s |")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    import argparse
    import tempfile

    parser = argparse.ArgumentParser(description="Benchmark of the desktop access on a simulated Mac")
    parser.add_argument("--antwort", type=float, default=3.0, help="seconds one answer of the model takes")
    seconds = parser.parse_args().antwort
    os.environ.setdefault("AEGIS_ZUGRIFF_FAKE", "mac")
    with tempfile.TemporaryDirectory() as folder:
        os.environ["AEGIS_DATA_DIR"] = folder
        print(tabelle(benchmark(seconds), seconds))
