"""Gemeinsame Test-Hilfen. Jeder Test bekommt ein eigenes, leeres Datenverzeichnis."""
from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

import httpx
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from aegis import security
from aegis.agent.skills import seed_skills
from aegis.app import create_app
from aegis.config import Config
from aegis.core import Core
from aegis.radar.service import RadarService
from aegis.rag.store import KnowledgeStore
from aegis.telegram import TelegramBot

# Finished trainings become GGUF files with llama.cpp – in tests with stand-ins that write small files
os.environ.setdefault("AEGIS_LLAMA_CPP", str(Path(__file__).resolve().parents[1] / "e2e" / "fake_llama_cpp"))

# The winter look and the Christmas page come in December by themselves: the tests see the same app all year round
os.environ.setdefault("AEGIS_WINTER", "aus")

ADMIN = {"name": "Ada Admin", "email": "admin@firma.de", "password": "Sehr-Geheim-2026"}
EMPLOYEE = {"name": "Max Mitarbeiter", "email": "max@firma.de", "password": "Auch-Geheim-2026"}
MANAGER = {"name": "Lea Leitung", "email": "lea@firma.de", "password": "Team-Geheim-2026"}

HANDBOOK_PAGES = [
    "Mitarbeiterhandbuch der Nordlicht GmbH\n\nDieses Handbuch regelt die Zusammenarbeit im Unternehmen. "
    "Die Kernarbeitszeit liegt zwischen 10 und 15 Uhr. Gleitzeit ist von 7 bis 20 Uhr möglich.",
    "Urlaub und Abwesenheit\n\nAlle Mitarbeitenden haben Anspruch auf 30 Tage Urlaub pro Kalenderjahr. "
    "Urlaubsanträge müssen mindestens zwei Wochen vorher bei der Teamleitung eingereicht werden. "
    "Resturlaub verfällt am 31. März des Folgejahres.",
    "Reisekosten\n\nDienstreisen werden vorab genehmigt. Die Verpflegungspauschale beträgt 28 Euro pro Tag. "
    "Bahnfahrten erfolgen in der zweiten Klasse. Belege sind innerhalb von vier Wochen einzureichen.",
]


def make_pdf(pages: list[str]) -> bytes:
    """Erzeugt ein mehrseitiges Text-PDF."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for page in pages:
        text = pdf.beginText(50, 780)
        for paragraph in page.split("\n"):
            words, line = paragraph.split(" "), ""
            for word in words:
                if len(line) + len(word) > 85:
                    text.textLine(line)
                    line = word
                else:
                    line = f"{line} {word}".strip()
            text.textLine(line)
        pdf.drawText(text)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def make_scanned_pdf() -> bytes:
    """PDF ohne Textebene (nur eine Linie) – wie ein Scan."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.line(50, 700, 400, 700)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


@pytest.fixture(autouse=True, scope="session")
def _quick_password_hashes():
    """Still Argon2id, but with the smallest cost: nearly every test creates accounts and signs in, and the real cost
    made up a quarter of the whole run. tests/test_security.py checks that the app itself uses the full cost."""
    real = security._hasher, security._DUMMY_HASH
    security._hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    security._DUMMY_HASH = security._hasher.hash("aegis-dummy-password")
    yield real[0]
    security._hasher, security._DUMMY_HASH = real


@pytest.fixture
def config(tmp_path, monkeypatch):
    for name in ("AEGIS_MASTER_KEY", "AEGIS_MASTER_KEY_FILE", "CREDENTIALS_DIRECTORY", "AEGIS_ADMIN_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    return Config(data_dir=tmp_path / "data", background=False, demo_delay=0.0)


@pytest.fixture
def client(config):
    with TestClient(create_app(config)) as test_client:
        yield test_client


@pytest.fixture
def core(client) -> Core:
    return client.app.state.core


@pytest.fixture
def admin(client):
    """Client mit eingerichtetem und angemeldetem Administrator, lokale Embeddings, Demo-Anbieter."""
    response = client.post("/api/auth/setup", json=ADMIN)
    assert response.status_code == 200, response.text
    response = client.put("/api/settings", json={"embed_provider": "lokal", "embed_model": "hash-384",
                                                 "llm_provider": "demo"})
    assert response.status_code == 200, response.text
    return client


def make_user(admin_client: TestClient, data: dict, role: str = "mitarbeiter") -> dict:
    response = admin_client.post("/api/users", json={**data, "role": role})
    assert response.status_code == 200, response.text
    return response.json()


def login_as(app, data: dict) -> TestClient:
    """Eigener Client (eigene Cookies) für einen weiteren Nutzer derselben App."""
    other = TestClient(app)
    response = other.post("/api/auth/login", json={"email": data["email"], "password": data["password"]})
    assert response.status_code == 200, response.text
    return other


def wait_indexed(client: TestClient, kb_id: str, timeout: float = 15.0) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        docs = client.get(f"/api/kb/{kb_id}/documents").json()["documents"]
        if docs and all(d["status"] in ("indexiert", "fehler") for d in docs):
            return docs
        time.sleep(0.05)
    raise AssertionError("Indexierung wurde nicht rechtzeitig fertig.")


def make_kb(admin_client: TestClient, name: str = "Handbuch", roles: list[str] | None = None,
            files: dict[str, bytes] | None = None) -> str:
    body = {"name": name, "description": "Regeln und Richtlinien"}
    if roles is not None:
        body["roles"] = roles
    response = admin_client.post("/api/kb", json=body)
    assert response.status_code == 200, response.text
    kb_id = response.json()["id"]
    if files is None:
        files = {"Mitarbeiterhandbuch.pdf": make_pdf(HANDBOOK_PAGES)}
    if files:
        upload = admin_client.post(f"/api/kb/{kb_id}/documents",
                                   files=[("files", (name_, data)) for name_, data in files.items()])
        assert upload.status_code == 200, upload.text
        assert all(r["ok"] for r in upload.json()["results"]), upload.text
        wait_indexed(admin_client, kb_id)
    return kb_id


def sse_events(response) -> list[dict]:
    events = []
    for line in response.text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


def ask(client: TestClient, text: str, **extra) -> tuple[dict, list[dict]]:
    """Stellt eine Frage in einer neuen Unterhaltung. Liefert (Antwortnachricht, alle Ereignisse)."""
    conv = extra.pop("conversation", None) or client.post("/api/conversations").json()["id"]
    response = client.post(f"/api/conversations/{conv}/messages", json={"text": text, **extra})
    assert response.status_code == 200, response.text
    events = sse_events(response)
    final = next(e for e in events if e["type"] in ("done", "error"))
    return final["message"], events


def standalone_core(config: Config, transport: httpx.AsyncBaseTransport | None = None) -> Core:
    """Kern ohne HTTP-Schicht – für Tests, die direkt asynchrone Funktionen aufrufen."""
    core = Core(config)
    core.kb = KnowledgeStore(core)
    core.telegram = TelegramBot(core)
    core.radar = RadarService(core)
    core.radar.seed()
    core.http_transport = transport
    seed_skills(core)
    return core
