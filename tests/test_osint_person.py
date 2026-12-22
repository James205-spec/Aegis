"""OSINT – Personenprüfung: Kandidaten aus dem Handelsregister, Standort, Bild-Metadaten, Firmen, Websites,
Lokalpresse, Rechtsrahmen. Alle Quellen nachgestellt (tests/osint_personfixtures.py)."""
from __future__ import annotations

import json

from aegis.osint import person, service

from . import osint_fixtures as fx  # noqa: F401
from . import osint_personfixtures as pfx
from .test_osint import osint, registered  # noqa: F401 – Fixtures

DORF = {"lat": pfx.DORF[0], "lon": pfx.DORF[1], "radius_km": 10, "name": "Dörpstedt", "label": "Dörpstedt, Amt Kropp-Stapelholm",
        "state": "Schleswig-Holstein", "county": "Schleswig-Flensburg", "country": "DE"}


def check(client, mode="tief", location=None, image_token="", note="Pachtvertrag Hofstelle, Verhandlung am 20.11.",
          purpose="geschaeftspartner", **extra) -> dict:
    options = {"mode": mode, "legitimate": True, **extra}
    if location:
        options["location"] = location
    if image_token:
        options["image_token"] = image_token
    response = client.post("/api/osint/cases?wait=1", json={"kind": "personcheck", "target": pfx.NAME,
                                                           "purpose": purpose, "note": note, "options": options})
    assert response.status_code == 200, response.text
    case = response.json()
    assert case["status"] == "fertig", case
    return case


def cand(case: dict, n: int = 1) -> dict:
    return case["result"]["sections"]["person"]["candidates"][n - 1]


# --- Bausteine -----------------------------------------------------------------------------------------
def test_name_helpers():
    assert person.split_name("Hanna Wendelmoor") == ("Hanna", "Wendelmoor")
    assert person.split_name("Karl Theodor von Stein") == ("Karl Theodor", "von Stein")
    assert person.contains_name("Geschäftsführerin Hanna Wendelmoor nahm teil", "Hanna Wendelmoor")
    assert person.contains_name("Herr Jürgen Müller", "Juergen Mueller")
    assert not person.contains_name("Hannah Wendelmoor-Kühl", "Hanna Wendelmoor")
    assert person.share_percent(0.5) == 50 and person.share_percent(0.04) == 4 and person.share_percent(25) == 25


def test_ranking_uses_distance_birth_year_and_never_mixes_people():
    raw = [{**p, "birth_year": p["date_of_birth"][:4]} for p in pfx.PEOPLE]
    places = {"dorpstedt": {"lat": 54.4301, "lon": 9.3826}, "munchen": {"lat": 48.1371, "lon": 11.5754},
              "koln": {"lat": 50.9384, "lon": 6.9599}}
    ranked = person.rank(raw, pfx.NAME, DORF, places, None)
    assert [r["city"] for r in ranked] == ["Dörpstedt", "München", "Köln"]  # „Hannes Wendel“ ist nicht gleichnamig
    assert ranked[0]["match"] >= 90 and ranked[1]["match"] < 50
    assert any("im Umkreis" in reason for reason in ranked[0]["reasons"])
    by_year = person.rank(raw, pfx.NAME, None, {}, None, "1991")
    assert by_year[0]["city"] == "München" and "Geburtsjahr weicht ab" in by_year[1]["reasons"]


def test_explicit_statements_only_with_quote():
    from aegis.osint.report import Report
    from aegis.osint.webintel import parse_html

    c = person.new_candidate(1, {"id": "x", "name": pfx.NAME, "city": "Dörpstedt", "birth_year": "1979", "active": True,
                                  "match": 90, "reasons": [], "distance_km": 0, "geo": None})
    pages = [{"kind": "about", "url": "https://a.example/ueber-uns", "parsed": parse_html(
        "<p>Peter Wendelmoor ist verheiratet. Hanna Wendelmoor hilft sonntags im Gasthof.</p>"
        "<p>Familie Wendelmoor wohnt seit Generationen im Dorf.</p>")}]
    person.scan_pages(Report("personcheck", pfx.NAME), c, pages, "Gasthof", "a.example")
    assert c["family"]["status"] == ""  # „verheiratet“ bezieht sich auf Peter, nicht auf Hanna
    assert c["relations"] == []  # gleicher Nachname allein ergibt keine Verwandtschaft
    assert c["mentions"] and "hilft sonntags" in c["mentions"][0]["snippet"]


