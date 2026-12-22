"""Anhaltspunkte bei OSINT-Aufträgen: Ort als Text, Websites, auf denen die Person öffentlich steht, und die
Tiefenrecherche, die genannte Websites zuerst liest. Quellen nachgestellt wie in den übrigen OSINT-Tests."""
from __future__ import annotations

import asyncio

from aegis.agent import tools as agent_tools
from aegis.agent.tools import ToolContext
from aegis.localai.research import research, seed_urls
from aegis.osint import person
from aegis.osint import service as osint_service

from . import osint_fixtures as fx  # noqa: F401
from . import osint_personfixtures as pfx
from .test_localai_research import finished_case, world  # noqa: F401 – Fixture
from .test_osint import osint, registered  # noqa: F401 – Fixtures
from .test_osint_person import cand, check


# --- Bausteine -----------------------------------------------------------------------------------------------
def test_seed_urls_cleans_and_limits():
    assert seed_urls("wendelmoor.de, https://Verein.example/Vorstand; kein-link max@firma.de") == [
        "https://wendelmoor.de/", "https://verein.example/Vorstand"]
    assert seed_urls(["„https://a.example/x“", "https://a.example/x", ""]) == ["https://a.example/x"]
    assert len(seed_urls([f"site{i}.example" for i in range(20)])) == 8
    assert seed_urls(None) == [] and seed_urls(["localhost", "http://"]) == []


def test_known_sites_marks_social_networks_and_keeps_pages():
    sites = person.known_sites({"websites": ["https://landfrauen-treene.example/vorstand", "linkedin.com/in/hanna"],
                                "domain": "www.wendelmoor-landtechnik.example"})
    assert [(s["host"], s["page"], s["blocked"]) for s in sites] == [
        ("landfrauen-treene.example", True, False), ("linkedin.com", True, True),
        ("wendelmoor-landtechnik.example", False, False)]
    assert osint_service.known_websites({"websites": ["a.example"], "domain": "b.example"}) == ["a.example", "b.example"]


# --- Personenprüfung ------------------------------------------------------------------------------------------
def test_place_as_text_becomes_location(registered):
    case = check(registered, mode="schnell", city="Dörpstedt")
    section = case["result"]["sections"]["person"]
    assert section["location"]["name"] == "Dörpstedt" and section["location"]["from_text"] == "Dörpstedt"
    assert section["location"]["radius_km"] >= 10
    best = cand(case)
    assert best["city"] == "Dörpstedt" and any("im Umkreis" in r for r in best["reasons"])


def test_unknown_place_is_reported_not_guessed(registered):
    case = check(registered, mode="schnell", city="Nirgendwohausen")
    section = case["result"]["sections"]["person"]
    assert section["location"] is None
    assert any(f["title"] == "Ort „Nirgendwohausen“ nicht gefunden" for f in case["result"]["findings"])


def test_named_website_is_read_even_in_quick_check(registered):
    case = check(registered, mode="schnell", city="Dörpstedt",
                 websites=["https://landfrauen-treene.example/vorstand", "https://www.linkedin.com/in/hanna"])
    best = cand(case)
    hosts = [m["host"] for m in best["mentions"]]
    assert "landfrauen-treene.example" in hosts
    assert any(f["label"] == "Auf der angegebenen Website genannt" and f["value"] == "landfrauen-treene.example"
               for f in best["facts"])
    assert any(f["title"] == "linkedin.com nicht abgerufen" for f in case["result"]["findings"])
    logged = registered.app.state.core.db.q("SELECT url FROM osint_requests WHERE case_id = ?", (case["id"],))
    assert logged and not [r for r in logged if "linkedin" in r["url"]]


def test_named_website_finds_person_without_register(osint):  # noqa: F811
    """Ohne Handelsregister-Schlüssel: Die genannte Vereinsseite nennt die Person – daraus wird ein Kandidat."""
    case = check(osint, mode="schnell", websites=["landfrauen-treene.example/vorstand"])
    best = cand(case)
    assert best["via"]["kind"] == "website" and best["via"]["host"] == "landfrauen-treene.example"
    assert any("angegebenen Website" in r for r in best["reasons"])
    assert any(f["label"] == "Gefunden über" and "landfrauen-treene.example" in f["value"]
               for f in case["result"]["facts"])


def test_named_company_site_with_imprint_counts_more(registered):
    case = check(registered, mode="schnell", websites=["wendelmoor-landtechnik.example"])
    best = cand(case)
    assert best["city"] == "Dörpstedt"
    assert any(f["label"] == "Auf der angegebenen Website genannt" for f in best["facts"])


def test_chat_person_check_asks_for_websites_and_passes_them_on(registered, monkeypatch):
    core = registered.app.state.core
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, channel="web")
    asked = asyncio.run(agent_tools.osint_person(ctx, pfx.NAME, anlass="Pachtvertrag Hofstelle, Termin am 28.11.",
                                                 berechtigtes_interesse=True))
    assert "rueckfrage" in asked and "Websites" in asked["rueckfrage"]
    seen = {}
    real = osint_service.create_case

    def spy(*args, **kwargs):
        seen.update(args[6] if len(args) > 6 else kwargs.get("options") or {})
        return real(*args, **kwargs)

    monkeypatch.setattr(agent_tools.osint_service, "create_case", spy)
    out = asyncio.run(agent_tools.osint_person(ctx, pfx.NAME, anlass="Pachtvertrag Hofstelle, Termin am 28.11.",
                                               berechtigtes_interesse=True, ort="Dörpstedt",
                                               websites="landfrauen-treene.example/vorstand"))
    assert out.get("kandidaten"), out
    assert seen["websites"] == ["https://landfrauen-treene.example/vorstand"]


# --- Tiefenrecherche ------------------------------------------------------------------------------------------
def test_deep_research_reads_named_websites_first(world, core):  # noqa: F811
    user = world["user"]
    case = finished_case(core, user)
    seed = "https://www.polarstern-gruppe.example/unternehmen"
    item = research(core).start(user, case["id"], "Wie ist die Polarstern Logistik GmbH aufgestellt?", 15,
                                seeds=[seed, "https://www.linkedin.com/company/polarstern-logistik"])
    done = asyncio.run(research(core).run(item["id"]))
    assert done["status"] == "fertig", done
    log = [e["text"] for e in done["log"]]
    first_read = next(i for i, t in enumerate(log) if t.startswith("Lese:"))
    first_search = next(i for i, t in enumerate(log) if t.startswith("Suche:"))
    assert first_read < first_search, log
    assert any(t.startswith("Übersprungen: www.linkedin.com") for t in log)
    assert world["web"].fetched[0] == seed
    assert not [u for u in world["web"].fetched if "linkedin" in u]
    plan = next(body["messages"] for _m, path, body in world["fake"].requests
                if path == "/api/chat" and "Du planst" in body["messages"][0]["content"])
    assert "Vom Auftraggeber genannte Websites" in plan[1]["content"]


def test_case_option_websites_go_to_auto_started_deep_research(world, core):  # noqa: F811
    user = world["user"]
    case = finished_case(core, user, options={"deep_minutes": 15, "websites": ["polarstern-gruppe.example"]})
    osint_service._start_deep(core, {**case, "user_id": user["id"]})
    items = research(core).list(user, case_id=case["id"])
    row = research(core)._row(items[0]["id"])
    assert '"seeds": ["https://polarstern-gruppe.example/"]' in row["state"]
