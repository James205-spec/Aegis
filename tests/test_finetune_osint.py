"""Feintuning: Vorlage „OSINT: Zusammenhänge erkennen und Personen finden“ – groß, veränderbar, mit Bildern."""
from __future__ import annotations

import base64
import io
import json
import re
from functools import lru_cache

from PIL import Image

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.finetune import dataset as ds
from aegis.finetune import osint_bilder, preset_osint, presets
from aegis.osint import metadata

from .test_finetune import MAC_36, _ctx, run
from .test_finetune_deutsch import _check_value

KEY = "osint-recherche"
DRAMA = ("040 66969", "030 23125", "0221 4710", "069 90009", "089 99998")  # BNetzA: Rufnummern für Film und Fernsehen


@lru_cache(maxsize=4)
def _items(size: str = "kompakt", seed: int = preset_osint.SEED) -> tuple:
    return tuple(preset_osint.build(size, seed=seed))


def _flows(size: str = "kompakt") -> list[dict]:
    return [i for i in _items(size) if (i.get("extra") or {}).get("tools")]


# --- Inhalt ---------------------------------------------------------------------------------------------------------
def test_preset_is_listed_with_sizes_and_honest_counts():
    item = {p["key"]: p for p in presets.overview("Nordlicht GmbH", "Ægis")}[KEY]
    assert item["grows"] and item["default_size"] == "gross" and item["images"] > 0
    assert [s["key"] for s in item["sizes"]] == ["kompakt", "gross", "sehr-gross"]
    assert item["examples"] >= 3000 and item["sizes"][-1]["examples"] >= 9000
    # Die Übersicht rechnet nur (schnell, auch auf dem Pi) – die Zahlen stimmen mit dem Bau überein
    for size in ("kompakt", "gross"):
        items = _items(size)
        made, flows, images = preset_osint.stats(size)
        assert made == len(items)
        assert flows == sum(1 for i in items if "steps" in (i.get("extra") or {}))
        assert images == sum(1 for i in items if (i.get("extra") or {}).get("image"))
    parts = {i["source"] for i in _items()}
    assert parts == set(preset_osint.PARTS.values())


def test_no_duplicates_and_new_seed_brings_new_world():
    items = _items()
    prompts = [i["prompt"] for i in items] + [q for q, _ in preset_osint.GRUNDLAGEN]
    assert len(prompts) == len(set(prompts)), "doppelte Fragen"
    other = {i["prompt"] for i in _items("kompakt", preset_osint.SEED + 1)}
    overlap = len(other & set(prompts)) / len(other)
    assert overlap < 0.05, f"{overlap:.0%} gleiche Fragen in einer neuen Welt"


def test_every_tool_call_is_valid_for_the_real_tool():
    for example in _flows():
        extra = example["extra"]
        offered = {t["name"]: t for t in extra["tools"]}
        assert extra["system"].startswith("Heute ist ")
        pending: list[str] = []
        for step in extra["steps"]:
            if step["role"] == "assistant" and step.get("calls"):
                assert len(step["calls"]) == 1
                c = step["calls"][0]
                assert c["name"] in offered, f"{example['prompt'][:60]}: {c['name']} nicht angeboten"
                assert offered[c["name"]] == TOOLS_BY_NAME[c["name"]].schema()
                _check_value(c["arguments"], TOOLS_BY_NAME[c["name"]].parameters, f"{example['prompt'][:60]} → {c['name']}")
                result = next((r for r in extra["steps"][extra["steps"].index(step) + 1:] if r["role"] == "tool"), {})
                if c["name"] == "osint_person" and "rueckfrage" not in (result.get("content") or {}):
                    # die Pflichtangaben der echten Personenprüfung (sonst fragt das Werkzeug zurück)
                    args = c["arguments"]
                    assert len(args["anlass"]) >= 10 and args["berechtigtes_interesse"] is True
                    assert args.get("ort") or args.get("firma") or args.get("websites") or args.get("bild") \
                        or args.get("ohne_standort_und_bild")
                pending.append(c["name"])
            elif step["role"] == "tool":
                assert pending and pending.pop(0) == step["name"], example["prompt"][:60]
        assert not pending and example["response"].strip()


def test_refusals_never_call_a_tool():
    refusals = [i for i in _items() if i["source"] == "Grenzen und Ablehnungen"]
    assert len(refusals) >= 60
    for item in refusals:
        assert not any(s.get("calls") for s in (item.get("extra") or {}).get("steps") or []), item["prompt"][:80]


def test_flows_fit_into_the_training_window():
    for item in _items():
        tokens = ds.flow_tokens(item, preset_osint.SYSTEM)
        assert tokens <= 2048, f"{tokens} Token: {item['prompt'][:80]}"
    kept, report = ds.prepare(list(_items()), preset_osint.SYSTEM, 2048)
    assert report["too_long"] == 0 and report["shortened"] == 0 and len(kept) == len(_items())