def test_validation_requires_purpose_reason_and_interest(registered):
    def post(**changes):
        body = {"kind": "personcheck", "target": pfx.NAME, "purpose": "geschaeftspartner",
                "note": "Pachtvertrag Hofstelle", "options": {"legitimate": True, "mode": "schnell"}}
        body.update(changes)
        return registered.post("/api/osint/cases?wait=1", json=body)

    assert "Anlass" in post(note="").json()["detail"]
    assert "berechtigtes Interesse" in post(options={"mode": "schnell"}).json()["detail"]
    assert post(purpose="reputation").status_code == 422
    assert "Vor- und Nachnamen" in post(target="Wendelmoor").json()["detail"]
    assert post(target="Hanna Wendelmoor 0171 1234567").status_code == 422
    assert post().status_code == 200


# --- Ablauf ------------------------------------------------------------------------------------------------
def test_deep_check_with_location_builds_the_dossier(registered):
    case = check(registered, location=DORF)
    result = case["result"]
    section = result["sections"]["person"]
    first = cand(case)
    assert case["kind_label"] == "Personenprüfung" and section["phase"] == "tief"
    assert first["city"] == "Dörpstedt" and first["match"] >= 90 and first["birth_year"] == "1979"
    assert [c["city"] for c in section["candidates"]] == ["Dörpstedt", "München", "Köln"]
    # Funktionen und Beteiligungen aus dem Register
    assert first["positions"][0]["company"] == "Wendelmoor Landtechnik GmbH" and first["positions"][0]["active"]
    shares = {h["company"]: h["share"] for h in first["holdings"]}
    assert shares["Wendelmoor Landtechnik GmbH"] == 50 and shares["Bürgerwindpark Treene GmbH & Co. KG"] == 4
    # Verwandtschaft nur, wo eine Quelle sie ausdrücklich nennt – mit Zitat
    rel = {r["name"]: r for r in first["relations"]}
    assert rel["Jens Wendelmoor"]["relation"] == "Bruder" and rel["Jens Wendelmoor"]["confidence"] == "selbst"
    assert "ihr Bruder Jens Wendelmoor" in rel["Jens Wendelmoor"]["quote"]
    assert rel["Peter Wendelmoor"]["relation"] == "Geschwister" and "seiner Schwester" in rel["Peter Wendelmoor"]["quote"]
    assert rel["Ole Thomsen"]["confidence"] == "amtlich"
    assert first["family"]["status"].startswith("verheiratet") and "ist verheiratet" in first["family"]["quote"]
    assert all(r["confidence"] in person.CONFIDENCE and r["source"] for r in first["relations"])
    # gleichnamige Personen anderswo bekommen nichts von der Dorf-Person ab
    assert not cand(case, 2)["mentions"] and not cand(case, 2)["family"]["status"]
    assert "Peter Wendelmoor" not in [r["name"] for r in cand(case, 2)["relations"]]
    # Nachname im Umkreis: Gasthof gefunden, Impressum und Über uns gelesen
    gasthof = section["surname_companies"][0]
    assert gasthof["name"] == "Gasthof Wendelmoor KG" and gasthof["distance_km"] < 10 and gasthof["mentions"] == [1]
    # Bilder: Namensbezug und Arbeitsort, mit Quelle
    kinds = {i["kind"] for i in first["images"]}
    assert kinds == {"namensbezug", "arbeitsort"} and all(i["thumb"].startswith("data:image/jpeg") for i in first["images"])
    # Lokalpresse: voller Name belegt, Nachname + Dorf nur als Hinweis
    press = {a["title"]: a for a in first["press"]}
    local = press["Dörpstedter Landtechnik-Betrieb gewinnt Innovationspreis des Kreises"]
    assert local["regional"] and local["confidence"] == "presse" and "Hanna Wendelmoor" in local["snippet"]
    village = press["Erntefest in Dörpstedt: Feuerwehr ehrt langjährige Mitglieder"]
    assert village["confidence"] == "hinweis" and "unbestätigt" in village["basis"]
    assert any(a["url"] == pfx.ARTICLE_ARCHIVE for a in first["press"])  # Zeitungsarchiv über den Suchdienst
    assert section["local_press"]["regions"][0]["state"] == "Schleswig-Holstein"
    # Websuche: soziale Netzwerke und Personensuchmaschinen werden nicht übernommen
    hosts = {m["host"] for m in first["mentions"]}
    assert "landfrauen-treene.example" in hosts and not any("linkedin" in h or "oertliche" in h for h in hosts)
    requests = registered.get(f"/api/osint/cases/{case['id']}/requests").json()
    assert not any("linkedin" in r["url"] or "dasoertliche" in r["url"] for r in requests if r["source"] == "web")
    assert any(r["source"] == "websearch" for r in requests)
    # Diagramme und Graph
    assert {c["key"] for c in first["charts"]} == {"beteiligungen", "funktionen", "sicherheit"}
    assert result["graph"]["root"] == "p:1" and len(result["graph"]["nodes"]) >= 5
    assert section["omitted"] and any(o["title"] == "Gesichtserkennung" for o in section["omitted"])


