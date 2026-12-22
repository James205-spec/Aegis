"""Tiefenrecherche mit lokaler KI in der OSINT-Recherche (aegis/localai/research.py): Start aus einer Recherche,
Ablauf, Bericht in Recherche, Markdown und PDF, automatischer Start nach der Prüfung, Abbrechen, Fortsetzen nach
Neustart, OSINT-Regeln, Rechte, Chat-Werkzeuge und Schnittstelle."""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from aegis import push
from aegis.agent import tools as agent_tools
from aegis.agent.localai_tools import lean_tools, parse_switch
from aegis.agent.runner import create_conversation
from aegis.agent.tools import TOOLS, TOOLS_BY_NAME, ToolContext
from aegis.localai import research as research_mod
from aegis.localai.research import _json, _lines, blocked, research
from aegis.localai.service import local_ai
from aegis.osint import pdf as osint_pdf
from aegis.osint import service as osint
from aegis.osint.report import Report

from . import osint_fixtures as fx
from .ollama_fake import FakeOllama
from .research_fake import PAGES, ResearchWeb

TARGET = "Polarstern Logistik GmbH"
QUESTION = "Gibt es Hinweise auf wirtschaftliche Schwierigkeiten bei der Polarstern Logistik GmbH?"
PAGE_HOSTS = {url.split("/")[2] for url in PAGES}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def world(admin, core, monkeypatch, tmp_path):
    fake = FakeOllama({"qwen3:8b": 5.2})
    web = ResearchWeb()

    def internet(request: httpx.Request) -> httpx.Response:
        if request.url.host == "html.duckduckgo.com" or request.url.host in PAGE_HOSTS:
            return web(request)
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        return fx.handler(request)  # OSINT-Quellen (Register, GLEIF, DNS …) wie in tests/test_osint.py

    fake.web = internet
    core.http_transport = fake.transport()
    fx.patch(monkeypatch)
    monkeypatch.setattr(agent_tools, "is_public_host", lambda host: True)
    monkeypatch.setattr(research_mod, "PAUSE_SEARCH", 0)
    monkeypatch.setattr(research_mod, "PAUSE_PAGE", 0)
    path = tmp_path / "hw.json"
    path.write_text(json.dumps({"chip": "M3 Pro", "ram_gb": 36.0, "bandwidth_gbs": 150.0, "apple_silicon": True,
                                "unified_memory": True, "gpus": [{"name": "Apple M3 Pro", "vendor": "apple"}]}))
    monkeypatch.setenv("AEGIS_HARDWARE_FIXTURE", str(path))
    local_ai(core).forget_nodes()
    core.set("local_model", "qwen3:8b")
    core.set("osint_enabled", "1")
    admin_user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    return {"fake": fake, "web": web, "user": admin_user, "client": admin}


def finished_case(core, user, kind: str = "company", target: str = TARGET, options: dict | None = None) -> dict:
    """Eine fertige Standardprüfung – ohne Quellen abzufragen (die Tiefenrecherche baut darauf auf)."""
    purpose = "sanktionspruefung" if kind == "person" else "lieferantenpruefung"
    case = osint.create_case(core, user, kind, target, purpose, "Rahmenvertrag Lagerlogistik 2027", options or {})
    result = {"score": 34, "risk": "mittel", "summary": "Risiko mittel (34/100) – 2 Befunde",
              "facts": [{"label": "Sitz", "value": "Hamburg"}, {"label": "Gegründet", "value": "2009"}],
              "findings": [{"severity": "mittel", "title": "Geschäftsführerwechsel 2025", "area": "Register",
                            "detail": "", "advice": "", "sources": []}],
              "sources": [], "sections": {}, "errors": []}
    core.db.x("UPDATE osint_cases SET status = 'fertig', score = 34, risk = 'mittel', summary = ?, result = ?, "
              "finished_at = ? WHERE id = ?", (result["summary"], json.dumps(result), time.time(), case["id"]))
    osint._progress(core).pop(case["id"], None)
    return osint.get_case(core, case["id"], user)


