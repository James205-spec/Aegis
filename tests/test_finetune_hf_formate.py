"""Feintuning 0.58: Werkzeug-Abläufe und Recherche-Verläufe aus Hugging Face übernehmen.

Bis 0.57 kannte der Import nur Frage/Antwort – die Aufrufe gingen verloren. Geprüft wird je verbreitetem Format,
dass ein trainierbarer Ablauf entsteht (``dataset.clean_steps`` akzeptiert ihn, ``to_chats`` lernt die Aufrufe),
dass fremde Werkzeugnamen auf Ægis-Werkzeuge abgebildet werden und dass der Import über API und Chat funktioniert.
"""
from __future__ import annotations

import gzip
import io
import json

import httpx
import pytest

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.finetune import dataset as ds
from aegis.finetune import hf_formate as hf
from aegis.finetune import hub

from . import hf_formate_rows as R
from .test_finetune import _ctx, run
from .test_finetune_hub import wait


def convert(row: dict, **options) -> list[dict]:
    return hf.convert(row, hf.detect(list(row), [row]), options)


def calls(example: dict) -> list[tuple[str, dict]]:
    return [(c["name"], c["arguments"]) for s in example["extra"]["steps"] if s.get("role") == "assistant"
            for c in s.get("calls") or []]


def trainable(example: dict) -> list[dict]:
    """Der Ablauf besteht die Prüfung beim Bearbeiten und ergibt Trainingszeilen, die Aufrufe lernen."""
    extra = example["extra"]
    ds.clean_steps(extra["steps"], bool(extra.get("endet_mit_aufruf")))
    rows = ds.to_chats(example, "", expand=True)
    assert rows and all(r["messages"][-1]["role"] == "assistant" for r in rows)
    return rows


# --- Formate ------------------------------------------------------------------------------------------------
def test_hermes_tool_calls_with_results_become_a_flow():
    (ex,) = convert(R.HERMES)
    assert ex["prompt"].startswith("Who founded Polarstern") and ex["response"].endswith("based in Kiel.")
    assert calls(ex) == [("search_web", {"q": "Polarstern Logistik Gründer", "num": 5}),
                         ("crawl_page", {"link": "https://polarstern.example/impressum"})]
    results = [s for s in ex["extra"]["steps"] if s["role"] == "tool"]
    assert [r["name"] for r in results] == ["search_web", "crawl_page"]
    assert results[0]["content"] == {"results": ["Polarstern Logistik wurde 2014 von Tove Brandt gegründet"]}
    assert "system" not in ex["extra"]  # Werkzeugliste im Systemtext – Ægis gibt sie selbst mit
    rows = trainable(ex)
    assert rows[0]["messages"][-1]["tool_calls"][0]["function"]["name"] == "search_web"
    assert {t["function"]["name"] for t in rows[0]["tools"]} == {"search_web", "crawl_page"}


def test_auto_mapping_teaches_the_real_aegis_tools():
    (ex,) = convert(R.HERMES, zuordnung="auto")
    assert calls(ex) == [("web_search", {"query": "Polarstern Logistik Gründer", "max_results": 5}),
                         ("fetch_webpage", {"url": "https://polarstern.example/impressum"})]
    tools = {t["name"]: t for t in ex["extra"]["tools"]}
    assert tools["web_search"] == TOOLS_BY_NAME["web_search"].schema()  # echte Ægis-Beschreibung, nicht die fremde
    assert [s["name"] for s in ex["extra"]["steps"] if s["role"] == "tool"] == ["web_search", "fetch_webpage"]
    trainable(ex)


def test_calls_without_results_end_with_the_call():
    (single,) = convert(R.HERMES_SINGLE)
    assert single["extra"]["endet_mit_aufruf"] and single["response"] == 'Aufruf: search_web(q="Nordlicht Energie news")'
    chat = ds.to_chat(single, "")
    last = chat["messages"][-1]
    assert last["role"] == "assistant" and last["tool_calls"][0]["function"]["arguments"] == {"q": "Nordlicht Energie news"}
    assert not any(m["role"] == "assistant" and m.get("content") == single["response"] for m in chat["messages"])
    trainable(single)
    with pytest.raises(ds.DatasetError):  # ohne „endet_mit_aufruf“ fehlt das Ergebnis weiterhin
        ds.clean_steps(single["extra"]["steps"])


