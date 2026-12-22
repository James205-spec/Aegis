"""Wissensdatenbanken: Upload, Extraktion, OCR, Vektorisierung, Suche, Quellen."""
from __future__ import annotations

import io
import json

import httpx

from aegis.rag.extract import chunk_pages, extract, html_to_text

from .conftest import EMPLOYEE, HANDBOOK_PAGES, MANAGER, login_as, make_kb, make_pdf, make_scanned_pdf, make_user, wait_indexed


def test_admin_creates_database_and_uploads_pdf(admin):
    kb_id = make_kb(admin)
    kbs = admin.get("/api/kb").json()
    assert kbs[0]["name"] == "Handbuch" and kbs[0]["documents"] == 1 and kbs[0]["chunks"] >= 3
    doc = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
    assert doc["status"] == "indexiert" and doc["pages"] == 3 and doc["paged"] == 1 and doc["ocr"] == 0
    assert admin.post("/api/kb", json={"name": "handbuch"}).status_code == 422  # Name schon vergeben


def test_search_returns_passage_with_page_and_source_link(admin):
    kb_id = make_kb(admin)
    result = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Wie viele Tage Urlaub habe ich?"}).json()
    top = result["hits"][0]
    assert "30 Tage Urlaub" in top["text"]
    assert top["page"] == 2 and top["title"] == "Mitarbeiterhandbuch.pdf"
    assert top["url"] == f"/#/quelle/{kb_id}/{top['doc_id']}?seite=2&abschnitt={top['chunk_id']}"
    assert top["score"] > 0.1

    travel = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Verpflegungspauschale Dienstreise"}).json()
    assert travel["hits"][0]["page"] == 3


def test_source_view_and_original_file(admin):
    kb_id = make_kb(admin)
    doc = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
    detail = admin.get(f"/api/kb/{kb_id}/documents/{doc['id']}", params={"page": 2}).json()
    assert detail["document"]["filename"] == "Mitarbeiterhandbuch.pdf"
    assert all(c["page"] == 2 for c in detail["chunks"]) and "Urlaub" in detail["chunks"][0]["text"]
    original = admin.get(detail["file_url"])
    assert original.status_code == 200
    assert original.headers["content-type"] == "application/pdf"
    assert original.content.startswith(b"%PDF-")
    assert original.headers["content-disposition"].startswith("inline")


def test_many_formats_are_supported(admin):
    from docx import Document
    from openpyxl import Workbook

    word = io.BytesIO()
    doc = Document()
    doc.add_heading("Datenschutzrichtlinie", 1)
    doc.add_paragraph("Kundendaten dürfen nur auf verschlüsselten Laufwerken gespeichert werden.")
    doc.save(word)
    excel = io.BytesIO()
    book = Workbook()
    book.active.append(["Artikel", "Preis"])
    book.active.append(["Bürostuhl Ergo", 349])
    book.save(excel)
    kb_id = make_kb(admin, "Mix", files={
        "Datenschutz.docx": word.getvalue(),
        "Preisliste.xlsx": excel.getvalue(),
        "Notiz.md": "# Parkplätze\n\nBesucherparkplätze befinden sich hinter Gebäude C.".encode(),
        "Lieferanten.csv": "Name;Ort\nHolz Meier;Bremen\n".encode("cp1252"),
        "Seite.html": b"<html><body><script>x()</script><h1>Kantine</h1><p>Mittagessen ab 11:30 Uhr.</p></body></html>",
    })
    docs = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"]
    assert {d["status"] for d in docs} == {"indexiert"}
    for query, expected in [("verschlüsselte Laufwerke Kundendaten", "Datenschutz.docx"),
                            ("Bürostuhl Preis", "Preisliste.xlsx"), ("Besucherparkplätze", "Notiz.md"),
                            ("Holz Meier Bremen", "Lieferanten.csv"), ("Mittagessen Kantine", "Seite.html")]:
        hits = admin.post(f"/api/kb/{kb_id}/search", json={"query": query}).json()["hits"]
        assert hits and hits[0]["title"] == expected, query


