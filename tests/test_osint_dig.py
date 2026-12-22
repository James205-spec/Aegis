"""Nachrecherche und Feinschliff der OSINT-Recherche (0.16.0): Personen werden auch über Firmenauszug und Impressum
gefunden, ihre Firmen laufen als eigene Firmenprüfung, Funde werden eine Ebene weiterverfolgt, das 3D-Modell
übersteht Ausfälle der Kartendienste und Modellkennungen werden so angenommen, wie man sie eintippt.

Alle Quellen sind nachgestellt – die Tests brauchen kein Internet.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aegis import llm
from aegis.llm import openai_compat
from aegis.llm.base import ToolCall
from aegis.osint import geo, net, person
from aegis.osint.net import OsintHttp, SourceError
from aegis.osint.report import Report

from . import osint_fixtures as fx
from . import osint_personfixtures as pfx
from .test_osint import osint, registered, run, titles  # noqa: F401 – Fixtures


def check_person(client, name: str, **options) -> dict:
    response = client.post("/api/osint/cases?wait=1", json={
        "kind": "personcheck", "target": name, "purpose": "geschaeftspartner",
        "note": "Pachtvertrag Hofstelle, Verhandlung am 20.11.", "options": {"legitimate": True, "mode": "schnell", **options}})
    assert response.status_code == 200, response.text
    return response.json()


def people(case: dict) -> dict:
    return case["result"]["sections"]["person"]


# --- Personen finden -------------------------------------------------------------------------------------------
def test_name_matching_tolerates_titles_and_middle_names_but_not_other_people():
    assert person.person_match("Hanna Wendelmoor", "Hanna Marie Wendelmoor") >= 0.9
    assert person.person_match("Matthias Oberländer", "Dr. Matthias Johann Oberländer") >= 0.9
    assert person.person_match("Matthias Oberlaender", "Matthias Oberländer") >= 0.9  # Umlaut ausgeschrieben
    assert person.person_match("Wendelmoor, Hanna", "Hanna Wendelmoor") >= 0.9
    assert person.person_match("Max Müller", "Moritz Müller") == 0  # gleicher Nachname reicht nie
    assert person.person_match("Hanna Wendelmoor", "Hanna Wendel") == 0
    assert person.clean_name("Prof. Dr. med. Hanna Wendelmoor ") == "Hanna Wendelmoor"
    queries = person.name_queries("Dr. Matthias Johann Oberländer")
    assert queries[0] == "Matthias Johann Oberländer" and "Matthias Oberländer" in queries and queries[-1] == "Oberländer"
    assert "Max Müller" in person.name_queries("Max Mueller")
    assert all("Michäl" not in q for q in person.name_queries("Michael Mueller"))  # Vornamen bleiben, wie sie sind


def test_person_with_title_and_second_first_name_is_found(registered):
    case = check_person(registered, "Matthias Oberländer")
    cands = people(case)["candidates"]
    assert [c["name"] for c in cands] == ["Dr. Matthias Johann Oberländer"]
    assert cands[0]["positions"][0]["company"] == "Oberländer Bau GmbH"


def test_person_missing_in_name_search_is_found_via_company_extract(registered):
    # Die Namenssuche des Registers kennt Freya Lindholm nicht – ohne Firma bleibt die Suche leer, sagt aber, was lief
    empty = check_person(registered, "Freya Lindholm")
    section = people(empty)
    assert section["candidates"] == [] and "Keine Person dieses Namens gefunden" in titles(empty)
    assert section["searched"]["queries"][0] == "Freya Lindholm" and section["searched"]["companies"]["checked"] == []
    finding = next(f for f in empty["result"]["findings"] if f["title"] == "Keine Person dieses Namens gefunden")
    assert "Personensuche im Handelsregister" in finding["detail"]

    # Mit der Firma liest Ægis deren Auszug und findet sie dort – samt Kennung für die volle Registerauskunft
    found = check_person(registered, "Freya Lindholm", company="Fjordblick Immobilien GmbH")
    cand = people(found)["candidates"][0]
    assert cand["name"] == "Freya Lindholm" and cand["via"]["kind"] == "firma" and cand["via"]["hint"] is True
    assert cand["via"]["company"] == "Fjordblick Immobilien GmbH" and cand["match"] >= 85
    assert {h["company"] for h in cand["holdings"]} == {"Fjordblick Immobilien GmbH", "Fjordblick Beteiligungs GmbH"}
    assert any(f["label"] == "Gefunden über" for f in found["result"]["facts"])
    # ohne Firma, aber mit dem Nachnamen im Firmennamen: Jens Wendelmoor steht nur im Auszug der Landtechnik
    jens = people(check_person(registered, "Jens Wendelmoor"))["candidates"]
    assert [c["name"] for c in jens] == ["Jens Wendelmoor"] and jens[0]["via"]["company"] == "Wendelmoor Landtechnik GmbH"
    assert jens[0]["positions"][0]["role"] == "Geschäftsführer"


def test_freelancer_is_found_via_imprint_without_private_address(registered):
    case = check_person(registered, "Tomke Aldag", mode="tief")
    section = people(case)
    cand = section["candidates"][0]
    assert cand["via"] == {"kind": "impressum", "host": "aldag-fotografie.example", "company": "Tomke Aldag Fotografie",
                           "role": "laut Impressum"}
    business = cand["businesses"][0]
    assert business["city"] == "Schleswig" and business["vat_id"] == "DE298765432" and business["registered"] is False
    # Einzelunternehmen: Die Straße kann die Wohnanschrift sein – sie wird nirgends übernommen
    dump = json.dumps(case["result"], ensure_ascii=False)
    assert business["street"] == "" and "Mühlenweg" not in dump
    # soziale Netzwerke aus der Trefferliste werden nicht abgerufen
    log = registered.get(f"/api/osint/cases/{case['id']}/requests").json()
    assert not any("facebook" in row["url"] for row in log if row["source"] != "websearch")
    assert section["leads"] == [{"kind": "domain", "target": "aldag-fotografie.example",
                                 "reason": "Website mit Tomke Aldag im Impressum"}]


# --- Firma zur Person ------------------------------------------------------------------------------------------
def test_companies_of_a_found_person_are_checked_automatically(registered):
    case = check_person(registered, "Hanna Wendelmoor", location={"lat": 54.4301, "lon": 9.3826, "name": "Dörpstedt",
                                                                 "label": "Dörpstedt", "radius_km": 10})
    planned = people(case)["company_checks"]
    assert [c["name"] for c in planned] == ["Wendelmoor Landtechnik GmbH", "Bürgerwindpark Treene GmbH & Co. KG"]
    linked = case["linked"]
    assert [(item["target"], item["relation"], item["status"]) for item in linked] == [
        ("Wendelmoor Landtechnik GmbH", "folge", "fertig"), ("Bürgerwindpark Treene GmbH & Co. KG", "folge", "fertig")]
    child = registered.get(f"/api/osint/cases/{linked[0]['id']}").json()
    assert child["kind"] == "company" and child["options"]["register_id"] == pfx.ID_LANDTECHNIK
    assert child["options"]["parent"] == case["id"] and child["purpose"] == "geschaeftspartner"
    assert child["purpose_note"].startswith("Folgeprüfung zur Personenprüfung „Hanna Wendelmoor“")
    assert child["result"]["sections"]["register"]["register"] == "HRB 4711, Amtsgericht Flensburg"
    assert child["linked"] == [{**{k: case[k] for k in ("id", "kind", "target", "status", "score", "risk", "summary")},
                                "kind_label": "Personenprüfung", "relation": "ausgang", "running": False}]
    # frühere Firmen sind Spuren, keine automatische Prüfung
    leads = people(case)["leads"]
    assert any(l["target"].startswith("Hofladen Dörpstedt") and "früher" in l["reason"] for l in leads)
    assert not any(l["target"] == "Wendelmoor Landtechnik GmbH" for l in leads)

    # abgeschaltet: keine Folgeprüfungen
    assert registered.put("/api/settings", json={"osint_followup": "aus"}).status_code == 200
    quiet = check_person(registered, "Hanna Wendelmoor")
    assert quiet["linked"] == [] and people(quiet)["company_checks"] == []


def test_lead_starts_follow_up_only_from_own_case(registered, core):
    from .conftest import EMPLOYEE, login_as, make_user

    origin = run(registered, "company", "Fjordblick Immobilien GmbH", "lieferantenpruefung")
    lead = next(l for l in origin["result"]["sections"]["dig"]["leads"] if l["kind"] == "company")
    response = registered.post("/api/osint/cases?wait=1", json={
        "kind": "company", "target": lead["target"], "purpose": "lieferantenpruefung",
        "options": {"register_id": lead["register_id"], "parent": origin["id"], "parent_target": "gefälscht"}})
    child = response.json()
    assert response.status_code == 200 and child["options"]["parent_target"] == "Fjordblick Immobilien GmbH"
    again = registered.get(f"/api/osint/cases/{origin['id']}").json()
    assert [(item["target"], item["relation"]) for item in again["linked"]] == [("Fjordblick Beteiligungs GmbH", "folge")]
    # an fremde Recherchen lässt sich nichts hängen
    assert registered.put("/api/settings", json={"osint_roles": "admin,manager,mitarbeiter"}).status_code == 200
    make_user(registered, EMPLOYEE)
    other = login_as(registered.app, EMPLOYEE)
    denied = other.post("/api/osint/cases?wait=1", json={"kind": "company", "target": "Nordlicht GmbH",
                                                         "purpose": "lieferantenpruefung", "options": {"parent": origin["id"]}})
    assert denied.status_code == 404


# --- Nachrecherche -----------------------------------------------------------------------------------------------
def test_owner_chain_is_followed_to_the_people_behind(registered):
    case = run(registered, "company", "Fjordblick Immobilien GmbH", "lieferantenpruefung")
    dig = case["result"]["sections"]["dig"]
    owner = dig["owners"][0]
    assert owner["name"] == "Fjordblick Beteiligungs GmbH" and owner["resolved"] and owner["share"] == 80
    assert owner["register"] == "HRB 5990, Amtsgericht Flensburg" and owner["management"] == ["Morten Falk"]
    # durchgerechnet: Freya Lindholm 20 % direkt + 50 % von 80 %, Morten Falk 50 % von 80 %
    assert [(p["name"], p["share"]) for p in dig["ultimate"]] == [("Freya Lindholm", 60.0), ("Morten Falk", 40.0)]
    assert "Natürliche Personen hinter den Gesellschaftern" in titles(case)
    # wer dahintersteht, läuft gegen die Sanktionslisten
    assert "Morten Falk" in case["result"]["sections"]["sanctions"]["checked"]
    freya = dig["people"][0]
    assert freya["found"] and [o["company"] for o in freya["others"]] == ["Fjordblick Beteiligungs GmbH"]
    assert dig["address"]["count"] == 1 and dig["address"]["companies"][0]["name"] == "Fjordblick Beteiligungs GmbH"
    kinds = {(l["kind"], l["target"]) for l in dig["leads"]}
    assert ("company", "Fjordblick Beteiligungs GmbH") in kinds and ("personcheck", "Freya Lindholm") in kinds
    labels = {n["label"] for n in case["result"]["graph"]["nodes"]}
    assert {"Fjordblick Beteiligungs GmbH", "Morten Falk"} <= labels
    markdown_dump = json.dumps(case["result"], ensure_ascii=False)
    assert "1985-05-20" not in markdown_dump and "date_of_birth" not in markdown_dump


def test_people_behind_a_company_other_roles_and_shared_address(registered):
    # Normal: weitere Firmen des Geschäftsführers stehen im Bericht, ausländische Gesellschafter bleiben offen
    polar = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung", register_id=fx.ID_POLARSTERN)
    dig = polar["result"]["sections"]["dig"]
    assert dig["owners"][0]["resolved"] is False and "nicht weiter auflösbar" in dig["owners"][0]["note"]
    brandt = next(p for p in dig["people"] if p["name"] == "Jonas Brandt")
    assert brandt["found"] and brandt["active"] == 1 and brandt["ended"] == 1
    assert {o["company"] for o in brandt["others"]} == {"Elbkai Lagerhaus GmbH", "Brandt Kühltransporte GmbH"}
    assert not any("Insolvenz bei" in t for t in titles(polar))  # dafür liest erst „Gründlich“ die anderen Auszüge
    assert any(l["target"] == "Elbkai Lagerhaus GmbH" and l["register_id"] == pfx.ID_ELBKAI for l in dig["leads"])

    # Gründlich: die frühere Firma des Geschäftsführers steckt in der Insolvenz
    assert registered.put("/api/settings", json={"osint_followup": "gruendlich"}).status_code == 200
    net.clear_cache()
    deep = run(registered, "company", "Polarstern Logistik GmbH", "lieferantenpruefung", register_id=fx.ID_POLARSTERN)
    finding = next(f for f in deep["result"]["findings"] if f["title"].startswith("Jonas Brandt: Insolvenz bei"))
    assert "Brandt Kühltransporte GmbH" in finding["detail"] and finding["sources"]

    # Büroservice: neun weitere Firmen an derselben Anschrift
    aurum = run(registered, "company", "Aurum Rohstoffhandel GmbH", "lieferantenpruefung")
    address = aurum["result"]["sections"]["dig"]["address"]
    assert address["count"] == 9 and "9 weitere Firmen an derselben Anschrift" in titles(aurum)
    assert aurum["result"]["sections"]["dig"]["owners"][0]["country"] == "VG"

    # Aus: keine zusätzlichen Registerabfragen
    assert registered.put("/api/settings", json={"osint_followup": "aus"}).status_code == 200
    net.clear_cache()
    plain = run(registered, "company", "Nordlicht GmbH", "lieferantenpruefung")
    assert "dig" not in plain["result"]["sections"]
    calls = [r for r in registered.get(f"/api/osint/cases/{plain['id']}/requests").json() if r["source"] == "openregister"]
    assert len(calls) == 4


# --- 3D-Modell -----------------------------------------------------------------------------------------------
def _http(handler) -> OsintHttp:
    return OsintHttp(httpx.MockTransport(handler))


def test_address_variants_and_geocode_fallbacks(monkeypatch):
    fx.patch(monkeypatch)
    assert geo.street_variants("c/o Büroservice Kranich, Gartenweg 3") == ["c/o Büroservice Kranich, Gartenweg 3", "Gartenweg 3"]
    assert "Hafenstraße 1" in geo.street_variants("Hafenstraße 1-3, 2. OG")
    assert "Hafenstraße 1a" in geo.street_variants("Hafenstr. 1a")
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = dict(request.url.params)
        text = (query.get("street") or query.get("q") or "").lower()
        asked.append(text)
        if text.startswith("hafenstraße 1") and "og" not in text and "-" not in text:
            return httpx.Response(200, json=[{"lat": "53.5438", "lon": "9.9665", "category": "building", "type": "house",
                                              "addresstype": "building", "osm_type": "way", "osm_id": 5000,
                                              "display_name": "Hafenstraße 1, Hamburg"}])
        if "24937" in text and "hafendamm" not in text:
            return httpx.Response(200, json=[{"lat": "54.79", "lon": "9.43", "category": "place", "type": "postcode",
                                              "addresstype": "postcode", "osm_type": "relation", "osm_id": 9,
                                              "display_name": "24937 Flensburg"}])
        return httpx.Response(200, json=[])

    async def go():
        async with _http(handler) as http:
            exact = await geo.geocode(http, "Hafenstraße 1-3, 2. OG", "20457", "Hamburg")
            coarse = await geo.geocode(http, "Hafendamm 7", "24937", "Flensburg")
            nothing = await geo.geocode(http, "Nirgendweg 1", "00000", "Nirgendwo")
            return exact, coarse, nothing

    exact, coarse, nothing = asyncio.run(go())
    assert exact["lat"] == 53.5438 and not exact.get("coarse") and len(asked) >= 3  # erst die vereinfachte Schreibweise trifft
    assert coarse["coarse"] is True and coarse["precise"] is False and nothing is None


def test_overpass_uses_mirrors_and_never_caches_an_empty_answer(monkeypatch):
    fx.patch(monkeypatch)
    hosts: list[str] = []
    state = {"down": True}

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "nominatim.openstreetmap.org":
            return fx.nominatim(request)
        if request.url.host == "overpass-api.de":
            # so sieht Überlast aus: Status 200, keine Elemente, nur eine Bemerkung
            return httpx.Response(200, json={"elements": [], "remark": "runtime error: Query timed out in \"query\""})
        if request.url.host == "overpass.kumi.systems":
            return httpx.Response(504, text="Gateway Timeout") if state["down"] else fx.overpass(request)
        if request.url.host == "overpass.private.coffee":
            return httpx.Response(429, text="Too Many Requests") if state["down"] else fx.overpass(request)
        return httpx.Response(599)

    async def go():
        async with _http(handler) as http:
            report = Report("company", "Polarstern Logistik GmbH")
            scene = await geo.investigate(http, report, "Polarstern Logistik GmbH", "Hafenstraße 1", "20457", "Hamburg")
            assert scene["found"] and scene["degraded"] and scene["counts"]["buildings"] == 0
            assert any("Gebäudedaten nicht geladen" in e["message"] for e in report.errors)
            state["down"] = False  # der Spiegel antwortet wieder: nichts Leeres darf im Zwischenspeicher liegen
            later = Report("company", "Polarstern Logistik GmbH")
            return await geo.investigate(http, later, "Polarstern Logistik GmbH", "Hafenstraße 1", "20457", "Hamburg")

    scene = asyncio.run(go())
    assert not scene["degraded"] and scene["counts"]["buildings"] > 20 and scene["hq"]["kind"] == "warehouse"
    assert hosts.count("overpass-api.de") == 2 and "overpass.private.coffee" in hosts

    async def all_down():
        async with _http(lambda request: httpx.Response(503)) as http:
            await geo.overpass(http, 53.5, 9.9)

    with pytest.raises(SourceError):
        asyncio.run(all_down())


def test_missing_model_is_explained_and_imprint_address_is_used(registered):
    # Anschrift, die die Karte nicht kennt: kein stilles Weglassen, sondern ein Grund
    case = run(registered, "company", "Fjordblick Immobilien GmbH", "lieferantenpruefung")
    assert case["result"]["sections"]["site"] == {"found": False, "address": "Hafendamm 7, 24937 Flensburg", "reason": "anschrift"}
    assert "Anschrift in OpenStreetMap nicht gefunden" in titles(case)
    assert registered.get(f"/api/osint/cases/{case['id']}/site.png").status_code == 404


# --- Mistral-Modelle -------------------------------------------------------------------------------------------
def test_model_names_are_normalised_and_routed_to_their_provider(core):
    assert llm.normalize_model("mistral", " „Mistral Large“ ") == "mistral-large-latest"
    assert llm.normalize_model("mistral", "Mistral-Medium-Latest") == "mistral-medium-latest"
    assert llm.normalize_model("mistral", "pixtral large") == "pixtral-large-latest"
    assert llm.normalize_model("custom", "Llama3:8b") == "Llama3:8b"  # eigene Endpunkte bleiben unberührt
    core.set("llm_provider", "demo")
    # früher ging eine Kennung ohne Anbieter an den Standard-Anbieter – im Demo-Modus also nirgendwohin
    assert llm.split_model(core, "mistral-large-latest") == ("mistral", "mistral-large-latest")
    assert llm.split_model(core, "Mistral: Mistral Large") == ("mistral", "mistral-large-latest")
    assert llm.split_model(core, "MISTRAL:magistral-medium-latest") == ("mistral", "magistral-medium-latest")
    assert llm.split_model(core, "openai/gpt-5") == ("openai", "gpt-5")
    core.set("llm_provider", "openai")
    assert llm.split_model(core, "pixtral-large-latest")[0] == "mistral"
    assert llm.split_model(core, "")[0] == "openai"
    core.set("llm_provider", "custom")
    assert llm.split_model(core, "mistral-large-latest")[0] == "custom"  # eigener Endpunkt führt oft dieselben Namen
    assert llm.suggest_models("mistral-larg-latest", ["codestral-latest", "mistral-large-latest", "mistral-small-latest"])[0] \
        == "mistral-large-latest"
    assert llm.suggest_models("mistral-large", ["mistral-large-2411", "mistral-large-latest"])[0] == "mistral-large-latest"


def test_mistral_gets_short_tool_call_ids():
    # Mistral verlangt genau neun Zeichen aus a–z, A–Z, 0–9 – Kennungen anderer Anbieter werden umgeschrieben
    call = ToolCall(id="call_abcDEF123456789xyz", name="osint_company", arguments={"name": "Test"})
    messages = [{"role": "assistant", "content": "", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": call.id, "name": "osint_company", "content": "{}"}]
    wire = openai_compat._to_wire(messages, openai_compat.MistralProvider.tool_id)
    sent, answer = wire[0]["tool_calls"][0]["id"], wire[1]["tool_call_id"]
    assert sent == answer and len(sent) == 9 and sent.isalnum()
    assert openai_compat._short_id("aB3dE6gH9") == "aB3dE6gH9"  # schon gültige bleiben
    plain = openai_compat._to_wire(messages)
    assert plain[0]["tool_calls"][0]["id"] == call.id


def test_settings_accept_mistral_models_warn_and_test_them(admin, core):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "mistral-large-latest"}, {"id": "mistral-medium-latest"},
                                                      {"id": "pixtral-large-latest"}, {"id": "mistral-small-latest"}]})
        model = json.loads(request.content)["model"]
        seen.append(model)
        if model not in ("mistral-large-latest", "pixtral-large-latest"):
            return httpx.Response(400, json={"object": "error", "message": f"Invalid model: {model}", "type": "invalid_model"})
        body = "data: " + json.dumps({"choices": [{"delta": {"content": "OK"}}]}) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, content=body, headers={"Content-Type": "text/event-stream"})

    core.http_transport = httpx.MockTransport(handler)
    saved = admin.put("/api/settings", json={"mistral_api_key": "k", "osint_ai_model": "Mistral Large",
                                             "osint_vision_model": "mistral:Pixtral Large"}).json()
    assert saved["warnings"] == []
    assert core.get("osint_ai_model") == "mistral-large-latest" and core.get("osint_vision_model") == "mistral:pixtral-large-latest"
    warned = admin.put("/api/settings", json={"osint_ai_model": "mistral-gross-latest"}).json()
    assert len(warned["warnings"]) == 1 and "führt kein Modell „mistral-gross-latest“" in warned["warnings"][0]

    ok = admin.post("/api/settings/test-model", json={"model": "Mistral Large", "kind": "text"}).json()
    assert ok["ok"] and ok["provider"] == "mistral" and ok["model"] == "mistral-large-latest" and seen[-1] == "mistral-large-latest"
    vision = admin.post("/api/settings/test-model", json={"model": "", "kind": "vision", "setting": "osint_vision_model"}).json()
    assert vision["ok"] and vision["model"] == "pixtral-large-latest" and "Testbild" in vision["message"]
    bad = admin.post("/api/settings/test-model", json={"model": "mistral-larg-latest"}).json()
    assert bad["ok"] is False and "mistral-large-latest" in bad["suggestions"] and "Modell" in bad["message"]
    # ohne Schlüssel: klare Auskunft statt stillem Überspringen
    admin.put("/api/settings", json={"mistral_api_key": ""})
    missing = admin.post("/api/settings/test-model", json={"model": "mistral-large-latest"}).json()
    assert missing["ok"] is False and "kein API-Key" in missing["message"]
    from .conftest import EMPLOYEE, login_as, make_user
    make_user(admin, EMPLOYEE)
    assert login_as(admin.app, EMPLOYEE).post("/api/settings/test-model", json={"model": "x"}).status_code == 403