def test_xlam_with_explicit_mapping_and_fixed_values():
    (ex,) = convert(R.XLAM)
    assert ex["extra"]["endet_mit_aufruf"] and len(calls(ex)) == 2
    schema = ex["extra"]["tools"][0]["parameters"]  # xLAM-Angaben → JSON-Schema
    assert schema == {"type": "object", "properties": {
        "domain_name": {"description": "The domain.", "type": "string"},
        "raw": {"description": "Raw output.", "type": "boolean", "default": False}}, "required": ["domain_name"]}
    (mapped,) = convert(R.XLAM, zuordnung={"whois_lookup": {"name": "osint_domain", "args": {"domain_name": "domain"},
                                                           "fest": {"purpose": "markenschutz"}}})
    assert calls(mapped)[0] == ("osint_domain", {"domain": "polarstern.example", "purpose": "markenschutz"})
    assert mapped["response"].startswith('Aufruf: osint_domain(domain="polarstern.example"')
    trainable(mapped)


def test_toolace_python_calls_with_spaces_in_names():
    (ex,) = convert(R.TOOLACE)
    assert calls(ex) == [("Company_Register_Search", {"name": "Möwe Bau GmbH"}), ("GetWeather", {"city": "Kiel"})]
    assert [s["role"] for s in ex["extra"]["steps"]] == ["assistant", "tool", "assistant", "user", "assistant", "tool"]
    assert ex["extra"]["steps"][1]["content"] == {"found": True, "court": "Amtsgericht Kiel"}
    assert ex["response"] == "It is 7 °C in Kiel."
    trainable(ex)
    # automatische Zuordnung: Firmenregister → osint_company, das Wetter bleibt, wie es ist
    (auto,) = convert(R.TOOLACE, zuordnung="auto")
    assert calls(auto)[0] == ("osint_company", {"name": "Möwe Bau GmbH"}) and calls(auto)[1][0] == "GetWeather"


def test_apigen_toucan_dolci_glaive_react_and_nvidia():
    (apigen,) = convert(R.APIGEN)
    assert calls(apigen) == [("get_company", {"company_id": "HRB 4711"})]
    assert apigen["extra"]["system"].startswith("# Agent Policy")  # echte Regeln bleiben
    (toucan,) = convert(R.TOUCAN, zuordnung="auto")
    assert calls(toucan) == [("web_search", {"query": "Polarstern Logistik", "max_results": 3})]
    assert toucan["extra"]["steps"][0]["content"] == "I'll search for that."  # Text und Aufruf zusammengeführt
    assert "system" not in toucan["extra"]
    (dolci,) = convert(R.DOLCI)
    assert calls(dolci) == [("geo_distance", {"a": "Kiel", "b": "Lübeck"}), ("geo_distance", {"a": "Kiel", "b": "Hamburg"})]
    assert [s["content"] for s in dolci["extra"]["steps"] if s["role"] == "tool"] == [{"km": 81}, {"km": 97}]
    (glaive,) = convert(R.GLAIVE)
    assert calls(glaive) == [("get_news", {"country": "Denmark"})]
    assert glaive["response"] == "The top story from Denmark: a bridge opens."
    (react,) = convert(R.REACT, zuordnung="auto")
    assert calls(react) == [("web_search", {"query": "Möwe Bau Adresse"})]
    assert react["extra"]["steps"][1]["content"].startswith("Search Results:")
    (nv,) = convert(R.NV)
    assert calls(nv) == [("lookup", {"q": "Kiel"})] and nv["extra"]["endet_mit_aufruf"]
    for example in (apigen, toucan, dolci, glaive, react, nv):
        trainable(example)


def test_research_tags_become_search_and_fetch_calls():
    (afm,) = convert(R.AFM, zuordnung="auto")
    assert calls(afm) == [("web_search", {"query": "Polarstern Logistik Sitz"}),
                          ("fetch_webpage", {"url": "https://moewe-bau.example/impressum"})]
    assert afm["response"] == "Yes, both are based in Kiel." and afm["prompt"].startswith("Are Polarstern")
    assert all(s.get("content") == "" for s in afm["extra"]["steps"] if s.get("calls"))  # Gedanken weg
    (kept,) = convert(R.AFM, gedanken=True)
    assert kept["extra"]["steps"][0]["content"].startswith("I need both cities.")
    (r1,) = convert(R.SEARCH_R1, zuordnung="auto")
    assert calls(r1) == [("web_search", {"query": "Nordlicht Energie Sitz"})] and r1["response"] == "Flensburg"
    trainable(afm)
    trainable(r1)


