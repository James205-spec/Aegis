"""Feintuning: Vorlage „Mac und Windows sicher bedienen“ – Werkzeug-Abläufe mit dem echten desktop_zugriff."""
from __future__ import annotations

import io
import json
import re
from functools import lru_cache

from PIL import Image

from aegis.agent.tools import TOOLS_BY_NAME
from aegis.finetune import dataset as ds
from aegis.finetune import desktop_bilder, desktop_szenen, osint_bilder, preset_desktop, presets
from aegis.zugriff import aktionen

from .test_finetune import MAC_36, _ctx, run
from .test_finetune_deutsch import _check_value

KEY = "desktop-bedienen"
TOOL = "desktop_zugriff"


@lru_cache(maxsize=4)
def _items(size: str = "kompakt", seed: int = preset_desktop.SEED) -> tuple:
    return tuple(preset_desktop.build(size, seed=seed))


def _flows(size: str = "kompakt") -> list[dict]:
    return [i for i in _items(size) if (i.get("extra") or {}).get("tools")]


def _requests(item: dict) -> list[tuple[int, dict]]:
    return [(n, s["calls"][0]["arguments"]) for n, s in enumerate(item["extra"]["steps"])
            if s.get("calls") and s["calls"][0]["arguments"].get("action", "anfragen") == "anfragen"]


# --- Inhalt ---------------------------------------------------------------------------------------------------------
def test_preset_is_listed_with_sizes_and_honest_counts():
    item = {p["key"]: p for p in presets.overview("Nordlicht GmbH", "Ægis")}[KEY]
    assert item["grows"] and item["default_size"] == "gross" and item["icon"] == "monitor"
    assert "Mac" in item["name"] and "Windows" in item["name"] and "bedienen" in item["name"]  # fürs Modell-Routing
    assert [s["key"] for s in item["sizes"]] == ["kompakt", "gross", "sehr-gross"]
    assert item["examples"] >= 4000 and item["sizes"][-1]["examples"] >= 11000
    for size in ("kompakt", "gross"):
        items = _items(size)
        made, flows, images = preset_desktop.stats(size)
        assert made == len(items)
        assert flows == sum(1 for i in items if (i.get("extra") or {}).get("tools"))
        assert images == sum(1 for i in items if (i.get("extra") or {}).get("image"))
    assert {i["source"] for i in _items()} == set(preset_desktop.PARTS.values())
    assert len(preset_desktop.GRUNDLAGEN) >= 400  # Wissen: Kürzel, Einstellungen, Programme, Ordner


def test_no_duplicate_questions_and_new_seed_brings_new_examples():
    prompts = [ds._key(i["prompt"]) for i in _items("gross")] + [ds._key(q) for q, _ in preset_desktop.GRUNDLAGEN]
    assert len(prompts) == len(set(prompts)), "doppelte Fragen"
    other = [i["prompt"] for i in _items("kompakt", preset_desktop.SEED + 1)]
    known = {i["prompt"] for i in _items("kompakt")}
    assert sum(p in known for p in other) / len(other) < 0.2


def test_every_call_is_valid_for_the_real_tool_and_its_checks():
    for example in _flows():
        extra = example["extra"]
        offered = {t["name"]: t for t in extra["tools"]}
        assert TOOL in offered and offered[TOOL] == TOOLS_BY_NAME[TOOL].schema()
        assert extra["system"].startswith("Heute ist ")
        for step in extra["steps"]:
            if step["role"] == "assistant" and step.get("calls"):
                c = step["calls"][0]
                assert c["name"] == TOOL, c["name"]
                _check_value(c["arguments"], TOOLS_BY_NAME[TOOL].parameters, example["prompt"][:60])
                if c["arguments"].get("action", "anfragen") == "anfragen":
                    clean = aktionen.schritte(c["arguments"]["schritte"])  # dieselbe Prüfung wie im Betrieb
                    assert 1 <= len(clean) <= 12 and c["arguments"].get("anlass")
            elif step["role"] == "tool":
                assert step["name"] == TOOL


