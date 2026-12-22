"""Nightly list D12: how long the steps take – from the log, measured on this computer, and the benchmark."""
from __future__ import annotations

import json

from aegis.zugriff import messung, plattform, service

from .conftest import EMPLOYEE, login_as, make_user
from .test_zugriff import enable, fake, mac, request, tool_ctx  # noqa: F401


def test_log_shows_typical_durations(mac, core, fake):  # noqa: F811
    enable(mac, ("sehen", "programme", "bedienen"))
    ctx = tool_ctx(core)
    for n in range(3):
        asked = request(ctx, schritte=[{"aktion": "klicken", "x": 1, "y": n}, {"aktion": "warten", "sekunden": 1}])
        core.db.x("UPDATE desktop_zugriffe SET status = 'erledigt', ergebnis = ? WHERE id = ?",
                  (json.dumps({"schritte": [{"aktion": "klicken", "ok": True, "text": "Klick", "ms": 100 + n * 50},
                                            {"aktion": "klicken", "ok": True, "text": "Klick", "ms": 9, "web": True},
                                            {"aktion": "tippen", "ok": False, "text": "Tippen", "ms": 7},
                                            {"aktion": "warten", "ok": True, "text": "warten", "ms": 1000}]}),
                   asked["zugriff_id"]))
    rows = mac.get("/api/zugriff").json()["tempo"]
    assert rows[0] == {"aktion": "klicken", "web": False, "text": "Klicken", "anzahl": 3, "ms": 150, "ms_90": 200}
    assert rows[1]["web"] and len(rows) == 2  # failed steps and waiting do not count
    assert request(ctx, action="geraete")["dauer_je_schritt"] == "Klicken 150 ms · Klicken (Webseite) 9 ms"
    assert request(ctx, action="status")["dauer"] == "1,2 s"
    text = service.result_text(service.history(core, ctx.user, 1)[0])
    assert text.endswith("Dauer am Rechner: 1,2 s")


def test_measure_button_only_for_the_owner_on_this_computer(mac, fake):  # noqa: F811
    assert mac.post("/api/zugriff/messen").status_code == 422  # not enabled yet
    enable(mac)
    assert [r["was"] for r in mac.post("/api/zugriff/messen").json()["messung"]][0] == "foto"
    make_user(mac, EMPLOYEE)
    other = login_as(mac.app, EMPLOYEE)
    assert other.post("/api/zugriff/messen").status_code == 422


def test_duration_reads_like_a_person_says_it():
    assert [messung.dauer_text(x) for x in (0, 84.6, 999, 1340)] == ["< 1 ms", "85 ms", "999 ms", "1,3 s"]


def test_measuring_only_looks():
    ctl = plattform.FakeSteuerung("mac")
    rows = messung.messen(ctl)
    assert [r["was"] for r in rows] == ["foto", "foto_fenster", "elemente", "vorne"] and all(r["ms"] >= 0 for r in rows)
    assert {c[0] for c in ctl.calls} == {"bildschirm", "elemente"}


def test_measuring_reports_a_missing_permission():
    class Ctl(plattform.FakeSteuerung):
        def elemente(self):
            raise plattform.ZugriffError("Bedienungshilfen fehlen.")

    rows = {r["was"]: r for r in messung.messen(Ctl("mac"))}
    assert rows["elemente"] == {"was": "elemente", "ms": None, "fehler": "Bedienungshilfen fehlen."}


def test_benchmark_runs_every_task_both_ways(monkeypatch, tmp_path):
    monkeypatch.setenv("AEGIS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(messung, "FENSTER_DAUER", 0.01)
    monkeypatch.setattr(plattform, "PAUSE_OHNE_SICHT", 0.02)
    rows = messung.benchmark(3)
    assert len(rows) == len(messung.AUFGABEN)
    assert all(r["heute"]["antworten"] < r["frueher"]["antworten"] and r["heute"]["kb"] < r["frueher"]["kb"] for r in rows)
    assert messung.tabelle(rows, 3).count("\n") == len(rows) + 1
