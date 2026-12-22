"""Guided first start (aegis/einrichtung.py): the setup code guards the first account, and one choice sets everything up."""
from __future__ import annotations

import time

import httpx
import pytest
from fastapi.testclient import TestClient

from aegis import einrichtung
from aegis.app import create_app
from aegis.config import Config
from tests.conftest import ADMIN, EMPLOYEE, login_as, make_user

GB = 1024**3


@pytest.fixture(autouse=True)
def _fresh_lock():
    einrichtung._wrong.clear()
    yield
    einrichtung._wrong.clear()


@pytest.fixture
def guarded(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, background=False, setup_code="ABCD-EFGH-JKLM"))) as client:
        yield client


class World:
    """Mistral, OpenAI, Anthropic and Ollama as far as the guide needs them."""

    def __init__(self):
        self.good = {"good-key"}
        self.down = False
        self.ollama = ""       # address that answers
        self.models: list[str] = []
        self.gate = False      # a download waits until this is True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url, path = f"{request.url.scheme}://{request.url.netloc.decode()}", request.url.path
        if request.url.port == 11434:
            if url != self.ollama:
                raise httpx.ConnectError("refused", request=request)
            if path == "/api/version":
                return httpx.Response(200, json={"version": "0.12.0"})
            if path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": m, "size": 5 * GB, "details": {}, "digest": m} for m in self.models]})
            if path == "/api/ps":
                return httpx.Response(200, json={"models": []})
            if path == "/api/pull":
                self.models.append("qwen3:8b")
                return httpx.Response(200, text='{"status":"pulling","completed":5,"total":10}\n{"status":"success"}\n')
            return httpx.Response(200, json={})
        if self.down:
            raise httpx.ConnectError("no network", request=request)
        key = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ")
        if key not in self.good:
            return httpx.Response(401, json={"message": "Unauthorized"})
        return httpx.Response(200, json={"data": [{"id": "ministral-14b-2512"}, {"id": "gpt-5"}, {"id": "claude-sonnet-5-5"}]})


@pytest.fixture
def world(core):
    world = World()
    core.http_transport = httpx.MockTransport(world)
    return world


# --- The first account --------------------------------------------------------------------------------------------------
def test_without_a_code_nothing_changes(client):
    assert client.get("/api/auth/status").json()["setup_code"] is False
    assert client.post("/api/auth/setup", json=ADMIN).status_code == 200


def test_the_first_account_needs_the_code(guarded):
    status = guarded.get("/api/auth/status").json()
    assert status["setup_required"] and status["setup_code"] is True
    assert "ABCD" not in guarded.get("/api/auth/status").text
    assert guarded.post("/api/auth/setup", json=ADMIN).status_code == 403
    assert guarded.post("/api/auth/setup", json={**ADMIN, "code": "ABCD-EFGH-JKLX"}).status_code == 403
    assert guarded.post("/api/auth/setup", json={**ADMIN, "code": " abcdefgh jklm "}).status_code == 200  # as people type it
    assert guarded.get("/api/auth/status").json()["setup_code"] is False


def test_guessing_the_code_locks_the_door(guarded):
    for _ in range(einrichtung.MAX_WRONG):
        assert guarded.post("/api/auth/setup", json={**ADMIN, "code": "XXXX"}).status_code == 403
    assert guarded.post("/api/auth/setup", json={**ADMIN, "code": "ABCD-EFGH-JKLM"}).status_code == 429
    einrichtung._wrong[:] = [time.time() - einrichtung.LOCK_SECONDS - 1] * einrichtung.MAX_WRONG
    assert guarded.post("/api/auth/setup", json={**ADMIN, "code": "ABCD-EFGH-JKLM"}).status_code == 200


# --- Choosing an AI -----------------------------------------------------------------------------------------------------
def test_only_administrators(admin):
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/einrichtung").status_code == 403
    assert employee.post("/api/einrichtung/ki", json={"art": "demo"}).status_code == 403


def test_a_fresh_installation_has_no_ai_yet(admin, core, world):
    core.set("llm_provider", "mistral")  # the test fixture starts in demo mode, a real installation doesn't
    data = admin.get("/api/einrichtung").json()
    assert data["offen"] and data["ki"]["art"] == "" and data["firma"] == ""
    assert [p["id"] for p in data["anbieter"]] == ["mistral", "openai", "anthropic"]
    assert data["lokal"]["ollama"] is False


@pytest.mark.parametrize(("provider", "expected"), [
    ("mistral", {"llm_model": "ministral-14b-2512", "embed_provider": "mistral", "tts_provider": "mistral"}),
    ("openai", {"llm_model": "gpt-5", "embed_provider": "openai", "embed_model": "text-embedding-3-small", "stt_provider": "openai"}),
    ("anthropic", {"llm_model": "claude-sonnet-5-5", "embed_provider": "lokal", "stt_provider": "aus", "tts_provider": "aus"}),
])
def test_a_key_sets_up_everything_that_belongs_to_the_provider(admin, core, world, provider, expected):
    answer = admin.post("/api/einrichtung/ki", json={"art": "schluessel", "anbieter": provider, "schluessel": " good-key "})
    assert answer.status_code == 200, answer.text
    assert answer.json()["ki"]["art"] == "schluessel" and answer.json()["hinweis"] == ""
    assert "good-key" not in answer.text
    assert core.get("llm_provider") == provider and core.get(f"{provider}_api_key") == "good-key"
    assert {key: core.get(key) for key in expected} == expected