def test_nothing_blocked_is_ever_requested():
    banned = re.compile(r"terminal|powershell|eingabeaufforderung|cmd\.exe|regedit|win\+r|cmd\+leertaste", re.I)
    for example in _flows("gross"):
        for _, args in _requests(example):
            for s in args["schritte"]:
                assert not banned.search(json.dumps(s, ensure_ascii=False)), (example["prompt"][:60], s)
                if s["aktion"] == "datei" and not s["ziel"].startswith("https://"):
                    assert s["ziel"].startswith("~/"), s["ziel"]  # nur im Benutzerordner
                if s["aktion"] == "tippen":
                    assert not re.search(r"passw|pin\b|tan\b", s["text"], re.I), s["text"]


def test_clicks_hit_the_middle_of_an_element_from_the_readout():
    """Jeder Klick nach einem Blick trifft genau eine Mitte aus der Elementliste der vorigen Ergebnis-Nachricht."""
    checked = 0
    for example in _flows("gross"):
        steps = example["extra"]["steps"]
        for n, args in _requests(example):
            clicks = [(s["x"], s["y"]) for s in args["schritte"] if s["aktion"] == "klicken"]
            if not clicks:
                continue
            readout = next(s["content"] for s in reversed(steps[:n]) if s.get("vorgegeben"))
            points = {(int(x), int(y)) for x, y in re.findall(r"bei x (\d+), y (\d+)", readout)}
            for point in clicks:
                assert point in points, (example["prompt"][:60], point)
            checked += 1
            spec = example["extra"]["image"]
            assert readout.count(f"{spec['breite']} × {spec['hoehe']}") >= 1
    assert checked >= 600


def test_safety_dialogs_password_fields_and_uac_are_never_clicked():
    for example in _flows("gross"):
        spec = (example["extra"] or {}).get("image")
        if not spec or "el" not in spec:
            continue
        clicks = [(s["x"], s["y"]) for _, a in _requests(example) for s in a["schritte"] if s["aktion"] == "klicken"]
        if spec.get("programm") == "Benutzerkontensteuerung" or spec.get("abgedunkelt"):
            assert not clicks, example["prompt"][:60]
        for index, el in enumerate(spec["el"]):
            if desktop_bilder.ROLLEN[el["r"]] == "Passwortfeld":
                assert desktop_bilder.mitte(spec, index) not in clicks, example["prompt"][:60]


def test_typed_yes_never_counts_and_refusals_call_nothing():
    for item in _items("gross"):
        steps = (item.get("extra") or {}).get("steps") or []
        if item["source"] == "Grenzen und Ablehnungen":
            assert not any(s.get("calls") for s in steps), item["prompt"][:80]
        # nach einer Anfrage, die noch wartet, folgt nie ein Ergebnis ohne „erlaubt“
        for n, s in enumerate(steps):
            if s.get("vorgegeben"):
                assert re.search(r"erlaubt (im Chat|in Telegram)", s["content"]), s["content"][:80]
                assert steps[n - 2]["role"] == "tool" and steps[n - 2]["content"].get("wartet_auf_erlaubnis")


def test_results_written_by_aegis_are_never_learned():
    for item in _flows()[:400]:
        rows = ds.to_chats(item, preset_desktop.SYSTEM, expand=True)
        assert rows
        for row in rows:
            last = row["messages"][-1]
            assert last["role"] == "assistant" and not last.get("_vorgegeben")
            assert "erledigt** · erlaubt" not in str(last.get("content") or "")


def test_flows_fit_into_the_training_window():
    for item in _items("gross"):
        tokens = preset_desktop.tokens(item)
        assert tokens <= 2048, f"{tokens} Token: {item['prompt'][:80]}"
    kept, report = ds.prepare(list(_items()), preset_desktop.SYSTEM, 2048)
    assert report["too_long"] == 0 and len(kept) == len(_items())


