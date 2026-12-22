"""Model folder and hardware check (2026-12-15): open the local models in Explorer/Finder, drop another model in
(.gguf or a safetensors folder → Ollama model), download through Ollama, install Ollama; plus the hardware check page."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest

from aegis.localai import models, ordner
from aegis.localai.service import local_ai

from .conftest import EMPLOYEE, login_as, make_user
from .ollama_fake import FakeOllama
from .test_localai import M3_PRO

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "aegis" / "web"
GGUF = b"GGUF" + b"\x03\x00\x00\x00" + b"\x00" * 2048


@pytest.fixture
def folders(tmp_path, monkeypatch):
    hw = tmp_path / "hw.json"
    hw.write_text(json.dumps(M3_PRO))
    monkeypatch.setenv("AEGIS_HARDWARE_FIXTURE", str(hw))
    inbox, store = tmp_path / "Ægis Modelle", tmp_path / "ollama-models"
    monkeypatch.setenv("AEGIS_MODEL_INBOX", str(inbox))
    monkeypatch.setenv("OLLAMA_MODELS", str(store))
    monkeypatch.setenv("AEGIS_OPEN_FOLDERS", "1")
    monkeypatch.setattr(ordner, "STABLE_SECONDS", 0.0)
    opened: list[list[str]] = []
    monkeypatch.setattr(ordner, "_launch", opened.append)
    return {"inbox": inbox, "store": store, "opened": opened}


@pytest.fixture
def fake():
    return FakeOllama({"qwen3:8b": 5.2})


@pytest.fixture
def box(admin, core, fake, folders):
    core.http_transport = fake.transport()
    local_ai(core).forget_nodes()
    return admin


def put_model(store: Path, name: str, data: bytes = b"weights") -> Path:
    """Like Ollama: manifest under manifests/registry.ollama.ai/library/<model>/<tag>, weights as a sha256 blob."""
    digest = hashlib.sha256(data).hexdigest()
    blob = store / "blobs" / f"sha256-{digest}"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(data)
    manifest = ordner._manifest(store, name)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"schemaVersion": 2, "layers": [
        {"mediaType": "application/vnd.ollama.image.template", "digest": "sha256:" + "0" * 64},
        {"mediaType": "application/vnd.ollama.image.model", "digest": f"sha256:{digest}", "size": len(data)}]}))
    return blob


def wait_state(client, file: str, states=("fertig", "fehler"), timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        entries = client.get("/api/lokal/ordner").json()["inbox"]["entries"]
        hit = next((e for e in entries if e["file"] == file), None)
        if hit and hit["state"] in states:
            return hit
        time.sleep(0.05)
    raise AssertionError(f"{file} wurde nicht fertig")


# --- Where the models are ---------------------------------------------------------------------------------------------
def test_manifest_paths_follow_ollama(tmp_path):
    assert ordner._manifest(tmp_path, "qwen3:8b") == tmp_path / "manifests/registry.ollama.ai/library/qwen3/8b"
    assert ordner._manifest(tmp_path, "llama3.2") == tmp_path / "manifests/registry.ollama.ai/library/llama3.2/latest"
    assert ordner._manifest(tmp_path, "robin/vera:8b") == tmp_path / "manifests/registry.ollama.ai/robin/vera/8b"
    assert ordner._manifest(tmp_path, "hf.co/bartowski/Qwen3-GGUF:Q4_K_M") == \
        tmp_path / "manifests/hf.co/bartowski/Qwen3-GGUF/Q4_K_M"
    # no way out of the folder
    assert ".." not in ordner._manifest(tmp_path, "../../etc:passwd").parts


def test_model_file_is_the_weights_blob(folders):
    blob = put_model(folders["store"], "qwen3:8b")
    assert ordner.model_file("qwen3:8b") == blob
    assert ordner.model_file("gibtsnicht:1b") is None


def test_ollama_folder_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    monkeypatch.setattr(ordner.Path, "home", lambda: tmp_path)
    assert ordner.ollama_dir() == tmp_path / ".ollama" / "models"
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "anders"))
    assert ordner.ollama_dir() == tmp_path / "anders"


# --- Page data and opening in Explorer/Finder ----------------------------------------------------------------------------
def test_overview_shows_folders_models_and_files(box, folders):
    put_model(folders["store"], "qwen3:8b")
    folders["inbox"].mkdir()
    (folders["inbox"] / "Mistral-7B-Q4_K_M.gguf").write_bytes(GGUF)
    (folders["inbox"] / "halb.gguf.part").write_bytes(b"GG")      # still downloading → not listed
    (folders["inbox"] / "notiz.txt").write_text("x")              # not a model
    data = box.get("/api/lokal/ordner").json()
    assert data["can_open"] and data["ollama_here"] and data["ollama"]["online"]
    assert data["ollama_dir"]["path"] == str(folders["store"]) and data["ollama_dir"]["bytes"] > 0
    assert data["inbox"]["path"] == str(folders["inbox"]) and data["inbox"]["auto"] is True
    assert [e["file"] for e in data["inbox"]["entries"]] == ["Mistral-7B-Q4_K_M.gguf"]
    entry = data["inbox"]["entries"][0]
    assert entry["state"] == "neu" and entry["label"] == "Mistral-7B-Q4_K_M" and entry["kind"] == "gguf"
    qwen = next(m for m in data["installed"] if m["name"] == "qwen3:8b")
    assert qwen["file"].startswith("sha256-") and qwen["label"] == "Qwen 3 8B"


def test_open_folders_in_explorer(box, folders, monkeypatch):
    blob = put_model(folders["store"], "qwen3:8b")
    monkeypatch.setattr(ordner, "_system", lambda: "windows")
    assert box.post("/api/lokal/ordner/oeffnen", json={"was": "eingang"}).json()["path"] == str(folders["inbox"])
    assert folders["inbox"].is_dir(), "der Eingang entsteht beim ersten Öffnen"
    box.post("/api/lokal/ordner/oeffnen", json={"was": "ollama"})
    box.post("/api/lokal/ordner/oeffnen", json={"was": "modell", "model": "qwen3:8b"})
    assert folders["opened"] == [["explorer.exe", str(folders["inbox"])], ["explorer.exe", str(folders["store"])],
                                 ["explorer.exe", f"/select,{blob}"]]
    monkeypatch.setattr(ordner, "_system", lambda: "macos")
    box.post("/api/lokal/ordner/oeffnen", json={"was": "modell", "model": "qwen3:8b"})
    assert folders["opened"][-1] == ["open", "-R", str(blob)]
    assert box.post("/api/lokal/ordner/oeffnen", json={"was": "modell", "model": "fehlt:1b"}).status_code == 404
    # only fixed folders – the browser never names a path
    assert box.post("/api/lokal/ordner/oeffnen", json={"was": "C:\\Windows"}).status_code == 422


def test_open_only_in_the_app_on_this_computer(box, folders, monkeypatch):
    monkeypatch.delenv("AEGIS_OPEN_FOLDERS")
    response = box.post("/api/lokal/ordner/oeffnen", json={"was": "eingang"})
    assert response.status_code == 409 and "Ægis-App" in response.json()["detail"]
    assert box.get("/api/lokal/ordner").json()["can_open"] is False
    assert not folders["opened"]


def test_ollama_folder_of_another_computer_is_not_opened(box, core, folders):
    core.set("ollama_url", "http://192.168.178.40:11434")
    assert box.post("/api/lokal/ordner/oeffnen", json={"was": "ollama"}).status_code == 409
    assert box.get("/api/lokal/ordner").json()["ollama_here"] is False


def test_only_admins_change_the_folder(box, client, folders):
    make_user(box, EMPLOYEE)
    other = login_as(client.app, EMPLOYEE)
    assert other.get("/api/lokal/ordner").status_code == 200
    assert other.post("/api/lokal/ordner/oeffnen", json={"was": "eingang"}).status_code == 403
    assert other.put("/api/lokal/ordner/datei?name=x.gguf", content=GGUF).status_code == 403
    assert other.post("/api/lokal/ordner/ollama", json={"aktion": "installieren"}).status_code == 403


# --- Dropping a model in → Ollama model ---------------------------------------------------------------------------------
def test_gguf_file_becomes_an_ollama_model(box, core, fake, folders):
    folders["inbox"].mkdir()
    (folders["inbox"] / "Mistral-7B-Q4_K_M.gguf").write_bytes(GGUF)
    entry = box.get("/api/lokal/ordner").json()["inbox"]["entries"][0]
    started = box.post("/api/lokal/ordner/uebernehmen", json={"key": entry["key"], "label": "Mein Mistral"}).json()
    assert started["state"] == "laeuft" and started["model"] == "mein-mistral:latest"
    done = wait_state(box, "Mistral-7B-Q4_K_M.gguf")
    assert done["state"] == "fertig" and done["model"] == "mein-mistral:latest", done
    created = fake.created[-1]
    digest = "sha256:" + hashlib.sha256(GGUF).hexdigest()
    assert created["model"] == "mein-mistral:latest" and created["files"] == {"Mistral-7B-Q4_K_M.gguf": digest}
    assert fake.blobs[digest] == GGUF
    reg = models.get(core, "mein-mistral:latest")
    assert reg["source"] == "eigen" and reg["label"] == "Mein Mistral"
    assert reg["meta"]["imported_from"] == "Mistral-7B-Q4_K_M.gguf"
    listed = box.get("/api/lokal/ordner").json()
    assert any(m["name"] == "mein-mistral:latest" and m["imported"] for m in listed["installed"])
    # the file stays, but is never taken over twice (also not after a restart: remembered in the data folder)
    assert (folders["inbox"] / "Mistral-7B-Q4_K_M.gguf").exists()
    local_ai(core)._ordner = None
    again = box.get("/api/lokal/ordner").json()["inbox"]["entries"][0]
    assert again["state"] == "fertig" and again["model"] == "mein-mistral:latest"
    assert box.post("/api/lokal/ordner/uebernehmen", json={"key": again["key"]}).status_code == 200
    assert len(fake.created) == 1


def test_safetensors_folder_becomes_a_model(box, fake, folders):
    model = folders["inbox"] / "Qwen3-0.6B"
    model.mkdir(parents=True)
    (model / "config.json").write_text('{"architectures": ["Qwen3ForCausalLM"]}')
    (model / "tokenizer.json").write_text("{}")
    (model / "model.safetensors").write_bytes(b"\x00" * 64)
    entry = box.get("/api/lokal/ordner").json()["inbox"]["entries"][0]
    assert entry["kind"] == "safetensors" and entry["folder"] and entry["files"] == 3
    box.post("/api/lokal/ordner/uebernehmen", json={"key": entry["key"]})
    assert wait_state(box, "Qwen3-0.6B")["state"] == "fertig"
    assert set(fake.created[-1]["files"]) == {"config.json", "tokenizer.json", "model.safetensors"}


def test_new_files_are_taken_over_by_themselves(box, core, fake, folders):
    import asyncio

    folders["inbox"].mkdir()
    (folders["inbox"] / "eins.gguf").write_bytes(GGUF)
    box_ = ordner.folder(local_ai(core))

    async def tick() -> int:
        started = await box_.tick()
        await asyncio.gather(*box_._tasks.values())
        return started

    assert asyncio.run(tick()) == 1
    assert wait_state(box, "eins.gguf")["state"] == "fertig"
    assert fake.created[-1]["model"] == "eins:latest"
    assert asyncio.run(tick()) == 0, "schon übernommen"
    # off: nothing happens by itself
    box.post("/api/lokal/ordner/auto", json={"on": False})
    (folders["inbox"] / "zwei.gguf").write_bytes(GGUF + b"2")
    assert asyncio.run(tick()) == 0
    assert box.get("/api/lokal/ordner").json()["inbox"]["auto"] is False


def test_unfinished_and_broken_files_wait(box, folders, monkeypatch):
    folders["inbox"].mkdir()
    (folders["inbox"] / "kaputt.gguf").write_bytes(b"\x00" * 64)
    entry = box.get("/api/lokal/ordner").json()["inbox"]["entries"][0]
    assert entry["state"] == "ungueltig"
    assert box.post("/api/lokal/ordner/uebernehmen", json={"key": entry["key"]}).status_code == 400
    monkeypatch.setattr(ordner, "STABLE_SECONDS", 3600.0)
    (folders["inbox"] / "neu.gguf").write_bytes(GGUF)
    copying = next(e for e in box.get("/api/lokal/ordner").json()["inbox"]["entries"] if e["file"] == "neu.gguf")
    assert copying["state"] == "kopiert"
    assert box.post("/api/lokal/ordner/uebernehmen", json={"key": copying["key"]}).status_code == 409


def test_failed_takeover_can_be_retried(box, fake, folders):
    folders["inbox"].mkdir()
    (folders["inbox"] / "x.gguf").write_bytes(GGUF)
    entry = box.get("/api/lokal/ordner").json()["inbox"]["entries"][0]
    original = fake.lines

    async def broken(method, path, body):
        if path == "/api/create":
            return 400, "application/json", json.dumps({"error": "unsupported architecture"}).encode()
        return await original(method, path, body)

    fake.lines = broken
    box.post("/api/lokal/ordner/uebernehmen", json={"key": entry["key"]})
    failed = wait_state(box, "x.gguf")
    assert failed["state"] == "fehler" and "unsupported architecture" in failed["error"]
    fake.lines = original
    box.post("/api/lokal/ordner/vergessen", json={"key": failed["key"]})
    assert box.get("/api/lokal/ordner").json()["inbox"]["entries"][0]["state"] == "neu"


# --- Drag and drop from the browser ----------------------------------------------------------------------------------------
def test_upload_lands_in_the_inbox(box, folders):
    response = box.put("/api/lokal/ordner/datei?name=..%2F..%2Fmein%20modell.gguf", content=GGUF)
    assert response.status_code == 200, response.text
    assert response.json() == {"file": "mein modell.gguf", "size": len(GGUF)}
    assert (folders["inbox"] / "mein modell.gguf").read_bytes() == GGUF
    second = box.put("/api/lokal/ordner/datei?name=mein%20modell.gguf", content=GGUF).json()
    assert second["file"] == "mein modell (2).gguf", "nie überschreiben"
    assert box.put("/api/lokal/ordner/datei?name=virus.exe", content=GGUF).status_code == 400
    bad = box.put("/api/lokal/ordner/datei?name=falsch.gguf", content=b"MZ" + b"\x00" * 100)
    assert bad.status_code == 400 and not (folders["inbox"] / "falsch.gguf").exists()
    assert not list(folders["inbox"].glob("*.part")), "keine halben Dateien liegen lassen"


# --- Ollama itself -------------------------------------------------------------------------------------------------------------
def test_install_ollama_only_in_the_app(box, folders, monkeypatch):
    monkeypatch.setattr(ordner, "_system", lambda: "linux")
    response = box.post("/api/lokal/ordner/ollama", json={"aktion": "installieren"})
    assert response.status_code == 501 and "install.sh" in response.json()["detail"]
    monkeypatch.delenv("AEGIS_OPEN_FOLDERS")
    assert box.post("/api/lokal/ordner/ollama", json={"aktion": "installieren"}).status_code == 409


def test_install_ollama_on_windows_downloads_the_official_setup(box, core, folders, monkeypatch, tmp_path):
    monkeypatch.setattr(ordner, "_system", lambda: "windows")
    monkeypatch.setenv("TEMP", str(tmp_path))
    fetched, ran = [], []
    answered = threading.Event()  # the download waits for the first answer, otherwise a fast machine is already done

    class Response:
        headers = {"Content-Length": "4"}

        def __init__(self):
            self.chunks = [b"MZ\x00\x00"]

        def read(self, _n):
            answered.wait(5)
            return self.chunks.pop() if self.chunks else b""

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(ordner.urllib.request, "urlopen", lambda url, timeout: fetched.append(url) or Response())
    monkeypatch.setattr(ordner.subprocess, "call", lambda args: ran.append(args) or 0)
    monkeypatch.setattr(ordner, "ollama_program", lambda: None)
    assert box.post("/api/lokal/ordner/ollama", json={"aktion": "installieren"}).json()["status"] == "laedt"
    answered.set()
    deadline = time.time() + 5
    while box.get("/api/lokal/ordner").json()["install"]["status"] != "fertig" and time.time() < deadline:
        time.sleep(0.05)
    assert fetched == ["https://ollama.com/download/OllamaSetup.exe"]
    assert ran == [[str(tmp_path / "OllamaSetup.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]]


def test_download_through_ollama_from_the_folder_page(box, fake, folders):
    response = box.post("/api/lokal/download", json={"node": "hier", "model": "llama3.2:3b"})
    assert response.status_code == 200
    deadline = time.time() + 5
    while time.time() < deadline:
        downloads = box.get("/api/lokal/ordner").json()["downloads"]
        if downloads and downloads[0]["status"] == "fertig":
            break
        time.sleep(0.05)
    assert "llama3.2:3b" in fake.models


# --- The two pages --------------------------------------------------------------------------------------------------------------
def test_pages_are_in_the_lab_menu_and_routed():
    from aegis import navigation

    entries = {e.id: e for e in navigation.CATALOG}
    assert entries["hardware-check"].href == "#/lokal/hardware" and entries["modellordner"].href == "#/lokal/ordner"
    app = (WEB / "js" / "app.js").read_text()
    assert "parts[1] === 'hardware'" in app and "renderHardwareCheck(main)" in app
    assert "parts[1] === 'ordner'" in app and "renderModellordner(main)" in app
    labor = (WEB / "js" / "views" / "labor.js").read_text()
    assert "'#/lokal/hardware'" in labor and "'#/lokal/ordner'" in labor
    for css in ("glas.css", "native.css"):
        text = (WEB / "css" / css).read_text()
        assert 'data-nav="hardware-check"' in text and 'data-nav="modellordner"' in text


def test_hardware_check_uses_scan_fit_and_ollama_download():
    js = (WEB / "js" / "views" / "lokal-hardware.js").read_text()
    catalog = json.loads((WEB / "i18n" / "de.json").read_text(encoding="utf-8"))
    # Since L3g the texts come from the catalog: the key in the code, the German wording in de.json
    for needed in ("post('/lokal/scan')", "get('/lokal?frisch=1')", "post('/lokal/download'", "lokalhw.ueberOllamaLaden",
                   "lokalhw.woerterS", "class: 'back'"):
        assert needed in js, needed
    assert catalog["lokalhw.ueberOllamaLaden"] == "Über Ollama laden" and "Wörter/s" in catalog["lokalhw.woerterS"]
    folder_js = (WEB / "js" / "views" / "lokal-ordner.js").read_text()
    for needed in ("/lokal/ordner/oeffnen", "/lokal/ordner/uebernehmen", "/lokal/ordner/datei", "/lokal/ordner/ollama",
                   "lokalordner.imExplorerOeffnen", "onLongPress(row", "post('/lokal/download'"):
        assert needed in folder_js, needed
    assert catalog["lokalordner.imExplorerOeffnen"] == "Im Explorer öffnen"


def test_windows_installer_downloads_and_starts_ollama():
    iss = (ROOT / "desktop" / "windows" / "aegis-windows.iss").read_text(encoding="utf-8-sig")
    task = next(line for line in iss.splitlines() if line.startswith('Name: "ollama"'))
    assert "unchecked" not in task, "Ollama ist vorausgewählt"
    assert "https://ollama.com/download/OllamaSetup.exe" in iss and "/VERYSILENT" in iss
    assert "StartOllama;" in iss and "ollama app.exe" in iss
    assert "Labor → Modellordner" in iss