def test_a_wrong_key_changes_nothing(admin, core, world):
    admin.post("/api/einrichtung/ki", json={"art": "schluessel", "anbieter": "mistral", "schluessel": "good-key"})
    answer = admin.post("/api/einrichtung/ki", json={"art": "schluessel", "anbieter": "mistral", "schluessel": "bad-key"})
    assert answer.status_code == 422 and "bad-key" not in answer.text
    assert core.get("mistral_api_key") == "good-key"
    assert admin.post("/api/einrichtung/ki", json={"art": "schluessel", "anbieter": "openai", "schluessel": "bad-key"}).status_code == 422
    assert core.get("openai_api_key") == "" and core.get("llm_provider") == "mistral"
    assert admin.post("/api/einrichtung/ki", json={"art": "schluessel", "anbieter": "anthropic"}).status_code == 422


def test_an_unreachable_service_keeps_the_key_and_says_so(admin, core, world):
    world.down = True
    answer = admin.post("/api/einrichtung/ki", json={"art": "schluessel", "anbieter": "mistral", "schluessel": "good-key"})
    assert answer.status_code == 200 and answer.json()["hinweis"]
    assert core.get("mistral_api_key") == "good-key"


def test_demo_mode_works_without_any_network(admin, core, world):
    world.down = True
    assert admin.post("/api/einrichtung/ki", json={"art": "demo"}).json()["ki"]["art"] == "demo"
    assert (core.get("llm_provider"), core.get("embed_provider"), core.get("embed_model")) == ("demo", "lokal", "hash-384")


def test_an_installed_local_model_is_used_at_once(admin, core, world):
    world.ollama, world.models = "http://127.0.0.1:11434", ["qwen3:8b", "qwen3-embedding:0.6b"]
    data = admin.get("/api/einrichtung").json()
    assert data["lokal"]["ollama"] and data["lokal"]["installiert"] == ["qwen3:8b"]  # the embedding model can't chat
    data = admin.post("/api/einrichtung/ki", json={"art": "lokal", "modell": "qwen3:8b"}).json()
    assert data["ki"] == {"art": "lokal", "name": "qwen3:8b"}
    assert core.get("embed_provider") == "lokal" and core.get("tts_provider") == "aus"  # no cloud without a key


def test_a_model_is_downloaded_and_then_used_by_itself(admin, core, world):
    world.ollama = "http://127.0.0.1:11434"
    assert admin.post("/api/einrichtung/ki", json={"art": "lokal", "modell": "does-not-exist:1b"}).status_code == 422
    assert admin.post("/api/einrichtung/ki", json={"art": "lokal", "modell": "qwen3:8b"}).status_code == 200
    for _ in range(50):
        if core.get("ai_mode") == "lokal":
            break
        time.sleep(0.1)
        admin.get("/api/health")
    assert core.get("ai_mode") == "lokal" and core.get("local_model") == "qwen3:8b"
    assert admin.get("/api/einrichtung").json()["ki"]["art"] == "lokal"


def test_a_later_choice_beats_the_running_download(admin, core, world):
    world.ollama = "http://127.0.0.1:11434"
    admin.post("/api/einrichtung/ki", json={"art": "lokal", "modell": "qwen3:8b"})
    admin.post("/api/einrichtung/ki", json={"art": "demo"})
    time.sleep(1.5)
    assert admin.get("/api/einrichtung").json()["ki"]["art"] == "demo" and core.get("ai_mode") == "standard"


def test_ollama_next_to_the_container_is_found(admin, core, world, monkeypatch):
    world.ollama = "http://host.docker.internal:11434"
    assert admin.get("/api/einrichtung").json()["lokal"]["ollama"] is False  # only asked for inside a container
    assert core.get("ollama_url") == "http://127.0.0.1:11434"
    monkeypatch.setattr(einrichtung, "in_container", lambda: True)
    assert admin.get("/api/einrichtung").json()["lokal"]["ollama"] is True
    assert core.get("ollama_url") == "http://host.docker.internal:11434"


def test_health_page_reminds_until_the_guide_is_finished(admin, world):
    def open_setup() -> bool:
        return any(p["key"] == "einrichtung" for p in admin.get("/api/zustand").json()["hier"]["punkte"])

    assert open_setup()
    assert admin.post("/api/einrichtung/fertig").status_code == 200
    assert not open_setup() and admin.get("/api/einrichtung").json()["offen"] is False