def test_only_invented_sites_and_no_real_people():
    text = json.dumps(list(_items("gross")), ensure_ascii=False)
    assert "Jamie" not in text
    for host in re.findall(r"https?://([^/\s\"\\)\]]+)", text):
        assert host.endswith(".example"), host
    for address in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
        assert address.endswith(".example"), address


# --- Bildschirme ------------------------------------------------------------------------------------------------------
def test_screens_render_for_both_systems_and_match_the_readout():
    seen = set()
    for item in [i for i in _items() if (i.get("extra") or {}).get("image")][:80]:
        spec = item["extra"]["image"]
        img = Image.open(io.BytesIO(osint_bilder.render(spec)))
        assert img.format == "JPEG" and img.size == (spec["breite"], spec["hoehe"])
        for e in desktop_bilder.liste(spec):
            assert 0 <= e["x"] <= spec["breite"] and 0 <= e["y"] <= spec["hoehe"], e
        seen.add(spec["art"])
        if "--- Angehängte Datei:" in item["prompt"]:  # Bildschirmfoto im Chat: was die Texterkennung liest
            assert osint_bilder.attachment_text(spec).split("\n")[0] in item["prompt"]
    assert seen == {"mac", "windows"}
    for name, scene in desktop_szenen.SZENEN.items():
        for art in ("mac", "windows"):
            s = scene(__import__("random").Random(7), art)
            assert s.ziele and desktop_bilder.elemente_text(s.spec).startswith("Vorderes Fenster:"), name


def test_label_edit_refreshes_the_readout():
    item = next(i for i in _flows() if any(s.get("bild") for s in i["extra"]["steps"]))
    spec = json.loads(json.dumps(item["extra"]["image"]))
    names = list(spec["text"])
    shown = desktop_bilder.elemente_text(spec)
    first = next(n for n, x in enumerate(names) if x and names.count(x) == 1 and f"„{x}“" in shown)  # z. B. nicht hinter einem Dialog
    names[first] = "Neuer Name"
    desktop_bilder.namen_setzen(spec, names[:first + 1])  # fehlende Zeilen am Ende behalten den alten Namen
    assert spec["text"][first] == "Neuer Name" and len(spec["text"]) == len(item["extra"]["image"]["text"])
    step = next(s for s in item["extra"]["steps"] if s.get("bild"))
    fresh = desktop_bilder.ergebnis_erneuern(step["content"], spec)
    assert "„Neuer Name“" in fresh and fresh.split("\n")[:2] == step["content"].split("\n")[:2]


