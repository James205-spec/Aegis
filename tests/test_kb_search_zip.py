"""Wissensdatenbank: ZIP- und Text-Upload, Suche über alle Datenbanken mit Filtern, Suche im Dokument."""
from __future__ import annotations

import asyncio
import io
import zipfile

import pytest

from aegis.rag import archive

from .conftest import EMPLOYEE, HANDBOOK_PAGES, login_as, make_kb, make_pdf, make_user, wait_indexed
from .test_telegram import env, link, update  # noqa: F401 – Fixture für die Telegram-Tests


def make_zip(files: dict[str, bytes], compression=zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buffer.getvalue()


HANDBUCH_ZIP = {
    "Handbuch/Urlaub.txt": "Alle Mitarbeitenden haben Anspruch auf 30 Tage Urlaub pro Kalenderjahr.".encode(),
    "Handbuch/IT/Passwoerter.md": "# Passwörter\n\nPasswörter müssen mindestens 14 Zeichen lang sein.".encode(),
    "Handbuch/Reisekosten.pdf": make_pdf(["Die Verpflegungspauschale beträgt 28 Euro pro Tag."]),
    "Handbuch/programm.exe": b"MZ\x90\x00",
    "Handbuch/leer.txt": b"",
    "__MACOSX/Handbuch/._Urlaub.txt": b"\x00\x05\x16\x07",
    "Handbuch/.DS_Store": b"\x00\x00\x00\x01Bud1",
    "../../etc/geheim.txt": "Die Kantine öffnet um 11:30 Uhr.".encode(),
    "Anhang.zip": make_zip({"Telefonliste.csv": "Name;Durchwahl\nEmpfang;100\nIT-Hotline;555\n".encode()}),
}


def upload(client, kb_id: str, name: str, data: bytes) -> list[dict]:
    response = client.post(f"/api/kb/{kb_id}/documents", files=[("files", (name, data))])
    assert response.status_code == 200, response.text
    return response.json()["results"]


# --- ZIP und Text --------------------------------------------------------------
def test_zip_is_unpacked_and_every_readable_file_becomes_a_document(admin):
    kb_id = make_kb(admin, files={})
    results = upload(admin, kb_id, "Handbuch.zip", make_zip(HANDBUCH_ZIP))
    added = sorted(r["filename"] for r in results if r["ok"])
    assert added == [
        "Handbuch.zip/Anhang.zip/Telefonliste.csv",
        "Handbuch.zip/Handbuch/IT/Passwoerter.md",
        "Handbuch.zip/Handbuch/Reisekosten.pdf",
        "Handbuch.zip/Handbuch/Urlaub.txt",
        "Handbuch.zip/etc/geheim.txt",  # „../“ wird entfernt – es wird ohnehin nichts auf die Platte geschrieben
    ]
    skipped = {r["filename"]: r["error"] for r in results if not r["ok"]}
    assert skipped == {"Handbuch.zip/Handbuch/programm.exe": "Dateityp wird nicht unterstützt.",
                       "Handbuch.zip/Handbuch/leer.txt": "Die Datei ist leer."}
    assert all(r["archive"] == "Handbuch.zip" for r in results)

    docs = wait_indexed(admin, kb_id)
    assert {d["status"] for d in docs} == {"indexiert"}
    pdf = next(d for d in docs if d["filename"].endswith(".pdf"))
    assert pdf["mime"] == "application/pdf" and pdf["paged"] == 1
    hits = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Durchwahl IT-Hotline"}).json()["hits"]
    assert hits[0]["title"] == "Handbuch.zip/Anhang.zip/Telefonliste.csv" and hits[0]["archive"] == "Handbuch.zip"
    audit = admin.get("/api/audit").json()
    assert any(e["action"] == "archive_uploaded" and "5 Dateien" in e["detail"] for e in audit)


def test_plain_txt_upload_is_indexed_and_searchable(admin):
    kb_id = make_kb(admin, files={"Notiz.txt": "Der Schlüssel für den Serverraum liegt beim Empfang.".encode("cp1252")})
    doc = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
    assert doc["filename"] == "Notiz.txt" and doc["mime"] == "text/plain" and doc["status"] == "indexiert"
    hit = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Schlüssel Serverraum"}).json()["hits"][0]
    assert "liegt beim Empfang" in hit["text"] and hit["type"] == "text"


def test_broken_empty_and_useless_archives_are_reported(admin):
    kb_id = make_kb(admin, files={})
    assert upload(admin, kb_id, "kaputt.zip", b"PK\x03\x04 kein zip")[0]["error"] == \
        "Das ZIP-Archiv ist beschädigt oder kein gültiges ZIP."
    useless = upload(admin, kb_id, "bilder.zip", make_zip({"a.exe": b"MZ", "b.dll": b"MZ"}))
    assert useless[0] == {"filename": "bilder.zip", "ok": False, "archive": "bilder.zip",
                          "error": "Im Archiv wurde keine unterstützte Datei gefunden."}
    assert len(useless) == 3
    assert admin.get(f"/api/kb/{kb_id}/documents").json()["documents"] == []


def test_zip_bomb_and_size_limits(admin, core):
    kb_id = make_kb(admin, files={})
    bomb = make_zip({"nullen.txt": b"0" * (30 * 1024 * 1024), "ok.txt": b"Normale Notiz"})
    assert len(bomb) < 200_000
    results = upload(admin, kb_id, "bombe.zip", bomb)
    assert {r["filename"]: r["ok"] for r in results} == {"bombe.zip/ok.txt": True, "bombe.zip/nullen.txt": False}
    assert "ZIP-Bombe" in next(r["error"] for r in results if not r["ok"])

    core.config.max_unzip_mb = 1
    big = make_zip({f"teil{i}.txt": f"Teil {i} ".encode() * 60_000 for i in range(3)}, zipfile.ZIP_STORED)
    assert "größer als 1 MB" in upload(admin, kb_id, "gross.zip", big)[0]["error"]
    wait_indexed(admin, kb_id)


def test_nested_zip_only_one_level_and_duplicates(admin):
    kb_id = make_kb(admin, files={"Urlaub.txt": HANDBUCH_ZIP["Handbuch/Urlaub.txt"]})
    deep = make_zip({"ebene1.zip": make_zip({"ebene2.zip": make_zip({"tief.txt": b"Ganz unten"})}),
                     "Kopie.txt": HANDBUCH_ZIP["Handbuch/Urlaub.txt"]})
    results = upload(admin, kb_id, "tief.zip", deep)
    errors = {r["filename"]: r["error"] for r in results}
    assert errors["tief.zip/ebene1.zip/ebene2.zip"] == "Zu tief verschachteltes ZIP-Archiv."
    assert "bereits vorhanden" in errors["tief.zip/Kopie.txt"]
    assert not any(r["ok"] for r in results)


def _raw_zip(entries: dict[str, bytes], flags: dict[str, int], renames: dict[bytes, bytes]) -> bytes:
    """ZIP mit nachträglich gesetzten Kennzeichen und Rohbyte-Namen (wie von Windows oder älteren Macs)."""
    raw = bytearray(make_zip(entries, zipfile.ZIP_STORED))
    for signature, flag_at, name_len_at, name_at in ((b"PK\x03\x04", 6, 26, 30), (b"PK\x01\x02", 8, 28, 46)):
        pos = raw.find(signature)
        while pos != -1:
            length = int.from_bytes(raw[pos + name_len_at:pos + name_len_at + 2], "little")
            name = bytes(raw[pos + name_at:pos + name_at + length])
            raw[pos + flag_at] |= flags.get(name.decode(), 0)
            if name in renames:
                raw[pos + name_at:pos + name_at + length] = renames[name]
            pos = raw.find(signature, pos + 4)
    return bytes(raw)


def test_unpack_reads_windows_and_mac_names_and_skips_encrypted_entries():
    data = _raw_zip({"Bericht_PrXfung.txt": b"Inhalt", "Mac_PrYYfung.txt": b"Inhalt 2", "geheim.txt": b"x"},
                    flags={"geheim.txt": 0x1},  # Verschlüsselungs-Bit
                    renames={b"Bericht_PrXfung.txt": b"Bericht_Pr\x81fung.txt",    # „ü“ in Codepage 437/850
                             b"Mac_PrYYfung.txt": "Mac_Prüfung.txt".encode()})   # UTF-8 ohne Kennzeichen
    result = archive.unpack(data, supported={".txt"}, max_file_bytes=1024, max_total_bytes=4096)
    assert [e.path for e in result.entries] == ["Bericht_Prüfung.txt", "Mac_Prüfung.txt"]
    assert result.skipped == [{"path": "geheim.txt", "reason": "Datei ist passwortgeschützt."}]


def test_delete_whole_archive(admin):
    kb_id = make_kb(admin, files={"Einzeln.txt": b"Bleibt erhalten"})
    upload(admin, kb_id, "Handbuch.zip", make_zip({"a.txt": b"Erste Datei", "b.txt": b"Zweite Datei"}))
    wait_indexed(admin, kb_id)
    assert admin.delete(f"/api/kb/{kb_id}/archives", params={"name": "Handbuch.zip"}).json() == {"deleted": 2}
    assert [d["filename"] for d in admin.get(f"/api/kb/{kb_id}/documents").json()["documents"]] == ["Einzeln.txt"]
    assert admin.delete(f"/api/kb/{kb_id}/archives", params={"name": "Handbuch.zip"}).status_code == 404


# --- Suche -----------------------------------------------------------------------
@pytest.fixture
def two_kbs(admin):
    handbook = make_kb(admin, "Handbuch")
    notes = make_kb(admin, "Notizen", files={
        "Urlaubsplanung.txt": "Für die Urlaubsplanung 2027 gilt: Brückentage bitte früh eintragen.".encode(),
        "Kantine.md": "Die Kantine bietet täglich ein vegetarisches Gericht an.".encode(),
    })
    return handbook, notes


def test_global_search_over_all_databases(admin, two_kbs):
    handbook, notes = two_kbs
    found = admin.post("/api/kb/search", json={"query": "Urlaub"}).json()
    assert set(found["searched"]) == {"Handbuch", "Notizen"}
    assert {h["kb_name"] for h in found["hits"]} == {"Handbuch", "Notizen"}
    assert found["mode"] == "hybrid" and "urlaub" in found["terms"]
    assert [d["filename"] for d in found["documents"]] == ["Urlaubsplanung.txt"]  # Treffer im Dateinamen

    only_notes = admin.post("/api/kb/search", json={"query": "Urlaub", "kb_ids": [notes]}).json()
    assert {h["kb_name"] for h in only_notes["hits"]} == {"Notizen"}
    assert admin.post("/api/kb/search", json={"query": " "}).status_code == 422
    assert admin.post("/api/kb/search", json={"query": "x", "mode": "zauberei"}).status_code == 422
    options = admin.get("/api/kb/search/options").json()
    assert [m["id"] for m in options["modes"]] == ["hybrid", "stichwort", "exakt"]
    assert {t["id"] for t in options["types"]} >= {"pdf", "text", "word"}
    assert [d["name"] for d in options["databases"]] == ["Handbuch", "Notizen"]


def test_exact_phrase_and_keyword_modes(admin, two_kbs):
    exact = admin.post("/api/kb/search", json={"query": "30 Tage Urlaub", "mode": "exakt"}).json()
    assert len(exact["hits"]) == 1 and "30 Tage Urlaub" in exact["hits"][0]["text"]
    assert exact["terms"] == ["30 Tage Urlaub"]
    assert admin.post("/api/kb/search", json={"query": "Urlaub 30 Tage", "mode": "exakt"}).json()["hits"] == []

    keyword = admin.post("/api/kb/search", json={"query": "vegetarisches Gericht", "mode": "stichwort"}).json()
    assert keyword["hits"][0]["title"] == "Kantine.md"
    assert all(h["keyword"] and h["score"] is None for h in keyword["hits"])


def test_keyword_mode_needs_no_ai_provider(admin, two_kbs, core):
    core.set("embed_provider", "mistral")  # ohne Schlüssel: Vektorsuche schlägt fehl
    admin.post("/api/kb", json={"name": "Neu"})  # nutzt jetzt Mistral-Embeddings
    hybrid = admin.post("/api/kb/search", json={"query": "Kantine"}).json()
    assert hybrid["notes"]
    keyword = admin.post("/api/kb/search", json={"query": "Kantine", "mode": "stichwort"}).json()
    assert keyword["notes"] == [] and keyword["hits"]


def test_filter_by_file_type_and_archive(admin):
    kb_id = make_kb(admin, files={"Mitarbeiterhandbuch.pdf": make_pdf(HANDBOOK_PAGES),
                                  "Urlaub-kurz.txt": "Urlaub: 30 Tage, Antrag zwei Wochen vorher.".encode()})
    upload(admin, kb_id, "Alt.zip", make_zip({"Urlaub-2019.txt": "Früher gab es 28 Tage Urlaub.".encode()}))
    wait_indexed(admin, kb_id)
    pdf_only = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Urlaub", "types": ["pdf"]}).json()
    assert pdf_only["hits"] and {h["type"] for h in pdf_only["hits"]} == {"pdf"}
    text_only = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Urlaub", "types": ["text"]}).json()
    assert {h["title"] for h in text_only["hits"]} == {"Urlaub-kurz.txt", "Alt.zip/Urlaub-2019.txt"}
    from_zip = admin.post(f"/api/kb/{kb_id}/search", json={"query": "Urlaub", "archive": "Alt.zip"}).json()
    assert [h["title"] for h in from_zip["hits"]] == ["Alt.zip/Urlaub-2019.txt"]
    assert admin.post(f"/api/kb/{kb_id}/search", json={"query": "Urlaub", "types": ["bild"]}).json()["hits"] == []


def test_find_in_document(admin):
    kb_id = make_kb(admin)
    doc = admin.get(f"/api/kb/{kb_id}/documents").json()["documents"][0]
    found = admin.get(f"/api/kb/{kb_id}/documents/{doc['id']}/find", params={"q": "Urlaub"}).json()
    assert found["pages"] == [2] and "Urlaub" in found["matches"][0]["text"]
    both = admin.get(f"/api/kb/{kb_id}/documents/{doc['id']}/find", params={"q": "Kernarbeitszeit Belege"}).json()
    assert both["pages"] == [1, 3]  # kein Abschnitt enthält beide Wörter → jedes Wort einzeln
    assert admin.get(f"/api/kb/{kb_id}/documents/{doc['id']}/find", params={"q": "Raumschiff"}).json()["matches"] == []
    assert admin.get(f"/api/kb/{kb_id}/documents/999/find", params={"q": "x"}).status_code == 404


def test_search_respects_roles(admin, client):
    open_kb = make_kb(admin, "Offen", files={"a.txt": "Öffnungszeiten der Kantine: 11 bis 14 Uhr.".encode()})
    secret = make_kb(admin, "Geheim", roles=["admin"], files={"Gehalt-Kantine.txt": "Kantine Gehälter vertraulich".encode()})
    make_user(admin, EMPLOYEE)
    employee = login_as(client.app, EMPLOYEE)
    found = employee.post("/api/kb/search", json={"query": "Kantine"}).json()
    assert found["searched"] == ["Offen"] and {h["kb_id"] for h in found["hits"]} == {open_kb}
    assert found["documents"] == []
    assert employee.post("/api/kb/search", json={"query": "Kantine", "kb_ids": [secret]}).status_code == 404
    assert employee.post(f"/api/kb/{open_kb}/documents", files=[("files", ("x.zip", make_zip({"a.txt": b"x"})))]
                         ).status_code == 403


def test_agent_tool_supports_exact_phrase_and_types(admin, core):
    from aegis.agent.tools import ToolContext, search_knowledge

    make_kb(admin, files={"Mitarbeiterhandbuch.pdf": make_pdf(HANDBOOK_PAGES), "Notiz.txt": b"Urlaub im Sommer"})
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, conversation_id=None)
    out = asyncio.run(search_knowledge(ctx, "30 Tage Urlaub", exact_phrase=True))
    assert len(out["treffer"]) == 1 and out["treffer"][0]["dokument"] == "Mitarbeiterhandbuch.pdf"
    out = asyncio.run(search_knowledge(ctx, "Urlaub", file_types=["text"]))
    assert [t["dokument"] for t in out["treffer"]] == ["Notiz.txt"]