def test_json_and_list_helpers_are_forgiving():
    assert _json('<think>hm</think>```json\n["a b c", "d e f"]\n```', []) == ["a b c", "d e f"]
    assert _json('Hier: {"beantwortet": false, "neue_fragen": ["x y z"]} fertig', {})["beantwortet"] is False
    assert _json("kein json", "x") == "x"
    assert _lines([" - Frage eins", {"frage": "Frage zwei"}, "Frage eins", "ab"], 5) == ["Frage eins", "Frage zwei"]
    assert _lines({"fragen": ["eins zwei"]}, 3) == ["eins zwei"]


def test_never_touches_social_networks_or_people_search():
    assert blocked("https://www.linkedin.com/in/max", "osint")
    assert blocked("https://de.linkedin.com/company/x", "osint")
    assert blocked("https://x.com/max", "osint") and blocked("https://www.yasni.de/max", "osint")
    assert not blocked("https://www.handelsregister.de/", "osint") and not blocked("https://box.com/x", "osint")


def test_deep_research_in_a_case_writes_cited_report_into_case_markdown_and_pdf(world, core):
    client, user = world["client"], world["user"]
    case = finished_case(core, user)
    assert case["deep"] == []
    response = client.post(f"/api/osint/cases/{case['id']}/tiefenrecherche", json={"minutes": 30})
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["status"] == "wartet" and item["budget_minutes"] == 30 and item["model"] == "qwen3:8b"
    assert TARGET in item["question"] and item["case_id"] == case["id"] and item["case_target"] == TARGET
    # zweite gleichzeitig: nein
    assert client.post(f"/api/osint/cases/{case['id']}/tiefenrecherche", json={}).status_code == 409

    done = run(research(core).run(item["id"]))
    assert done["status"] == "fertig", done
    counts = done["counts"]
    assert counts["questions"] == 4, "\n".join(e["text"] for e in done["log"])  # drei geplant + eine aus den Funden
    assert counts["answered"] == 4 and counts["searches"] >= 4 and counts["pages"] >= 4 and counts["sources"] >= 3
    report = done["report"]
    assert "## Kurzfazit" in report and "Polarstern Logistik GmbH wächst" in report
    assert "## Offene Punkte und Unsicherheiten" in report and "## Quellen" in report and "[1]" in report
    assert any(p["q"].startswith("Gibt es Insolvenzbekanntmachungen") and p["depth"] == 2 for p in done["plan"])
    # Der Plan beginnt beim Stand der Akte
    plan = next(body["messages"] for _method, path, body in world["fake"].requests
                if path == "/api/chat" and "Du planst" in body["messages"][0]["content"])
    assert "Geschäftsführerwechsel 2025" in plan[1]["content"] and "Rahmenvertrag" in plan[1]["content"]
    # Nur Suchdienst, Webseiten und das lokale Modell – kein Cloud-Anbieter; LinkedIn nie
    assert set(world["fake"].hosts) <= {"127.0.0.1", "html.duckduckgo.com"} | PAGE_HOSTS
    assert not [u for u in world["web"].fetched if "linkedin" in u]
    logged = core.db.q("SELECT * FROM osint_requests WHERE case_id = ? AND source = 'tiefenrecherche'", (case["id"],))
    assert len(logged) >= 4 and all("linkedin" not in r["url"] for r in logged)
    notes = core.db.q("SELECT * FROM notifications WHERE link = ?", (f"#/recherche/{case['id']}",))
    assert notes and notes[0]["text"].startswith("Tiefenrecherche fertig")

    # In der Recherche, im Markdown-Bericht und im PDF
    full = client.get(f"/api/osint/cases/{case['id']}").json()
    assert full["deep"][0]["id"] == item["id"] and full["deep"][0]["report"] == report and full["deep"][0]["plan"]
    text = osint.report_markdown(full)
    assert "## Tiefenrecherche mit lokaler KI: " in text and "### Kurzfazit" in text
    assert text.index("Tiefenrecherche mit lokaler KI") < text.index("## Rechtlicher Hinweis")
    with_deep = osint_pdf.case_pdf(full, osint.legal_note(full))
    without = osint_pdf.case_pdf({**full, "deep": []}, osint.legal_note(full))
    assert with_deep.startswith(b"%PDF") and len(with_deep) > len(without) + 1500
    pdf = client.post(f"/api/osint/cases/{case['id']}/report")
    assert pdf.status_code == 200, pdf.text

    md = client.get(f"/api/osint/tiefenrecherche/{item['id']}/bericht.md")
    assert md.status_code == 200 and md.text == report and "attachment" in md.headers["content-disposition"]
    listing = client.get("/api/osint/tiefenrecherche").json()
    assert listing["ready"] and listing["items"][0]["case_target"] == TARGET and 60 in listing["durations"]
    meta = client.get("/api/osint/meta").json()
    assert meta["deep"] == {"ready": True, "reason": "", "model": "qwen3:8b", "durations": listing["durations"]}
    assert client.get("/api/lokal/recherche").status_code in (404, 405)  # gibt es unter Lokale KI nicht mehr