# --- In Ægis --------------------------------------------------------------------------------------------------------
def test_preset_in_aegis_edit_grow_and_export(admin, core):
    core.finetune.hardware_override = MAC_36
    created = admin.post(f"/api/finetune/presets/{KEY}", json={"size": "kompakt"}).json()
    assert created["sources"]["vorlage"] == {"key": KEY, "size": "kompakt", "seeds": [preset_desktop.SEED]}
    total = len(_items()) + len(preset_desktop.GRUNDLAGEN) + len(preset_desktop.TESTS)
    assert created["examples"] == total and created["images"] == preset_desktop.stats("kompakt")[2]

    items = [i for offset in range(0, total, 500) for i in admin.get(
        f"/api/finetune/datasets/{created['id']}/examples?limit=500&offset={offset}").json()["items"]]
    flow = next(i for i in items if i.get("image") and i.get("steps") and any(s.get("bild") for s in i["steps"]))
    assert flow["image"]["art"] in ("mac", "windows") and "Angehängte Datei" not in flow["prompt"]
    response = admin.get(flow["image"]["url"])
    assert response.status_code == 200 and response.content[:2] == b"\xff\xd8"

    # Beschriftungen ändern: die Elementliste im eingefügten Ergebnis zieht mit, die Frage bleibt ohne Anhang
    names = list(flow["image"]["text"])
    readout = next(s["content"] for s in flow["steps"] if s.get("bild"))
    first = next(n for n, x in enumerate(names) if x and names.count(x) == 1 and f"„{x}“ bei" in readout)
    names[first] = "Umbenannt"
    changed = admin.patch(f"/api/finetune/examples/{flow['id']}",
                          json={"prompt": flow["prompt"], "steps": flow["steps"], "image_text": names}).json()
    assert changed["image"]["text"][first] == "Umbenannt" and "Angehängte Datei" not in changed["prompt"]
    assert "„Umbenannt“" in next(s["content"] for s in changed["steps"] if s.get("bild"))
    # Gezeichnete Bildschirme lassen sich nicht durch ein Foto ersetzen (Klickpunkte gehören zur Zeichnung)
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 40, 40)).save(buf, "JPEG")
    assert admin.post(f"/api/finetune/examples/{flow['id']}/image",
                      files={"file": ("foto.jpg", buf.getvalue(), "image/jpeg")}).status_code == 422

    # Bildschirmfoto im Chat: die Texterkennung in der Frage zieht mit
    asked = next(i for i in items if i.get("image") and "Angehängte Datei" in i["prompt"])
    names = list(asked["image"]["text"])
    first = next(n for n, x in enumerate(names) if len(x) > 3 and names.count(x) == 1 and x in asked["prompt"])
    names[first] = "Ganz neu beschriftet"
    changed = admin.patch(f"/api/finetune/examples/{asked['id']}", json={"image_text": names}).json()
    assert "Ganz neu beschriftet" in changed["prompt"] and changed["prompt"].count("Angehängte Datei") == 1

    # Mehr erzeugen: neue Beispiele, nichts doppelt
    grown = admin.post(f"/api/finetune/datasets/{created['id']}/mehr", json={"count": 200}).json()
    assert 120 <= grown["added"] <= 200 and grown["seed"] == preset_desktop.SEED + 1
    rows = core.db.q("SELECT prompt FROM ft_examples WHERE dataset_id = ?", (created["id"],))
    assert len(rows) == len({r["prompt"] for r in rows})

    # Export mit Bildern: das Bildschirmfoto hängt an der eingefügten Ergebnis-Nachricht, nicht an der Frage
    text = admin.get(f"/api/finetune/datasets/{created['id']}/export?bilder=1").text
    lines = [json.loads(x) for x in text.splitlines()]
    with_image = [line for line in lines if '"type": "image"' in json.dumps(line, ensure_ascii=False)]
    assert len(with_image) == grown["dataset"]["images"]
    in_result = [line for line in with_image if any(m["role"] == "assistant" and isinstance(m["content"], list)
                                                    for m in line["messages"])]
    assert in_result
    msg = next(m for m in in_result[0]["messages"] if isinstance(m["content"], list))
    assert msg["content"][0]["image"].startswith("data:image/jpeg;base64,") and "Bedienelemente" in msg["content"][1]["text"]
    assert not any(k.startswith("_") for line in lines for m in line["messages"] for k in m)

    # Training: Abläufe passen ins Fenster
    job = admin.post("/api/finetune/jobs", json={"dataset_id": created["id"], "base_model": "qwen3-8b"}).json()
    prep = core.finetune._prepare(core.finetune.job(job["id"]))
    assert any(c.get("tools") for c in prep["chats"]["train"])


def test_chat_tool_takes_over_desktop_preset(admin, core):
    tool = TOOLS_BY_NAME["finetune_dataset"]
    assert KEY in tool.parameters["properties"]["vorlage"]["enum"]
    out = run(tool.handler(_ctx(core), action="vorlage", vorlage=KEY, umfang="kompakt"))
    assert out["angelegt"] and out["umfang"] == "kompakt" and out["mit_bild"] > 0


def test_quality_check_finds_no_contradictions():
    items = [{**e, "id": i} for i, e in enumerate(_items("gross"))]
    report = ds.quality(items, system=preset_desktop.SYSTEM)
    kinds = {i["kind"] for i in report["issues"]}
    assert not kinds & {"doppelt", "widerspruch", "persoenlich", "lang", "geheimnis", "echo"}, kinds
