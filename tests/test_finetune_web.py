"""Feintuning: Trainingsdaten aus dem Web, fertige Datensätze und Modelle umbenennen."""
from __future__ import annotations

import asyncio
import json
import time

import httpx

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.db import now
from aegis.finetune import presets
from aegis.finetune import web
from aegis.radar import net

from .conftest import login_as, make_user
from .test_finetune import FakeOllama, _ctx, run

FAQ_PAGE = """<html><head><title>Hilfe – Beispiel GmbH</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
 {"@type": "Question", "name": "Wie lange dauert der Versand?",
  "acceptedAnswer": {"@type": "Answer", "text": "In der Regel zwei bis drei Werktage innerhalb Deutschlands."}}]}</script>
</head><body>
<nav><a href="/hilfe/versand">Versand</a> <a href="/hilfe/rueckgabe">Rückgabe</a> <a href="/shop/">Shop</a>
<a href="/login">Anmelden</a> <a href="https://www.facebook.com/beispiel">Facebook</a> <a href="/hilfe/privat/intern">x</a></nav>
<div class="cookie-banner">Wir nutzen Cookies. <button>OK</button></div>
<main>
<h1>Hilfe</h1>
<details><summary>Kann ich meine Bestellung ändern?</summary><p>Ja, solange sie noch nicht versendet ist – über „Meine Bestellungen“.</p></details>
<dl><dt>Welche Zahlungsarten gibt es?</dt><dd>Rechnung, Lastschrift, Kreditkarte und PayPal.</dd></dl>
<h2>Wie erreiche ich den Kundenservice?</h2>
<p>Montag bis Freitag von 8 bis 18 Uhr telefonisch unter 0800 123456 oder jederzeit per Mail.</p>
<h2>Über uns</h2>
<p>Die Beispiel GmbH verkauft seit 1998 Gartenmöbel aus nachhaltigem Holz. Alle Möbel werden in Deutschland gefertigt
und kommen mit fünf Jahren Garantie. Ersatzteile liefern wir mindestens zehn Jahre nach dem Kauf.</p>
</main><footer>© 2026 Beispiel GmbH – Alle Rechte vorbehalten</footer></body></html>"""

SUB_PAGE = """<html><head><title>{title}</title></head><body><main><h1>{title}</h1>
<p>{body}</p><a href="/hilfe/">zurück</a></main></body></html>"""

ROBOTS = "User-agent: *\nDisallow: /hilfe/privat/\n"