def test_tools_offered_but_not_needed_and_plain_questions():
    (w2c,) = convert(R.WHEN2CALL)
    assert w2c["extra"]["steps"] == [] and w2c["extra"]["tools"][0]["name"] == "get_station"
    assert w2c["extra"]["tools"][0]["parameters"]["properties"]["lat"]["type"] == "integer"
    assert ds.to_chat(w2c, "")["messages"][-1] == {"role": "assistant", "content": w2c["response"]}
    (qa,) = convert(R.TASKCRAFT)
    assert qa == {"prompt": "In which year was Polarstern Logistik founded?", "response": "2014", "system": ""}


def test_detection_labels_and_manual_columns():
    kinds = {name: hf.detect(list(row), [row])["kind"] for name, row in (
        ("hermes", R.HERMES), ("xlam", R.XLAM), ("glaive", R.GLAIVE), ("afm", R.AFM), ("taskcraft", R.TASKCRAFT))}
    assert kinds == {"hermes": "chat", "xlam": "xlam", "glaive": "glaive", "afm": "tags", "taskcraft": "pair"}
    fmt = hf.custom(["frage_de", "loesung", "x"], {"art": "pair", "frage": "frage_de", "antwort": "loesung"})
    assert hf.convert({"frage_de": "Wer?", "loesung": "Ich."}, fmt)[0]["prompt"] == "Wer?"
    with pytest.raises(ValueError, match="gibt es in diesem Datensatz nicht"):
        hf.custom(["a"], {"art": "pair", "frage": "b", "antwort": "a"})
    with pytest.raises(ValueError, match="Unbekannte Art"):
        hf.custom(["a"], {"art": "bild"})


def test_filter_only_mapped_and_missing_required_arguments():
    assert convert(R.TOUCAN, filter=["search"])  # Suchwerkzeug im Ablauf
    assert not convert(R.GLAIVE, filter=["search"])
    assert not convert(R.GLAIVE, zuordnung="auto", nur_zugeordnet=True)  # get_news hat kein Ægis-Gegenstück
    assert convert(R.HERMES, zuordnung="auto", nur_zugeordnet=True)
    # ausdrücklich zugeordnet, aber Pflichtangabe fehlt: lieber kein Beispiel als ein falscher Aufruf
    assert not convert(R.GLAIVE, zuordnung={"get_news": "web_search"})
    assert convert(R.GLAIVE, zuordnung={"get_news": {"name": "web_search", "args": {"country": "query"}}})


def test_suggestions_match_word_starts():
    assert hf.suggest_mapping(["exa-search-web_search_exa", "crawl_page", "whois_lookup", "ship_info",
                               "people_search", "calculator", "send_email"]) == {
        "exa-search-web_search_exa": "web_search", "crawl_page": "fetch_webpage", "whois_lookup": "osint_domain",
        "ship_info": "", "people_search": "osint_person", "calculator": "calculate", "send_email": ""}
    assert hf.safe_name("Get Languages for Country") == "Get_Languages_for_Country"
    assert hf.safe_name("physics.final_velocity") == "physics_final_velocity"


def test_fit_drops_unused_tools_then_ends_after_an_answer():
    (ex,) = convert(R.TOOLACE)
    many = [{"name": f"extra_{i}", "description": "x " * 200, "parameters": {"type": "object", "properties": {}}}
            for i in range(6)]
    big = {**ex, "extra": {**ex["extra"], "tools": ex["extra"]["tools"] + many}}
    full = ds.flow_tokens(big)
    slim = hf.fit(big, ds.flow_tokens(ex) + 5)
    assert slim and len(slim["extra"]["tools"]) < len(big["extra"]["tools"]) and ds.flow_tokens(slim) < full
    short = hf.fit(ex, ds.flow_tokens(ex) - 20)  # zu lang: endet nach der ersten fertigen Antwort
    assert short and short["response"].startswith("Yes, Möwe Bau GmbH is registered")
    assert [s["role"] for s in short["extra"]["steps"]] == ["assistant", "tool"]
    assert hf.fit(ex, 30) is None


def test_file_import_handles_new_formats_and_mixed_rows():
    text = "\n".join(json.dumps(r) for r in (R.HERMES, R.HERMES, R.TOOLACE))
    items = ds.parse_import(text, "daten.jsonl")
    assert len(items) == 3 and all(i.get("extra") for i in items)
    mixed = ds.parse_jsonl('{"frage": "Was?", "antwort": "Das."}\n' + json.dumps(R.XLAM))
    assert [i["prompt"] for i in mixed] == ["Was?", R.XLAM["query"]]
    as_list = ds.parse_import(json.dumps({"data": [R.GLAIVE]}), "x.json")
    assert as_list[0]["extra"]["steps"][0]["calls"][0]["name"] == "get_news"


