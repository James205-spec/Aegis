"""Feintuning: längeres Training (Mindestschritte, Wunschdauer) und öffentliche Datensätze von Hugging Face."""
from __future__ import annotations

import json
import time

import httpx

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.finetune import hub
from aegis.llm.local import _FT_HUB_RE

from .test_finetune import MAC_16, _ctx, policy_dataset, run

SEARCH = [
    {"id": "mayflowergmbh/dolly-15k_de", "downloads": 4200, "likes": 31, "gated": False, "private": False,
     "tags": ["language:de", "license:cc-by-sa-3.0", "size_categories:10K<n<100K", "task_categories:question-answering"],
     "cardData": {"pretty_name": "Dolly 15k (Deutsch)"}, "lastModified": "2025-02-01T10:00:00.000Z"},
    {"id": "firma/chat-de", "downloads": 900, "likes": 4, "gated": "auto", "tags": ["language:de"]},
    {"id": "jemand/privat", "downloads": 1, "private": True, "tags": []},
]
ALPACA_ROWS = [{"row_idx": i, "row": {"instruction": f"Frage Nummer {i}?", "input": "" if i % 2 else f"Kontext {i}",
                                       "output": f"Antwort Nummer {i}."}} for i in range(230)]
CHAT_ROWS = [{"row_idx": 0, "row": {"messages": [
    {"role": "system", "content": "Du bist hilfsbereit."}, {"role": "user", "content": "Hallo?"},
    {"role": "assistant", "content": "Moin!"}, {"role": "user", "content": "Wie spät?"},
    {"role": "assistant", "content": "Kurz nach zwölf."}]}}]