def test_starts_by_itself_when_the_case_is_finished(world, core):
    client, user = world["client"], world["user"]
    response = client.post("/api/osint/cases", json={
        "kind": "domain", "target": "polarstern-logistik.example", "purpose": "lieferantenpruefung",
        "options": {"deep_minutes": 45, "deep_question": "Wer betreibt die Website wirklich?"}})
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["options"]["deep_minutes"] == 45
    row = core.db.one("SELECT * FROM osint_cases WHERE id = ?", (created["id"],))
    osint._finish(core, row, user, Report("domain", row["target"]), [], "fertig", time.monotonic())
    deep = osint.get_case(core, created["id"], user)["deep"]
    assert len(deep) == 1 and deep[0]["question"] == "Wer betreibt die Website wirklich?"
    assert deep[0]["budget_minutes"] == 45 and deep[0]["status"] == "wartet"

    # Nicht startklar: schon beim Anlegen abgelehnt; geht es erst später nicht, steht der Grund in der Recherche
    core.set("local_model", "")
    refused = client.post("/api/osint/cases", json={"kind": "company", "target": TARGET, "purpose": "lieferantenpruefung",
                                                    "options": {"deep_minutes": 60}})
    assert refused.status_code == 409 and "lokales Modell" in refused.json()["detail"]
    case = osint.create_case(core, user, "company", TARGET, "lieferantenpruefung", "", {"deep_minutes": 60})
    row = core.db.one("SELECT * FROM osint_cases WHERE id = ?", (case["id"],))
    osint._finish(core, row, user, Report("company", TARGET), [], "fertig", time.monotonic())
    again = osint.get_case(core, case["id"], user)
    assert again["deep"] == [] and "lokales Modell" in again["options"]["deep_error"]
    # Sanktionsabgleich und IP-Prüfung: Option wird ignoriert
    ip = client.post("/api/osint/cases", json={"kind": "ip", "target": "203.0.113.10", "purpose": "angriffsflaeche",
                                               "options": {"deep_minutes": 60}})
    assert ip.status_code == 200 and "deep_minutes" not in ip.json()["options"]


def test_stop_writes_report_from_what_is_there_and_cancel_discards(world, core):
    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    item = service.start(user, case["id"], QUESTION, 60)
    calls = {"n": 0}
    original = research_mod._Job.read

    async def read_then_stop(self, index, hit):
        calls["n"] += 1
        result = await original(self, index, hit)
        if calls["n"] == 2:
            service.stop(item["id"], user)
        return result

    research_mod._Job.read = read_then_stop
    try:
        done = run(service.run(item["id"]))
    finally:
        research_mod._Job.read = original
    assert done["status"] == "fertig" and done["early"] and "vorzeitig beendet" in done["report"]
    assert done["counts"]["pages"] <= 2

    second = service.start(user, case["id"], QUESTION + " (zweiter Lauf)", 60)
    service.stop(second["id"], user, cancel=True)
    assert service.get(second["id"], None)["status"] == "abgebrochen"
    with pytest.raises(research_mod.ResearchError):
        service.stop(second["id"], user)