def site(log: list[str] | None = None) -> httpx.MockTransport:
    pages = {
        "/robots.txt": (ROBOTS, "text/plain"),
        "/hilfe/": (FAQ_PAGE, "text/html; charset=utf-8"),
        "/hilfe/versand": (SUB_PAGE.format(title="Versand", body="Wir versenden mit DHL. Ab 50 Euro Bestellwert ist "
                                           "der Versand kostenlos, darunter kostet er 4,90 Euro. Expressversand ist "
                                           "gegen Aufpreis möglich und dauert einen Werktag."), "text/html"),
        "/hilfe/rueckgabe": (SUB_PAGE.format(title="Rückgabe", body="Sie können Möbel innerhalb von 30 Tagen "
                                             "zurückgeben. Die Abholung organisieren wir kostenlos, wenn Sie den "
                                             "Rückgabewunsch über das Kundenkonto melden."), "text/html"),
        "/hilfe/privat/intern": ("<html><main><p>geheim</p></main></html>", "text/html"),
        "/shop/": ("<html><main><p>Shop</p></main></html>", "text/html"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append(f"{request.url.path} {request.headers.get('user-agent', '')}")
        hit = pages.get(request.url.path)
        if not hit:
            return httpx.Response(404, text="nicht da")
        return httpx.Response(200, text=hit[0], headers={"content-type": hit[1]})
    return httpx.MockTransport(handler)


def setup_function():
    net.reset_caches()


# --- Seiten auslesen ---------------------------------------------------------------------------------
def test_faq_pairs_and_main_text_without_boilerplate():
    pairs = dict(web.faq_pairs(FAQ_PAGE))
    assert pairs["Wie lange dauert der Versand?"].startswith("In der Regel zwei bis drei Werktage")
    assert "Meine Bestellungen" in pairs["Kann ich meine Bestellung ändern?"]
    assert pairs["Welche Zahlungsarten gibt es?"].startswith("Rechnung")
    assert "0800 123456" in pairs["Wie erreiche ich den Kundenservice?"]
    assert "Über uns" not in pairs  # kein Fragezeichen → keine Frage
    text = web.main_text(FAQ_PAGE)
    assert "Gartenmöbel" in text and "## Über uns" in text
    assert "Cookies" not in text and "Anmelden" not in text and "Alle Rechte vorbehalten" not in text
    assert web.title_of(FAQ_PAGE) == "Hilfe – Beispiel GmbH"


def test_url_rules():
    assert web.parse_urls("beispiel.de/faq, https://beispiel.de/faq#oben\nhttps://x.de/?utm_source=a&id=3") == [
        "https://beispiel.de/faq", "https://x.de/?id=3"]
    assert "soziale Netzwerke" in web.blocked_reason("https://www.instagram.com/firma")
    assert web.blocked_reason("https://beispiel.de/login") == "Anmelde- oder Kontoseite"
    assert web.blocked_reason("ftp://beispiel.de/") == "keine gültige Webadresse"
    assert web.blocked_reason("https://beispiel.de/hilfe/") == ""


def test_scrape_area_respects_robots_scope_and_social_networks():
    log: list[str] = []
    result = run(web.scrape(["https://beispiel.de/hilfe/"], "bereich", 10, transport=site(log), delay=0))
    urls = [p["url"] for p in result["pages"]]
    assert urls == ["https://beispiel.de/hilfe/", "https://beispiel.de/hilfe/versand", "https://beispiel.de/hilfe/rueckgabe"]
    skipped = {s["url"]: s["reason"] for s in result["skipped"]}
    assert skipped["https://beispiel.de/hilfe/privat/intern"] == "robots.txt verbietet das Auslesen"
    assert not any("/shop/" in line or "/login" in line for line in log)  # außerhalb des Bereichs bzw. Anmeldung
    assert not any("facebook" in line for line in log)
    assert all("AegisTraining" in line for line in log)  # eigener User-Agent
    assert len(result["pages"][0]["faq"]) == 4
    # „Nur diese Seiten“: keine Links verfolgen
    only = run(web.scrape(["https://beispiel.de/hilfe/versand"], "seiten", 10, transport=site(), delay=0))
    assert [p["url"] for p in only["pages"]] == ["https://beispiel.de/hilfe/versand"]
    # Seitenlimit
    limited = run(web.scrape(["https://beispiel.de/hilfe/"], "bereich", 2, transport=site(), delay=0))
    assert len(limited["pages"]) == 2


def test_scrape_waits_between_pages_of_one_host():
    started = time.monotonic()
    run(web.scrape(["https://beispiel.de/hilfe/versand", "https://beispiel.de/hilfe/rueckgabe"], "seiten",
                   transport=site(), delay=0.3))
    assert time.monotonic() - started >= 0.3


def test_web_source_builds_examples(admin, core):
    core.http_transport = site()
    core.finetune.web_delay = 0
    dataset = admin.post("/api/finetune/datasets", json={"name": "Hilfe-Seiten", "kind": "wissen",
                                                           "teacher": "ohne"}).json()
    response = admin.post(f"/api/finetune/datasets/{dataset['id']}/web",
                          json={"urls": "https://beispiel.de/hilfe/", "mode": "bereich", "max_pages": 10})
    assert response.status_code == 200, response.text
    for _ in range(100):
        current = admin.get(f"/api/finetune/datasets/{dataset['id']}").json()
        if not current["generating"]:
            break
        time.sleep(0.05)
    assert current["status"] == "bereit", current["error"]
    items = admin.get(f"/api/finetune/datasets/{dataset['id']}/examples?limit=200").json()["items"]
    web_items = [e for e in items if e["origin"] == "web"]
    prompts = {e["prompt"] for e in web_items}
    assert "Wie lange dauert der Versand?" in prompts and "Welche Zahlungsarten gibt es?" in prompts
    assert len(web_items) > 4  # FAQ plus Beispiele aus dem Text der Unterseiten
    assert any(e["source"] == "https://beispiel.de/hilfe/" for e in web_items)
    summary = current["sources"]["web"]
    assert len(summary["pages"]) == 3 and summary["pages"][0]["faq"] == 4
    assert summary["skipped"][0]["reason"] == "robots.txt verbietet das Auslesen"
    assert "text" not in summary["pages"][0]  # nur Übersicht in den Quellen, kein Volltext
    # nur soziale Netzwerke → verständlicher Fehler
    response = admin.post(f"/api/finetune/datasets/{dataset['id']}/web", json={"urls": ["instagram.com/firma"]})
    assert response.status_code == 422 and "soziale Netzwerke" in response.json()["detail"]


def test_web_in_chat(admin, core):
    core.http_transport = site()
    core.finetune.web_delay = 0
    ctx = _ctx(core)
    tool = TOOLS_BY_NAME["finetune_dataset"]
    out = run(tool.handler(ctx, action="anlegen", name="Hilfe", kind="wissen", adressen=["https://beispiel.de/hilfe/versand"]))
    assert out["liest_webseiten"] and out["adressen"] == ["https://beispiel.de/hilfe/versand"]
    assert "robots.txt" in out["hinweis"]


# --- Fertige Datensätze --------------------------------------------------------------------------------
def test_presets_are_complete_and_filled():
    for key, preset in presets.PRESETS.items():
        if preset.get("test_flows"):  # made by a generator, checked in tests/test_finetune_klicks.py
            continue
        assert len(preset["examples"]) >= 20 and len(preset["tests"]) >= 3, key
        prompts = [q for q, _ in preset["examples"]] + [q for q, _ in preset["tests"]]
        assert len(prompts) == len(set(prompts)), f"{key}: doppelte Fragen"
    data = presets.materialize("aegis-identitaet", "Nordlicht GmbH", "Ægis")
    assert data["system"].startswith("Du bist Ægis, der KI-Assistent von Nordlicht GmbH")
    assert all("{" not in e["prompt"] + e["response"] for e in data["examples"] + data["tests"])
    assert data["traits"]["name"] == "Ægis"


def test_create_dataset_from_preset(admin, core):
    core.set("company_name", "Nordlicht GmbH")
    listed = admin.get("/api/finetune/presets").json()["presets"]
    assert {p["key"] for p in listed} == set(presets.PRESETS)
    meta = admin.get("/api/finetune/meta").json()
    assert len(meta["dataset_presets"]) == len(presets.PRESETS)
    created = admin.post("/api/finetune/presets/aegis-identitaet", json={"assistant": "Ægis"}).json()
    assert created["name"] == "Ægis – Identität und Haltung" and created["kind"] == "charakter"
    total = len(presets.PRESETS["aegis-identitaet"]["examples"]) + len(presets.PRESETS["aegis-identitaet"]["tests"])
    assert created["examples"] == created["approved"] == total
    assert created["tests"] == len(presets.PRESETS["aegis-identitaet"]["tests"])
    assert not created["sensitive"]
    items = admin.get(f"/api/finetune/datasets/{created['id']}/examples?limit=200").json()["items"]
    assert any("Nordlicht GmbH" in e["response"] for e in items) and all(e["origin"] == "vorlage" for e in items)
    plan = admin.post("/api/finetune/plan", json={"dataset_id": created["id"], "base_model": "llama3.2-1b"})
    assert plan.status_code == 200 and plan.json()["params"]["iters"] > 0  # sofort trainierbar
    assert admin.post("/api/finetune/presets/gibtsnicht", json={}).status_code == 422
    # im Chat
    out = run(TOOLS_BY_NAME["finetune_dataset"].handler(_ctx(core), action="vorlage", vorlage="datenschutz"))
    assert out["angelegt"] and out["testfragen"] == 4 and "Datenschutz" in out["name"]
    listing = run(TOOLS_BY_NAME["finetune_dataset"].handler(_ctx(core), action="vorlagen"))
    assert len(listing["vorlagen"]) == len(presets.PRESETS)


# --- Modelle umbenennen --------------------------------------------------------------------------------
def _deployed_job(core, fake: FakeOllama, model_name: str = "aegis-sicherheit:v1") -> str:
    job_id = "job" + str(len(fake.models))
    core.db.x("INSERT INTO ft_jobs(id, name, dataset_id, base_key, params, status, result, model_name, created_at) "
              "VALUES(?,?,?,?,?,?,?,?,?)", (job_id, "Sicherheit", None, "mistral-7b", "{}", "fertig",
                                            json.dumps({"deployed": True, "deploy_mode": "adapter"}), model_name, now()))
    fake.models.append(model_name)
    from aegis.localai import models
    models.register_model(core, model_name, "feintuning", label="Sicherheit (Feintuning)", base="mistral:7b",
                          meta={"job_id": job_id})
    return job_id


def test_rename_finetuned_model_to_aegis(admin, core):
    fake = FakeOllama()
    core.finetune.ollama_override = fake
    job_id = _deployed_job(core, fake)
    core.set("local_model", "aegis-sicherheit:v1")
    response = admin.post("/api/finetune/models/rename", json={"model": "aegis-sicherheit:v1", "label": "Ægis"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["model"] == "aegis" and result["label"] == "Ægis" and result["renamed"]
    assert "aegis" in fake.models and "aegis-sicherheit:v1" not in fake.models
    assert fake.created[-1] == {"name": "aegis", "base": "aegis-sicherheit:v1", "files": [], "system": "",
                                "mode": "copy", "quantize": None}
    job = admin.get(f"/api/finetune/jobs/{job_id}").json()
    assert job["model_name"] == "aegis" and job["model_label"] == "Ægis"
    from aegis.localai import models
    assert models.get(core, "aegis")["label"] == "Ægis" and models.get(core, "aegis")["source"] == "feintuning"
    assert models.get(core, "aegis-sicherheit:v1") is None
    assert core.get("local_model") == "aegis"  # aktiver Lokal-Modus zieht mit
    assert any("Lokal-Modus" in n for n in result["notes"])
    # nur Anzeigename ändern, Kennung bleibt
    again = admin.post("/api/finetune/models/rename", json={"model": "aegis", "label": "Ægis Sicherheit",
                                                            "name": "aegis"}).json()
    assert again["model"] == "aegis" and not again["renamed"] and models.get(core, "aegis")["label"] == "Ægis Sicherheit"


def test_rename_rules(admin, core):
    fake = FakeOllama()
    core.finetune.ollama_override = fake
    _deployed_job(core, fake)
    taken = admin.post("/api/finetune/models/rename", json={"model": "aegis-sicherheit:v1", "label": "Mistral",
                                                            "name": "mistral:7b"})
    assert taken.status_code == 422 and "schon vergeben" in taken.json()["detail"]
    bad = admin.post("/api/finetune/models/rename", json={"model": "aegis-sicherheit:v1", "label": "x", "name": "Groß Buchstaben"})
    assert bad.status_code == 422 and "Kleinbuchstaben" in bad.json()["detail"]
    # andere lokale Modelle: nur Admins
    core.set("finetune_roles", "admin,mitarbeiter")
    worker = {"name": "Mia Muster", "email": "mia@example.com", "password": "Sehr-geheim-12345"}
    make_user(admin, worker)
    member = login_as(admin.app, worker)
    denied = member.post("/api/finetune/models/rename", json={"model": "mistral:7b", "label": "Ægis"})
    assert denied.status_code == 403
    ok = admin.post("/api/finetune/models/rename", json={"model": "mistral:7b", "label": "Ægis Basis"}).json()
    assert ok["model"] == "aegis-basis" and ok["renamed"] and ok["job_id"] == ""
    # liegt nicht auf diesem Rechner (z. B. auf dem Mac, am Pi bedient): nur Anzeigename
    far = admin.post("/api/finetune/models/rename", json={"model": "qwen3:8b", "label": "Ægis Groß"}).json()
    assert not far["renamed"] and far["model"] == "qwen3:8b" and "nicht auf diesem Rechner" in far["notes"][0]


def test_rename_in_chat(admin, core):
    fake = FakeOllama()
    core.finetune.ollama_override = fake
    _deployed_job(core, fake)
    out = run(TOOLS_BY_NAME["finetune_rename_model"].handler(_ctx(core), modell="Sicherheit", neuer_name="Ægis"))
    assert out["umbenannt"] and out["kennung"] == "aegis" and out["vorher"] == "aegis-sicherheit:v1"