# --- Hugging Face: Vorschau, Import, Dateien, Chat ------------------------------------------------------------
ROWS = {"agent/hermes": [R.HERMES] * 3 + [R.HERMES_SINGLE], "agent/toucan": [R.TOUCAN, R.GLAIVE | {"messages": "[]"}]}
FILE_ROWS = [R.AFM] * 4


def fake(log: list | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append(request)
        url, q = request.url, request.url.params
        if url.host == "datasets-server.huggingface.co":
            name = q.get("dataset")
            if name not in ROWS:
                return httpx.Response(500, json={"error": "viewer disabled"})
            if url.path == "/splits":
                return httpx.Response(200, json={"splits": [{"config": "func_calling", "split": "train"}]})
            offset, length = int(q["offset"]), int(q["length"])
            rows = ROWS[name]
            columns = list(rows[0])
            return httpx.Response(200, json={"features": [{"name": c} for c in columns], "num_rows_total": len(rows),
                                             "rows": [{"row": r} for r in rows[offset:offset + length]]})
        if url.host == "huggingface.co" and url.path == "/api/datasets/lab/afm/tree/main":
            return httpx.Response(200, json=[{"type": "file", "path": "README.md", "size": 10},
                                             {"type": "file", "path": "data/test.jsonl", "size": 50},
                                             {"type": "file", "path": "data/train.jsonl", "size": 900}])
        if url.host == "huggingface.co" and url.path == "/datasets/lab/afm/resolve/main/data/train.jsonl":
            return httpx.Response(200, text="\n".join(json.dumps(r) for r in FILE_ROWS))
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_preview_shows_flows_tool_names_and_suggestions(admin, core):
    core.http_transport = fake()
    info = admin.post("/api/finetune/hub/preview", json={"dataset": "agent/hermes"}).json()
    assert info["usable"] and info["format"]["kind"] == "chat" and info["flows"] == 4
    assert info["tool_names"] == ["search_web", "crawl_page"]
    assert info["suggestion"] == {"search_web": "web_search", "crawl_page": "fetch_webpage"}
    assert info["samples"][0]["schritte"][0].startswith("→ search_web(")
    assert "web_search" in info["targets"] and info["kinds"]["xlam"]
    mapped = admin.post("/api/finetune/hub/preview", json={"dataset": "agent/hermes",
                                                           "options": {"zuordnung": "auto"}}).json()
    assert mapped["samples"][0]["schritte"][0].startswith("→ web_search(query=")
    old = admin.get("/api/finetune/hub/preview?dataset=agent/hermes")  # alte Schnittstelle bleibt
    assert old.status_code == 200 and old.json()["flows"] == 4
    hand = admin.post("/api/finetune/hub/preview", json={"dataset": "agent/hermes",
                                                         "spalten": {"art": "pair", "frage": "task", "antwort": "id"}})
    assert hand.json()["format"]["label"].endswith("von Hand")
    bad = admin.post("/api/finetune/hub/preview", json={"dataset": "agent/hermes", "spalten": {"art": "pair",
                                                                                                "frage": "nix"}})
    assert "gibt es in diesem Datensatz nicht" in bad.json()["error"]


def test_import_flows_with_mapping_and_as_test_questions(admin, core):
    core.http_transport = fake()
    started = admin.post("/api/finetune/hub/import", json={
        "dataset": "agent/hermes", "limit": 10, "name": "Werkzeuge",
        "options": {"zuordnung": {"*": "auto", "crawl_page": ""}, "max_tokens": 4096}})
    assert started.status_code == 200, started.text
    current = wait(admin, started.json()["id"])
    assert current["status"] == "bereit", current["error"]
    hf_src = current["sources"]["huggingface"]
    assert hf_src["flows"] == 2 and hf_src["added"] == 2  # doppelte Zeilen fallen weg
    assert hf_src["options"]["zuordnung"] == {"*": "auto", "crawl_page": ""}
    items = admin.get(f"/api/finetune/datasets/{current['id']}/examples?limit=10").json()["items"]
    names = sorted({c for i in items for c in i["tools"]})
    assert names == ["crawl_page", "web_search"]  # crawl_page ausdrücklich nicht zugeordnet
    single = next(i for i in items if i["response"].startswith("Aufruf:"))
    assert single["flow"][0] == {"kind": "call", "name": "web_search", "text": 'query: "Nordlicht Energie news"'}
    # Testfragen
    tests = admin.post("/api/finetune/hub/import", json={"dataset": "agent/hermes", "limit": 4,
                                                         "dataset_id": current["id"], "offset": 0,
                                                         "options": {"als_testfragen": True}})
    assert tests.status_code == 200
    wait(admin, current["id"])
    marked = admin.get(f"/api/finetune/datasets/{current['id']}/examples?filter=test&limit=10").json()
    assert marked["total"] == 1  # nur der Einzelaufruf ist neu (Antwort nennt jetzt search_web), der Rest ist doppelt


def test_import_from_files_when_the_viewer_is_missing(admin, core):
    log: list = []
    core.http_transport = fake(log)
    info = admin.post("/api/finetune/hub/preview", json={"dataset": "lab/afm"}).json()
    assert info["from_file"] and info["config"] == hub.FILE_CONFIG and info["split"] == "data/train.jsonl"
    assert info["format"]["kind"] == "tags" and info["flows"] >= 1
    started = admin.post("/api/finetune/hub/import", json={"dataset": "lab/afm", "config": info["config"],
                                                           "split": info["split"], "limit": 100,
                                                           "options": {"zuordnung": "auto"}})
    current = wait(admin, started.json()["id"])
    assert current["examples"] == 1 and current["sources"]["huggingface"]["flows"] == 1  # vier gleiche Zeilen
    assert any(r.url.path.endswith("resolve/main/data/train.jsonl") for r in log)


def test_upload_parquet_and_gzip(admin, core):
    dataset = admin.post("/api/finetune/datasets", json={"name": "Upload", "kind": "frei", "sensitive": False}).json()
    packed = gzip.compress("\n".join(json.dumps(r) for r in (R.HERMES, R.XLAM)).encode())
    up = admin.post(f"/api/finetune/datasets/{dataset['id']}/import-file",
                    files={"file": ("daten.jsonl.gz", io.BytesIO(packed), "application/gzip")},
                    data={"options": json.dumps({"zuordnung": "auto"})})
    assert up.status_code == 200, up.text
    assert up.json()["added"] == 2
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        parquet = admin.post(f"/api/finetune/datasets/{dataset['id']}/import-file",
                             files={"file": ("daten.parquet", io.BytesIO(b"PAR1"), "application/octet-stream")})
        assert parquet.status_code == 422 and "pyarrow" in parquet.json()["detail"]


def test_recommendations_and_chat_tool(admin, core):
    core.http_transport = fake()
    tips = admin.get("/api/finetune/hub/empfehlungen").json()
    groups = {t["gruppe"] for t in tips["items"]}
    assert groups == set(tips["gruppen"]) == {"werkzeuge", "recherche", "osint", "testfragen"}
    assert all(t["lizenz"] and t["id"].count("/") == 1 for t in tips["items"])
    ctx = _ctx(core)
    tool = TOOLS_BY_NAME["finetune_dataset"]
    listed = run(tool.handler(ctx, action="hf_empfehlungen"))
    assert any(e["kennung"] == "Agent-Ark/Toucan-1.5M" and e["filter"] == "search" for e in listed["empfehlungen"])
    seen = run(tool.handler(ctx, action="hf_ansehen", hf_datensatz="agent/hermes", zuordnung="auto"))
    assert seen["werkzeug_ablaeufe_in_vorschau"] == 4 and seen["werkzeuge"]["crawl_page"] == "fetch_webpage"
    assert seen["beispiele"][0]["schritte"][0].startswith("→ web_search(")
    out = run(tool.handler(ctx, action="hf_importieren", hf_datensatz="agent/hermes", anzahl=10, name="Chat",
                           zuordnung='{"*": "auto"}', laenge=4096))
    assert out["gestartet"]
    task = core.finetune._gen_tasks.get(out["id"])
    if task:
        run(task)
    stored = core.finetune.dataset(out["id"])
    assert stored["sources"]["huggingface"]["options"]["zuordnung"] == {"*": "auto"}
    broken = run(tool.handler(ctx, action="hf_ansehen", hf_datensatz="agent/hermes", zuordnung="{kaputt"))
    assert "kein gültiges JSON" in broken["fehler"]