def test_upload_rejects_unsupported_duplicate_and_empty_files(admin):
    kb_id = make_kb(admin, files={})
    pdf = make_pdf(HANDBOOK_PAGES)
    first = admin.post(f"/api/kb/{kb_id}/documents", files=[("files", ("a.pdf", pdf))]).json()["results"][0]
    assert first["ok"]
    results = admin.post(f"/api/kb/{kb_id}/documents", files=[
        ("files", ("kopie.pdf", pdf)), ("files", ("virus.exe", b"MZ")), ("files", ("leer.txt", b"")),
    ]).json()["results"]
    assert [r["ok"] for r in results] == [False, False, False]
    assert "bereits vorhanden" in results[0]["error"]
    wait_indexed(admin, kb_id)


def test_broken_pdf_is_reported_as_error(admin):
    kb_id = make_kb(admin, files={})
    admin.post(f"/api/kb/{kb_id}/documents", files=[("files", ("kaputt.pdf", b"%PDF-1.4 das ist kein pdf"))])
    doc = wait_indexed(admin, kb_id)[0]
    assert doc["status"] == "fehler" and doc["error"]


def test_scanned_pdf_without_ocr_explains_what_is_missing(admin):
    kb_id = make_kb(admin, files={})
    admin.post(f"/api/kb/{kb_id}/documents", files=[("files", ("scan.pdf", make_scanned_pdf()))])
    doc = wait_indexed(admin, kb_id)[0]
    assert doc["status"] == "fehler"
    assert "Mistral-API-Key" in doc["error"] or "OCR" in doc["error"]