def fake_hub(log: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append(request)
        url, q = request.url, request.url.params
        if url.host == "huggingface.co" and url.path == "/api/datasets":
            return httpx.Response(200, json=SEARCH)
        if url.host != "datasets-server.huggingface.co":
            return httpx.Response(404)
        name = q.get("dataset")
        if name == "firma/chat-de" and "authorization" not in request.headers:
            return httpx.Response(401, json={"error": "gated"})
        if url.path == "/splits":
            if name == "nix/da":
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(200, json={"splits": [{"dataset": name, "config": "default", "split": "train"},
                                                        {"dataset": name, "config": "default", "split": "test"}]})
        if url.path == "/rows":
            if name == "texte/nur-text":
                return httpx.Response(200, json={"features": [{"name": "text"}], "num_rows_total": 3,
                                                 "rows": [{"row": {"text": "Nur Fließtext."}}]})
            if name == "firma/chat-de":
                return httpx.Response(200, json={"features": [{"name": "messages"}], "num_rows_total": 1,
                                                 "rows": CHAT_ROWS})
            offset, length = int(q["offset"]), int(q["length"])
            assert length <= 100
            return httpx.Response(200, json={"features": [{"name": "instruction"}, {"name": "input"}, {"name": "output"}],
                                             "num_rows_total": len(ALPACA_ROWS),
                                             "rows": ALPACA_ROWS[offset:offset + length]})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def wait(client, dataset_id: str) -> dict:
    for _ in range(200):
        current = client.get(f"/api/finetune/datasets/{dataset_id}").json()
        if not current["generating"]:
            return current
        time.sleep(0.03)
    raise AssertionError("Import hängt")


# --- Format erkennen --------------------------------------------------------------------------------
def test_detect_and_convert_formats():
    fmt = hub.detect(["Instruction", "Input", "Output"])
    assert fmt["kind"] == "pair" and fmt["extra"] == "Input"
    assert hub.convert({"Instruction": "Fasse zusammen.", "Input": "Ein Text.", "Output": "Kurz."}, fmt) == [
        {"prompt": "Fasse zusammen.\n\nEin Text.", "response": "Kurz.", "system": ""}]
    fmt = hub.detect(["frage", "antwort"])
    assert hub.convert({"frage": "Wer?", "antwort": "Ich."}, fmt)[0]["prompt"] == "Wer?"
    fmt = hub.detect(["question", "context", "answer"])
    assert hub.convert({"question": "Wo?", "context": "Im Text.", "answer": "Hier."}, fmt)[0]["prompt"] == "Im Text.\n\nWo?"
    fmt = hub.detect(["conversations"])
    turns = [{"from": "human", "value": "Hi"}, {"from": "gpt", "value": "Hallo!"}]
    assert hub.convert({"conversations": json.dumps(turns)}, fmt) == [{"prompt": "Hi", "response": "Hallo!"}]
    pairs = hub.convert(CHAT_ROWS[0]["row"], hub.detect(["messages"]))
    assert [p["response"] for p in pairs] == ["Moin!", "Kurz nach zwölf."] and pairs[0]["system"] == "Du bist hilfsbereit."
    dpo = hub.detect(["prompt", "chosen", "rejected"])
    assert hub.convert({"prompt": "Gut?", "chosen": [{"role": "assistant", "content": "Ja."}]}, dpo)[0]["response"] == "Ja."
    assert hub.detect(["text"])["kind"] == ""
    assert hub.convert({"instruction": "", "output": "x"}, hub.detect(["instruction", "output"])) == []


def test_ids_and_german_search_terms():
    assert hub._check_id("https://huggingface.co/datasets/mayflowergmbh/dolly-15k_de?x=1") == "mayflowergmbh/dolly-15k_de"
    for bad in ("", "a/b/c", "../etc", "x y"):
        try:
            hub._check_id(bad)
        except hub.HubError:
            continue
        raise AssertionError(bad)
    assert hub.translate("Kundenservice") == "customer support"
    assert hub.translate("Thema Medizin") == "medical"
    assert _FT_HUB_RE.search("Such mir Datensätze zu Kundenservice").group(1) == "Kundenservice"


# --- Suche, Vorschau, Import ---------------------------------------------------------------------------
def test_search_lists_public_sets_and_suggestions(admin, core):
    log: list[httpx.Request] = []
    core.http_transport = fake_hub(log)
    data = admin.get("/api/finetune/hub/search?q=Kundenservice&de=true").json()
    assert [i["id"] for i in data["items"]] == ["mayflowergmbh/dolly-15k_de", "firma/chat-de"]  # privat fehlt
    first = data["items"][0]
    assert (first["license"], first["size"], first["languages"]) == ("cc-by-sa-3.0", "10K – 100K", ["de"])
    assert data["items"][1]["gated"] and not data["token"] and len(data["suggestions"]) >= 6
    params = log[0].url.params
    assert params["search"] == "customer support" and params["filter"] == "language:de" and params["sort"] == "downloads"
    assert "authorization" not in log[0].headers


def test_preview_detects_formats_and_explains_errors(admin, core):
    core.http_transport = fake_hub()
    info = admin.get("/api/finetune/hub/preview?dataset=mayflowergmbh/dolly-15k_de").json()
    assert info["usable"] and info["split"] == "train" and info["total"] == 230 and len(info["samples"]) == 5
    assert info["samples"][0]["prompt"] == "Frage Nummer 0?\n\nKontext 0"
    text = admin.get("/api/finetune/hub/preview?dataset=texte/nur-text").json()
    assert not text["usable"] and text["format"]["kind"] == ""
    gated = admin.get("/api/finetune/hub/preview?dataset=firma/chat-de")
    assert gated.status_code == 422 and "Hugging-Face-Schlüssel" in gated.json()["detail"]
    missing = admin.get("/api/finetune/hub/preview?dataset=nix/da")
    assert missing.status_code == 422 and "gibt es nicht" in missing.json()["detail"]
    # mit Schlüssel geht der gesperrte Datensatz
    core.set("huggingface_token", "hf_test")
    chat = admin.get("/api/finetune/hub/preview?dataset=firma/chat-de").json()
    assert chat["usable"] and chat["format"]["kind"] == "chat" and len(chat["samples"]) == 2
    refused = admin.post("/api/finetune/hub/import", json={"dataset": "texte/nur-text"})
    assert refused.status_code == 422 and "kein Format, das Ægis erkennt" in refused.json()["detail"]


def test_import_pages_into_new_and_existing_dataset(admin, core):
    log: list[httpx.Request] = []
    core.http_transport = fake_hub(log)
    started = admin.post("/api/finetune/hub/import", json={"dataset": "mayflowergmbh/dolly-15k_de", "limit": 150})
    assert started.status_code == 200, started.text
    ds = started.json()
    assert ds["kind"] == "frei" and not ds["sensitive"] and ds["progress"]["phase"] == "hub"
    ds = wait(admin, ds["id"])
    assert ds["status"] == "bereit", ds["error"]
    assert ds["examples"] == 150 and ds["approved"] == 150
    rows = [r for r in log if r.url.path == "/rows"]
    assert [(r.url.params["offset"], r.url.params["length"]) for r in rows][-2:] == [("0", "100"), ("100", "50")]
    items = admin.get(f"/api/finetune/datasets/{ds['id']}/examples?filter=huggingface&limit=5").json()
    assert items["total"] == 150 and items["items"][0]["source"] == "huggingface:mayflowergmbh/dolly-15k_de"
    hf = ds["sources"]["huggingface"]
    assert (hf["rows"], hf["added"], hf["offset"]) == (150, 150, 0)
    # weitere Zeilen ab Zeile 150 in denselben Datensatz – nur bis zum Ende (230)
    more = admin.post("/api/finetune/hub/import", json={"dataset": hf["dataset"], "limit": 500, "offset": 150,
                                                        "dataset_id": ds["id"]})
    assert more.status_code == 200, more.text
    ds = wait(admin, ds["id"])
    assert ds["examples"] == 230 and ds["sources"]["huggingface"]["offset"] == 150
    # sofort trainierbar
    core.finetune.hardware_override = MAC_16
    plan = admin.post("/api/finetune/plan", json={"dataset_id": ds["id"], "base_model": "llama3.2-1b"})
    assert plan.status_code == 200 and plan.json()["params"]["iters"] >= 400


def test_hub_in_chat(admin, core):
    core.http_transport = fake_hub()
    ctx = _ctx(core)
    tool = TOOLS_BY_NAME["finetune_dataset"]
    found = run(tool.handler(ctx, action="hf_suchen", suche="Anweisungen"))
    assert found["treffer"][0]["kennung"] == "mayflowergmbh/dolly-15k_de" and "Schlüssel" in found["hinweis"]
    seen = run(tool.handler(ctx, action="hf_ansehen", hf_datensatz="mayflowergmbh/dolly-15k_de"))
    assert seen["verwendbar"] and seen["zeilen"] == 230 and len(seen["beispiele"]) == 3
    out = run(tool.handler(ctx, action="hf_importieren", hf_datensatz="mayflowergmbh/dolly-15k_de", anzahl=120,
                           name="Dolly"))
    assert out["gestartet"] and out["zeilen"] == 120 and out["name"] == "Dolly"
    run(core.finetune._gen_tasks[out["id"]]) if out["id"] in core.finetune._gen_tasks else None
    bad = run(tool.handler(ctx, action="hf_ansehen", hf_datensatz="nix/da"))
    assert "gibt es nicht" in bad.get("error", "") or "gibt es nicht" in json.dumps(bad, ensure_ascii=False)


# --- Training: länger und planbar ------------------------------------------------------------------------
def test_training_is_long_enough_even_for_small_datasets(admin, core):
    core.finetune.hardware_override = MAC_16
    dataset = policy_dataset(admin)
    n = dataset["approved"]
    assert n < 100  # kleiner Datensatz – früher ergab das nur ~20 Schritte

    def plan(**body):
        response = admin.post("/api/finetune/plan", json={"dataset_id": dataset["id"], "base_model": "llama3.2-1b", **body})
        assert response.status_code == 200, response.text
        return response.json()

    quick, normal, deep, intense = (plan(preset=p) for p in ("schnell", "ausgewogen", "gruendlich", "intensiv"))
    assert quick["params"]["iters"] >= 150 and normal["params"]["iters"] >= 400
    assert deep["params"]["iters"] >= 1000 and intense["params"]["iters"] >= 2500
    assert normal["params"]["patience"] == 0 and normal["params"]["keep_best"]  # kein vorzeitiges Ende mehr
    assert intense["est_seconds"] > normal["est_seconds"] > quick["est_seconds"]
    assert any("Kleiner Datensatz" in note for note in normal["notes"])
    assert normal["params"]["repeats"] >= 30
    # Wunschdauer: Schritte passen sich der Zeit an
    half, two = plan(overrides={"minutes": 30}), plan(overrides={"minutes": 120})
    assert two["params"]["iters"] > half["params"]["iters"] > 0
    assert 0.8 * 1800 < half["est_seconds"] < 1.3 * 1800
    # feste Schritte und eigene Epochen gehen weiterhin
    assert plan(overrides={"iters": 3000})["params"]["iters"] == 3000
    epochs = plan(overrides={"epochs": 1})["params"]["iters"]
    assert 20 <= epochs < 150
    meta = admin.get("/api/finetune/meta").json()
    assert meta["durations"]["480"].startswith("Über Nacht") and "intensiv" in meta["presets"]