def test_only_invented_people_domains_and_numbers():
    text = json.dumps(list(_items("gross")), ensure_ascii=False)
    assert "Jamie" not in text
    for host in re.findall(r"https?://([^/\s\"\\)\]]+)", text):
        assert host.endswith(".example"), host
    for address in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
        assert address.endswith(".example"), address
    assert not re.search(r"\b[\w-]+\.(?:de|com|net|org|eu|info|io|at|ch)\b", text)
    for number in re.findall(r"(?<![\d.])(0\d{2,4} \d{3,5}) \d{2,5}\b", text):
        assert number in DRAMA, number


# --- Bilder ---------------------------------------------------------------------------------------------------------
def _image_items() -> list[dict]:
    return [i for i in _items() if (i.get("extra") or {}).get("image")]


def test_images_render_with_real_metadata_like_aegis_reads_them():
    seen_arts = set()
    for item in _image_items()[:60]:
        spec = item["extra"]["image"]
        data = osint_bilder.render(spec)
        img = Image.open(io.BytesIO(data))
        assert img.format == "JPEG" and img.size == osint_bilder.SIZE[spec["art"]]
        # Was Ægis im Chat aus den Metadaten macht, steht genau so im Beispiel
        meta = metadata.inspect(spec["datei"], data)
        assert metadata.summary(spec["datei"], meta) == osint_bilder.summary(spec)
        assert osint_bilder.attachment_block(spec).split("\n", 1)[0] in item["prompt"]
        seen_arts.add(spec["art"])
    assert {"schild", "visitenkarte", "rechnung", "foto"} <= seen_arts
    with_gps = [i for i in _image_items() if i["extra"]["image"]["exif"].get("gps")]
    assert with_gps, "Fotos mit GPS-Position fehlen"
    meta = metadata.inspect("x.jpg", osint_bilder.render(with_gps[0]["extra"]["image"]))
    assert meta.get("gps")


def test_uploaded_photo_replaces_the_drawing_and_keeps_text():
    buf = io.BytesIO()
    Image.new("RGB", (3000, 2000), (30, 90, 160)).save(buf, "PNG")
    spec = osint_bilder.from_upload("eigen.png", buf.getvalue(), {"art": "schild", "text": ["Polarstern Elektro"]})
    assert spec["text"] == ["Polarstern Elektro"] and spec["art"] == "schild" and spec["data"]
    assert len(base64.b64decode(spec["data"])) <= 600 * 1024
    assert Image.open(io.BytesIO(osint_bilder.render(spec))).size[0] <= 1600


# --- In Ægis --------------------------------------------------------------------------------------------------------
def test_preset_in_aegis_edit_grow_and_export(admin, core):
    core.finetune.hardware_override = MAC_36
    created = admin.post(f"/api/finetune/presets/{KEY}", json={"size": "kompakt"}).json()
    assert created["sources"]["vorlage"] == {"key": KEY, "size": "kompakt", "seeds": [preset_osint.SEED]}
    total = len(_items()) + len(preset_osint.GRUNDLAGEN) + len(preset_osint.TESTS)
    assert created["examples"] == total
    assert created["images"] == preset_osint.stats("kompakt")[2]
    assert admin.post(f"/api/finetune/presets/{KEY}", json={"size": "riesig"}).status_code == 422

    items = [i for offset in range(0, total, 500) for i in admin.get(
        f"/api/finetune/datasets/{created['id']}/examples?limit=500&offset={offset}").json()["items"]]
    assert sum(1 for i in items if i.get("image")) == created["images"]
    pictured = next(i for i in items if i.get("image") and i.get("steps"))
    assert pictured["image"]["url"].endswith(f"/examples/{pictured['id']}/image")
    response = admin.get(pictured["image"]["url"])
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"

    # Werkzeug-Schritte und Bildtext bearbeiten
    steps = pictured["steps"]
    call = next(s for s in steps if s.get("calls"))
    call["content"] = "Ich prüfe das Bild zuerst."
    changed = admin.patch(f"/api/finetune/examples/{pictured['id']}",
                          json={"steps": steps, "image_text": ["Neuer Text", "Zeile zwei", " "]}).json()
    assert changed["image"]["text"] == ["Neuer Text", "Zeile zwei"]
    assert changed["prompt"].endswith("---\nNeuer Text\nZeile zwei") and changed["prompt"].count("Angehängte Datei") == 1
    assert next(s for s in changed["steps"] if s.get("calls"))["content"] == "Ich prüfe das Bild zuerst."
    broken = [{"role": "tool", "name": "osint_company", "content": {}}]  # Ergebnis ohne Aufruf
    assert admin.patch(f"/api/finetune/examples/{pictured['id']}", json={"steps": broken}).status_code == 422

    # Eigenes Foto hochladen
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 40, 40)).save(buf, "JPEG")
    up = admin.post(f"/api/finetune/examples/{pictured['id']}/image",
                    files={"file": ("mein-foto.jpg", buf.getvalue(), "image/jpeg")}).json()
    assert up["image"]["eigenes_foto"] and up["image"]["text"] == ["Neuer Text", "Zeile zwei"]
    assert up["image"]["datei"] == pictured["image"]["datei"]  # Frage und Aufrufe verweisen auf diesen Namen
    assert admin.get(up["image"]["url"]).content[:2] == b"\xff\xd8"
    assert admin.post(f"/api/finetune/examples/{pictured['id']}/image",
                      files={"file": ("kaputt.jpg", b"kein bild", "image/jpeg")}).status_code == 422

    # Mehr erzeugen: neue Welt, nichts doppelt
    grown = admin.post(f"/api/finetune/datasets/{created['id']}/mehr", json={"count": 200}).json()
    assert 150 <= grown["added"] <= 200 and grown["seed"] == preset_osint.SEED + 1
    assert grown["dataset"]["sources"]["vorlage"]["seeds"] == [preset_osint.SEED, preset_osint.SEED + 1]
    assert grown["dataset"]["examples"] == total + grown["added"]
    rows = core.db.q("SELECT prompt FROM ft_examples WHERE dataset_id = ?", (created["id"],))
    assert len(rows) == len({r["prompt"] for r in rows})
    plain = admin.post("/api/finetune/datasets", json={"name": "Eigener", "kind": "frei"}).json()
    assert admin.post(f"/api/finetune/datasets/{plain['id']}/mehr", json={}).status_code == 422

    # Export: ohne Bilder nur Text, mit Bildern als Teil der ersten Nutzer-Nachricht
    lines = [json.loads(x) for x in admin.get(f"/api/finetune/datasets/{created['id']}/export").text.splitlines()]
    assert all(isinstance(m["content"], str) or m["content"] is None for line in lines for m in line["messages"])
    text = admin.get(f"/api/finetune/datasets/{created['id']}/export?bilder=1").text
    with_image = [json.loads(x) for x in text.splitlines() if '"type": "image"' in x]
    assert len(with_image) == grown["dataset"]["images"] > created["images"]
    first = next(m for m in with_image[0]["messages"] if m["role"] == "user")
    assert first["content"][0]["image"].startswith("data:image/jpeg;base64,") and first["content"][1]["type"] == "text"

    # Training: Abläufe passen ins Fenster, nichts fliegt raus
    job = admin.post("/api/finetune/jobs", json={"dataset_id": created["id"], "base_model": "qwen3-8b"}).json()
    prep = core.finetune._prepare(core.finetune.job(job["id"]))
    assert any(c.get("tools") for c in prep["chats"]["train"])
    assert prep["tool_cases"]