def test_scanned_pdf_uses_mistral_ocr_and_embeddings(admin, core):
    """Scan → Mistral OCR → mistral-embed → durchsuchbar. Die Mistral-API ist hier nachgestellt."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request.url.path, request.headers.get("authorization"), body))
        if request.url.path == "/v1/ocr":
            return httpx.Response(200, json={"pages": [
                {"index": 0, "markdown": "# Mietvertrag\n\nDie monatliche Kaltmiete beträgt 2.400 Euro."},
                {"index": 1, "markdown": "Die Kündigungsfrist beträgt sechs Monate zum Quartalsende."},
            ]})
        if request.url.path == "/v1/embeddings":
            vectors = [[1.0, 0.0, 0.0] if "Kaltmiete" in text or "Miete" in text else [0.0, 1.0, 0.0]
                       for text in body["input"]]
            return httpx.Response(200, json={"data": [{"index": i, "embedding": v} for i, v in enumerate(vectors)]})
        return httpx.Response(404)

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "test-key", "embed_provider": "mistral",
                                     "embed_model": "mistral-embed"})
    kb_id = make_kb(admin, "Verträge", files={"scan.pdf": make_scanned_pdf()})
    doc = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
    assert doc["status"] == "indexiert" and doc["ocr"] == 1 and doc["pages"] == 2

    ocr_call = next(c for c in calls if c[0] == "/v1/ocr")
    assert ocr_call[1] == "Bearer test-key"
    assert ocr_call[2]["model"] == "mistral-ocr-latest"
    assert ocr_call[2]["document"]["document_url"].startswith("data:application/pdf;base64,")
    assert next(c for c in calls if c[0] == "/v1/embeddings")[2]["model"] == "mistral-embed"

    hits = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Wie hoch ist die Miete?"}).json()["hits"]
    assert hits[0]["page"] == 1 and "Kaltmiete" in hits[0]["text"] and hits[0]["score"] > 0.9


def test_search_falls_back_to_keywords_when_embedding_api_fails(admin, core):
    state = {"fail": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["fail"]:
            return httpx.Response(401, json={"message": "Unauthorized"})
        body = json.loads(request.content)
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.5, 0.5]}
                                                  for i, _ in enumerate(body["input"])]})

    core.http_transport = httpx.MockTransport(handler)
    admin.put("/api/settings", json={"mistral_api_key": "k", "embed_provider": "mistral",
                                     "embed_model": "mistral-embed"})
    kb_id = make_kb(admin)
    state["fail"] = True
    result = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Verpflegungspauschale"}).json()
    assert result["hits"][0]["page"] == 3 and result["hits"][0]["keyword"] is True
    assert result["notes"] and "Stichwörtern" in result["notes"][0]


def test_role_restrictions_on_knowledge_bases(admin):
    open_kb = make_kb(admin, "Allgemein")
    lead_kb = make_kb(admin, "Führung", roles=["manager"],
                      files={"gehalt.txt": "Die Gehaltsbänder der Stufe 3 liegen bei 60000 Euro.".encode()})
    make_user(admin, EMPLOYEE)
    make_user(admin, MANAGER, "manager")
    employee, manager = login_as(admin.app, EMPLOYEE), login_as(admin.app, MANAGER)

    assert [kb["name"] for kb in employee.get("/api/kb").json()] == ["Allgemein"]
    assert {kb["name"] for kb in manager.get("/api/kb").json()} == {"Allgemein", "Führung"}
    assert employee.get(f"/api/kb/{lead_kb}/documents").status_code == 404
    assert employee.post(f"/api/kb/{lead_kb}/search", json={"query": "Gehalt"}).status_code == 404
    assert employee.get(f"/api/kb/{lead_kb}/documents/1/file").status_code == 404
    assert manager.post(f"/api/kb/{lead_kb}/search", json={"query": "Gehaltsbänder"}).json()["hits"]
    # Nur Administratoren dürfen hochladen und löschen
    assert manager.post(f"/api/kb/{open_kb}/documents", files=[("files", ("x.txt", b"abc"))]).status_code == 403
    assert manager.delete(f"/api/kb/{open_kb}").status_code == 403
    assert TestClientAnon(admin).get(f"/api/kb/{open_kb}/documents/1/file").status_code == 401


def TestClientAnon(admin):
    from fastapi.testclient import TestClient
    return TestClient(admin.app)


def test_delete_document_and_database(admin, config):
    kb_id = make_kb(admin)
    doc = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
    assert admin.delete(f"/api/kb/{kb_id}/documents/{doc['id']}").status_code == 200
    assert admin.post(f"/api/kb/{kb_id}/search", json={"query": "Urlaub"}).json()["hits"] == []
    assert admin.delete(f"/api/kb/{kb_id}").status_code == 200
    assert not (config.data_dir / "kb" / f"{kb_id}.db").exists()
    assert admin.get("/api/kb").json() == []


def test_reindex_switches_embedding_model(admin, core):
    kb_id = make_kb(admin)
    assert core.kb.get(kb_id)["embed_provider"] == "lokal"
    assert admin.post(f"/api/kb/{kb_id}/reindex").json()["documents"] == 1
    assert wait_indexed(admin, kb_id)[0]["status"] == "indexiert"


def test_chunks_never_cross_pages_and_overlap():
    long_page = " ".join(f"Satz Nummer {i} erklärt einen wichtigen Punkt." for i in range(120))
    chunks = chunk_pages(["Kurze erste Seite.", "", long_page])
    assert chunks[0] == (1, 0, "Kurze erste Seite.")
    assert {c[0] for c in chunks} == {1, 3}  # leere Seite erzeugt keinen Abschnitt
    page3 = [c for c in chunks if c[0] == 3]
    assert len(page3) > 3 and all(len(c[2]) <= 1400 for c in page3)
    assert [c[1] for c in page3] == list(range(len(page3)))
    tail = page3[0][2][-60:]
    assert tail.split(" ", 1)[1] in page3[1][2]  # Überlappung


def test_extract_helpers():
    assert html_to_text("<p>Hallo <b>Welt</b></p><script>alert(1)</script>") == "Hallo Welt"
    pdf = extract("x.pdf", make_pdf(["Seite eins mit genug Text für die Erkennung als Textseite.",
                                     "Seite zwei mit ebenfalls ausreichend viel Text darauf."]))
    assert pdf.paged and len(pdf.pages) == 2 and not pdf.needs_ocr
    assert extract("scan.pdf", make_scanned_pdf()).needs_ocr
    assert extract("bild.png", b"\x89PNG").needs_ocr