def test_without_location_three_candidate_dossiers(registered):
    case = check(registered, mode="schnell")
    section = case["result"]["sections"]["person"]
    assert len(section["candidates"]) == 3 and section["phase"] == "schnell"
    assert any(f["title"].startswith("3 Personen dieses Namens") for f in case["result"]["findings"])
    assert all(c["match"] < 70 for c in section["candidates"])  # ohne Standort keine sichere Zuordnung
    created = [registered.post(f"/api/osint/cases/{case['id']}/candidates/{n}/dossier").json() for n in (1, 2, 3)]
    assert [d["title"] for d in created] == ["Personen-Akte: Hanna Wendelmoor (Dörpstedt)",
                                             "Personen-Akte: Hanna Wendelmoor (München)",
                                             "Personen-Akte: Hanna Wendelmoor (Köln)"]
    item = created[1]["items"][0]
    assert item["data"]["person"][0]["city"] == "München" and "Isar Analytics" in item["content"]


def test_both_modes_publish_the_quick_result_first(registered, monkeypatch):
    seen = []
    original = service._interim

    def spy(core, case, report, http, started):
        original(core, case, report, http, started)
        row = core.db.one("SELECT status, result FROM osint_cases WHERE id = ?", (case["id"],))
        seen.append((row["status"], json.loads(row["result"])["phase"]))

    monkeypatch.setattr(service, "_interim", spy)
    case = check(registered, mode="beides", location=DORF)
    assert seen == [("laeuft", "schnell")]
    assert case["result"]["sections"]["person"]["phase"] == "tief"


def test_reference_image_only_metadata(registered):
    upload = registered.post("/api/osint/person-image", files={"file": ("hof.jpg", pfx.photo_with_gps(), "image/jpeg")})
    assert upload.status_code == 200, upload.text
    info = upload.json()
    assert abs(info["gps"]["lat"] - 54.4268) < 0.001 and info["camera"] and info["thumb"].startswith("data:image/jpeg")
    case = check(registered, image_token=info["token"])
    image = case["result"]["sections"]["person"]["image"]
    assert image["gps"] and cand(case)["city"] == "Dörpstedt"  # Aufnahmeort hilft bei der Zuordnung
    assert any("Aufnahmeort" in r for r in cand(case)["reasons"])
    assert "token" not in json.dumps(case["result"]["sections"]["person"]["image"])
    other = registered.post("/api/osint/cases?wait=1", json={"kind": "personcheck", "target": pfx.NAME,
                                                            "purpose": "geschaeftspartner", "note": "Pachtvertrag Hofstelle",
                                                            "options": {"legitimate": True, "image_token": "falsch"}})
    assert other.status_code == 422