def test_resumes_after_restart_where_it_stopped(world, core):
    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    item = service.start(user, case["id"], QUESTION, 60)
    url = "https://www.logistik-heute.example/polarstern-rostock"
    # Stand wie nach einem Absturz mitten in der Recherche: Plan steht, erste Teilfrage fertig
    state = {"plan": [{"q": "Wie hat sich die Polarstern Logistik GmbH seit 2024 wirtschaftlich entwickelt?",
                       "status": "fertig", "depth": 1},
                      {"q": "Welche öffentlichen Aufträge und Zertifikate hat die Firma?", "status": "offen", "depth": 1}],
             "sources": [{"n": 1, "url": url, "title": "Polarstern Logistik eröffnet Lager in Rostock"}],
             "notes": [{"q": 0, "text": "Neues Lager in Rostock mit 140 Arbeitsplätzen seit März 2026.", "src": 1}],
             "seen": [url], "log": [], "searches": 2, "pages": 1}
    core.db.x("UPDATE local_research SET status = 'laeuft', started_at = 1, used_seconds = 600, state = ? WHERE id = ?",
              (json.dumps(state), item["id"]))
    assert service.next_id() == item["id"]
    done = run(service.run(item["id"]))
    assert done["status"] == "fertig"
    assert any("neu gestartet" in e["text"] for e in done["log"])
    assert not any("Plan:" in e["text"] for e in done["log"])  # nicht neu geplant
    assert done["counts"]["pages"] > 1 and url in done["report"]
    assert done["used_minutes"] >= 10


def test_waits_when_the_model_is_unreachable_and_fails_cleanly(world, core, monkeypatch):
    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    world["fake"].online = False
    monkeypatch.setattr(research_mod, "RETRY_WAIT", 0.05)
    item = service.start(user, case["id"], QUESTION, 5)
    core.db.x("UPDATE local_research SET budget_seconds = 1 WHERE id = ?", (item["id"],))
    done = run(service.run(item["id"]))
    assert done["status"] == "fehler" and done["error"]


def test_needs_model_search_a_finished_case_and_osint_rights(world, core):
    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    core.set("local_model", "")
    assert "lokales Modell" in service.ready()
    with pytest.raises(research_mod.ResearchError) as err:
        service.start(user, case["id"], QUESTION)
    assert err.value.status == 409
    core.set("local_model", "qwen3:8b")
    core.set("search_provider", "aus")
    assert "Websuche" in service.ready()
    core.set("search_provider", "duckduckgo")
    with pytest.raises(research_mod.ResearchError) as err:
        service.start(user, "", QUESTION)  # ohne Recherche
    assert "OSINT-Recherche" in str(err.value)
    with pytest.raises(research_mod.ResearchError) as err:
        service.start(user, "gibt-es-nicht", QUESTION)
    assert err.value.status == 404
    with pytest.raises(research_mod.ResearchError):
        service.start(user, case["id"], "kurz")
    running = osint.create_case(core, user, "company", "Nordlicht Handel GmbH", "lieferantenpruefung", "")
    with pytest.raises(research_mod.ResearchError) as err:
        service.start(user, running["id"], QUESTION)
    assert err.value.status == 409
    sanctions_only = finished_case(core, user, kind="person", target="Max Beispiel")
    with pytest.raises(research_mod.ResearchError) as err:
        service.start(user, sanctions_only["id"], QUESTION)
    assert "Sanktionsabgleich" in str(err.value)
    core.set("osint_enabled", "0")
    with pytest.raises(research_mod.ResearchError) as err:
        service.start(user, case["id"], QUESTION)
    assert err.value.status == 403


def test_personcheck_keeps_to_professional_facts(world, core):
    user = world["user"]
    case = finished_case(core, user, kind="personcheck", target="Hanna Wendelmoor", options={"legitimate": True})
    item = research(core).start(user, case["id"], "", 15)
    job = research_mod._Job(research(core), research(core)._row(item["id"]))
    job.seed()
    frame = job.frame()
    assert "nur beruflich-öffentliche Angaben" in frame and "Familie" in frame and "Hanna Wendelmoor" in frame


def test_deleting_the_case_deletes_its_deep_research(world, core):
    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    item = service.start(user, case["id"], QUESTION, 30)
    world["client"].delete(f"/api/osint/cases/{case['id']}")
    with pytest.raises(research_mod.ResearchError):
        service.get(item["id"], None)


def test_employees_only_see_their_own(world, core):
    from .conftest import EMPLOYEE, login_as, make_user

    case = finished_case(core, world["user"])
    item = research(core).start(world["user"], case["id"], QUESTION, 15)
    world["client"].put("/api/settings", json={"osint_roles": "admin,manager,mitarbeiter"})
    make_user(world["client"], EMPLOYEE)
    client = login_as(world["client"].app, EMPLOYEE)
    assert client.get(f"/api/osint/tiefenrecherche/{item['id']}").status_code == 404
    assert client.get("/api/osint/tiefenrecherche").json()["items"] == []
    assert client.post(f"/api/osint/cases/{case['id']}/tiefenrecherche", json={}).status_code == 404
    assert client.post(f"/api/osint/tiefenrecherche/{item['id']}/stopp", json={}).status_code == 404
    world["client"].put("/api/settings", json={"osint_roles": "admin"})
    assert client.get("/api/osint/tiefenrecherche").status_code == 403