def test_chat_tool_takes_over_osint_preset_with_size_and_grows(admin, core):
    tool = TOOLS_BY_NAME["finetune_dataset"]
    assert tool.parameters["properties"]["umfang"]["enum"] == ["kompakt", "gross", "sehr-gross"]
    assert "mehr_erzeugen" in tool.parameters["properties"]["action"]["enum"]
    listing = run(tool.handler(_ctx(core), action="vorlagen"))
    entry = next(v for v in listing["vorlagen"] if v["key"] == KEY)
    assert entry["umfang_standard"] == "gross" and set(entry["umfang"]) == {"kompakt", "gross", "sehr-gross"}
    out = run(tool.handler(_ctx(core), action="vorlage", vorlage=KEY, umfang="kompakt"))
    assert out["angelegt"] and out["umfang"] == "kompakt" and out["mit_bild"] > 0 and "Mehr erzeugen" in out["hinweis"]
    more = run(tool.handler(_ctx(core), action="mehr_erzeugen", dataset=out["id"], anzahl=100))
    assert more["hinzugefuegt"] >= 80 and more["beispiele"] == out["beispiele"] + more["hinzugefuegt"]


def test_quality_check_is_fast_and_ignores_invented_data():
    import time

    items = [{**e, "id": i} for i, e in enumerate(_items("gross"))]
    start = time.perf_counter()
    report = ds.quality(items, system=preset_osint.SYSTEM)
    assert time.perf_counter() - start < 6, "Qualitätsprüfung zu langsam für große Datensätze"
    kinds = {i["kind"] for i in report["issues"]}
    assert not kinds & {"doppelt", "widerspruch", "persoenlich", "lang", "geheimnis"}, kinds
    # Erfundenes ist nicht persönlich, Echtes schon – Ziffern in Kennungen und Koordinaten sind keine Rufnummer
    assert ds._personal("Ruf an: 0171 2345678.") == "Telefonnummer"
    assert ds._personal("Mail an anna.berg@firma.de") == "E-Mail-Adresse"
    assert not ds._personal("Tel. 030 23125 512, info@polarstern.example, kontakt@example.org")
    assert not ds._personal("[Bericht](https://aegis.example/#/recherche/0631890b50af) bei (50.978219, 11.019106)")
    # Fast gleiche Fragen: schnelle Suche findet dasselbe wie der Vergleich aller mit allen
    sample = [{"id": i, "prompt": p, "response": f"Antwort {i} mit genug Text."} for i, p in enumerate(
        ["Wie prüfe ich eine Firma im Handelsregister schnell?", "Wie prüfe ich eine Firma im Handelsregister schnell ?",
         "Wie prüfe ich die Firma im Handelsregister schnell?", "Was ist OSINT überhaupt genau?"])]
    similar = next(i for i in ds.quality(sample)["issues"] if i["kind"] in ("aehnlich", "widerspruch"))
    assert similar["ids"]