def test_places_and_maps(registered):
    found = registered.get("/api/osint/places", params={"q": "Dörpstedt"}).json()
    assert found[0]["name"] == "Dörpstedt" and found[0]["state"] == "Schleswig-Holstein"
    png = registered.get("/api/osint/map.png", params={"lat": DORF["lat"], "lon": DORF["lon"], "radius": 10})
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
    case = check(registered, mode="schnell", location=DORF)
    assert registered.get(f"/api/osint/cases/{case['id']}/map.png").content[:4] == b"\x89PNG"
    log = registered.get("/api/osint/log").json()
    assert any("tile.openstreetmap.org" in r["url"] for r in log)


def test_case_map_stays_on_the_region():
    from aegis.osint import maps

    cands = [{"n": 1, "city": "Dörpstedt", "geo": {"lat": 54.4301, "lon": 9.3826}},
             {"n": 2, "city": "München", "geo": {"lat": 48.1371, "lon": 11.5754}}]
    markers = maps.static_markers(DORF, cands, {"lat": 54.4268, "lon": 9.3911})
    assert [m["kind"] for m in markers] == ["ziel", "kandidat", "bild"]  # München steht unter der Karte, nicht darauf
    assert len(maps.static_markers(None, cands)) == 2  # ohne Standort alle Wohnorte


def test_register_missing_still_explains(osint):
    response = osint.post("/api/osint/cases?wait=1", json={"kind": "personcheck", "target": pfx.NAME,
                                                          "purpose": "geschaeftspartner", "note": "Pachtvertrag Hofstelle",
                                                          "options": {"legitimate": True, "mode": "schnell"}})
    case = response.json()
    assert case["status"] == "fertig"
    assert any(f["title"] == "Handelsregister nicht eingerichtet" for f in case["result"]["findings"])


def test_report_markdown_and_pdf(registered):
    case = check(registered, location=DORF)
    text = service.report_markdown(case)
    assert "## Hanna Wendelmoor – Kandidat 1" in text and "Bewusst weggelassen" in text
    assert "Keine Gesichtserkennung" in text  # rechtlicher Hinweis der Personenprüfung
    pdf = registered.post(f"/api/osint/cases/{case['id']}/report")
    assert pdf.status_code == 200
    data = registered.get(pdf.json()["url"]).content
    assert data[:5] == b"%PDF-" and len(data) > 20_000


# --- Chat und Telegram ----------------------------------------------------------------------------------
def test_chat_asks_for_place_and_image_then_presents_three_dossiers(registered):
    from .conftest import ask

    message, events = ask(registered, "Prüfe die Person Hanna Wendelmoor")
    assert any(e["type"] == "step" and e.get("name") == "osint_person" for e in events)
    assert "Wohn- oder Arbeitsort" in message["content"] and "Foto" in message["content"]
    assert registered.get("/api/osint/cases").json() == []  # ohne Anlass keine Prüfung

    message, events = ask(registered, "Prüfe die Person Hanna Wendelmoor ohne Ort und Bild – Anlass: Pachtvertrag "
                                      "Hofstelle, berechtigtes Interesse besteht")
    text = message["content"]
    assert "3 Kandidaten" in text and "Dörpstedt" in text and "München" in text and "Köln" in text
    titles = [d["title"] for d in registered.get("/api/osint/dossiers").json()]
    assert sum(t.startswith("Personen-Akte: Hanna Wendelmoor") for t in titles) == 3
    cases = registered.get("/api/osint/cases").json()
    case = next(c for c in cases if c["kind"] == "personcheck")
    assert case["purpose_note"].startswith("Pachtvertrag Hofstelle")
    # die Firmen der gefundenen Person laufen als eigene Firmenprüfungen mit
    assert any(c["kind"] == "company" and c["options"].get("parent") == case["id"] for c in cases)
    assert case["channel"] == "web"