def test_report_goes_into_a_knowledge_base(world, core):
    from .conftest import make_kb

    user = world["user"]
    service = research(core)
    case = finished_case(core, user)
    item = service.start(user, case["id"], QUESTION, 15)
    run(service.run(item["id"]))
    kb_id = make_kb(world["client"], "Recherchen")
    saved = world["client"].post(f"/api/osint/tiefenrecherche/{item['id']}/ablegen", json={"kb_id": kb_id})
    assert saved.status_code == 200, saved.text
    assert saved.json()["filename"].startswith("Von Ægis/Tiefenrecherche Gibt es Hinweise")


def test_chat_tools_and_no_mode_switch_by_accident(world, core):
    names = {t.name for t in TOOLS}
    assert {"deep_research", "deep_research_status", "deep_research_stop", "deep_research_report"} <= names
    assert TOOLS_BY_NAME["deep_research"].category == "OSINT"
    assert parse_switch("Starte eine lokale Tiefenrecherche zu Polarstern") is None
    assert parse_switch("Wechsle in den lokalen Modus") == ("lokal", "")
    lean = {t.name for t in lean_tools(TOOLS, "Recherchier danach stundenlang tief zu der Firma")}
    assert {"deep_research", "osint_company"} <= lean
    user = world["user"]
    conv = create_conversation(core, user["id"])
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    assert "fehler" in run(TOOLS_BY_NAME["deep_research"].handler(ctx))  # noch keine Recherche
    case = finished_case(core, user)
    started = run(TOOLS_BY_NAME["deep_research"].handler(ctx, minuten=20))  # nimmt die neueste Recherche
    assert started["gestartet"]["status"] == "Wartet" and "20 Minuten" in started["hinweis"]
    assert started["gestartet"]["recherche"] == case["id"] and started["gestartet"]["link"] == f"#/recherche/{case['id']}"
    rid = started["gestartet"]["id"]
    status = run(TOOLS_BY_NAME["deep_research_status"].handler(ctx))
    assert status["recherchen"][0]["id"] == rid and status["recherchen"][0]["gegenstand"] == TARGET
    run(research(core).run(rid))
    detail = run(TOOLS_BY_NAME["deep_research_status"].handler(ctx, id=rid))
    assert detail["bericht_fertig"] and detail["plan"]
    report = run(TOOLS_BY_NAME["deep_research_report"].handler(ctx))
    assert report["bericht"].startswith("# ") and report["link"] == f"#/recherche/{case['id']}"
    assert "fehler" in run(TOOLS_BY_NAME["deep_research_stop"].handler(ctx))
    # ohne OSINT-Freigabe gibt es die Werkzeuge nicht
    core.set("osint_enabled", "0")
    assert not TOOLS_BY_NAME["deep_research"].available(ctx)


def test_chat_check_company_and_then_research_deeply(world, core):
    """„Prüfe die Polarstern Logistik GmbH und recherchiere danach zwei Stunden tief.“"""
    user = world["user"]
    world["client"].put("/api/settings", json={"openregister_api_key": fx.OPENREGISTER_KEY})
    conv = create_conversation(core, user["id"])
    ctx = ToolContext(core=core, user=user, conversation_id=conv["id"])
    out = run(TOOLS_BY_NAME["osint_company"].handler(ctx, name=TARGET, tiefenrecherche_minuten=120))
    assert "fehler" not in out, out
    deep = out["tiefenrecherche"]
    assert deep["zeitbudget_minuten"] == 120 and deep["status"] == "Wartet" and TARGET in deep["frage"]
    case_id = research(core).get(deep["id"], None)["case_id"]
    assert osint.get_case(core, case_id, user)["options"]["deep_minutes"] == 120
    core.set("local_model", "")
    refused = run(TOOLS_BY_NAME["osint_domain"].handler(ctx, domain="polarstern-logistik.example",
                                                         purpose="lieferantenpruefung", tiefenrecherche_minuten=60))
    assert "lokales Modell" in refused["fehler"]