# --- Telegram: gleicher Funktionsumfang -----------------------------------------
def test_telegram_search_and_zip_upload(env):  # noqa: F811
    core, fake = env
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    link(core, "admin@firma.de", 111)
    fake.files["ZIP1"] = make_zip({"Regeln/Urlaub.txt": HANDBUCH_ZIP["Handbuch/Urlaub.txt"], "x.exe": b"MZ"})
    document = {"file_id": "ZIP1", "file_name": "Regeln.zip", "mime_type": "application/zip"}

    async def scenario():
        await core.telegram.start(poll=False)
        core.kb.create("Richtlinien", "", ["admin", "manager", "mitarbeiter"], admin["id"])
        await core.telegram.handle_update(update("/wissen Richtlinien", document=document))
        await core.telegram.handle_update(update("/suche Urlaub Kalenderjahr"))
        await core.telegram.handle_update(update('/suche "Tage Urlaub pro"'))
        await core.telegram.handle_update(update("/suche Raumschiff"))
        await core.telegram.handle_update(update("/suche"))

    asyncio.run(scenario())
    texts = fake.texts
    assert "entpackt: 1 Datei(en)" in texts[0] and "1 übersprungen" in texts[0]
    assert "Fertig: 1 von 1 Datei(en) aus „Regeln.zip“ indexiert" in texts[1] and "x.exe" in texts[1]
    assert "Regeln.zip/Regeln/Urlaub.txt" in texts[2] and "https://aegis.firma.de/#/quelle/" in texts[2]
    assert fake.sent[2]["parse_mode"] == "HTML"
    assert "genauer Wortlaut" in texts[3] and "30 Tage Urlaub" in texts[3]
    assert "nichts gefunden" in texts[4]
    assert "Bitte einen Suchbegriff" in texts[5]