def test_chat_with_place_finds_the_village_person(registered):
    from .conftest import ask

    message, _ = ask(registered, "Suche die Person Hanna Wendelmoor aus Dörpstedt – Anlass: Pachtvertrag Hofstelle, "
                                 "berechtigtes Interesse besteht")
    text = message["content"]
    assert "1. Hanna Wendelmoor, Dörpstedt" in text and "Familienstand: verheiratet" in text
    assert "Jens Wendelmoor: Bruder (Selbstauskunft)" in text
    assert not any(d["title"].startswith("Personen-Akte") for d in registered.get("/api/osint/dossiers").json())


def test_tool_output_keeps_confidence_and_quotes(registered):
    import asyncio

    from aegis.agent import tools
    from aegis.agent.tools import ToolContext
    from aegis.db import now

    core = registered.app.state.core
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = "konv-person"
    core.db.x("INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
              (conv, user["id"], "Test", now(), now()))
    ctx = ToolContext(core=core, user=user, conversation_id=conv)
    out = asyncio.run(tools.osint_person(ctx, pfx.NAME, "Pachtvertrag Hofstelle", ort="Dörpstedt",
                                         berechtigtes_interesse=True))
    first = out["kandidaten"][0]
    assert first["wohnort_laut_register"] == "Dörpstedt" and first["familienstand"]["zitat"]
    bruder = next(v for v in first["verbindungen"] if v["name"] == "Jens Wendelmoor")
    assert bruder["sicherheit"] == "Selbstauskunft" and isinstance(bruder["quelle"], int) and bruder["zitat"]
    assert "Gesichtserkennung" in out["bewusst_weggelassen"]
    assert ctx.sources and all(s["url"].startswith("http") for s in ctx.sources)


def test_telegram_person_check(config, monkeypatch):
    import asyncio

    import httpx

    from aegis.db import now
    from aegis.osint import sanctions
    from aegis.security import hash_password

    from .conftest import standalone_core
    from .test_osint import FakeTelegram

    fx.patch(monkeypatch)
    fake = FakeTelegram()
    core = standalone_core(config, httpx.MockTransport(
        lambda r: fake(r) if r.url.host == "api.telegram.org" else fx.handler(r)))
    core.db.x("INSERT INTO users(email, name, password_hash, role, created_at, telegram_chat_id) VALUES(?,?,?,?,?,?)",
              ("admin@firma.de", "Ada Admin", hash_password("Sehr-Geheim-2026"), "admin", now(), "111"))
    for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                       "embed_provider": "lokal", "embed_model": "hash-384",
                       "openregister_api_key": fx.OPENREGISTER_KEY}.items():
        core.set(key, value)
    # Ohne Verteilung ans KI-Team prüft Ægis selbst (mit Verteilung übernimmt Vera – siehe test_team.py)
    core.set("team_routing", "0")

    async def scenario():
        await sanctions.refresh(core)
        await core.telegram.start(poll=False)
        await core.telegram.handle_update({"update_id": 1, "message": {"chat": {"id": 111, "type": "private"},
                                                                       "text": "Prüfe die Person Hanna Wendelmoor aus "
                                                                               "Dörpstedt – Anlass: Pachtvertrag "
                                                                               "Hofstelle, berechtigtes Interesse"}})
        assert any("Hanna Wendelmoor, Dörpstedt" in text for text in fake.sent[-3:]), fake.sent[-3:]
        await core.telegram.stop()

    asyncio.run(scenario())
    assert core.db.one("SELECT channel FROM osint_cases")["channel"] == "telegram"
    core.close()
