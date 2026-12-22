"""Telegram: Verknüpfung, gleiche Fähigkeiten wie im Web-Chat, Quellenlinks. Bot-API nachgestellt."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aegis import todos as todo_service
from aegis.db import now
from aegis.security import hash_password
from aegis.telegram import markdown_to_html, split_message

from .conftest import HANDBOOK_PAGES, make_pdf, standalone_core


class FakeTelegram:
    """Zeichnet alle Aufrufe der Bot-API auf und liefert hochgeladene Dateien aus."""

    def __init__(self):
        self.sent: list[dict] = []
        self.documents: list[tuple[str, bytes]] = []
        self.files: dict[str, bytes] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/file/"):
            return httpx.Response(200, content=self.files[path.rsplit("/", 1)[-1]])
        assert path.startswith("/botTEST-TOKEN/"), path
        method = path.rsplit("/", 1)[-1]
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "aegis_test_bot"}})
        if method == "sendMessage":
            self.sent.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        elif method == "sendDocument":
            body = request.content
            name = body.split(b'filename="')[1].split(b'"')[0].decode()
            self.documents.append((name, body))
        elif method == "getFile":
            file_id = json.loads(request.content)["file_id"]
            return httpx.Response(200, json={"ok": True, "result": {"file_path": file_id, "file_size": 10}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    @property
    def texts(self) -> list[str]:
        return [m["text"] for m in self.sent]


@pytest.fixture
def env(config):
    fake = FakeTelegram()
    core = standalone_core(config, httpx.MockTransport(fake))
    for name, email, role in [("Ada Admin", "admin@firma.de", "admin"), ("Max Mitarbeiter", "max@firma.de", "mitarbeiter")]:
        core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
                  (email, name, hash_password("Sehr-Geheim-2026"), role, now()))
    for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "llm_provider": "demo",
                       "embed_provider": "lokal", "embed_model": "hash-384",
                       "public_base_url": "https://aegis.firma.de"}.items():
        core.set(key, value)
    yield core, fake
    core.close()


def update(text: str = "", chat_id: int = 111, chat_type: str = "private", **extra) -> dict:
    message = {"chat": {"id": chat_id, "type": chat_type}, "from": {"username": "ada_tg"}, **extra}
    if text:
        message["caption" if ("document" in extra or "photo" in extra) else "text"] = text
    return {"update_id": 1, "message": message}


def link(core, email: str, chat_id: int) -> None:
    user = core.db.one("SELECT id FROM users WHERE email = ?", (email,))
    core.db.x("UPDATE users SET telegram_chat_id = ? WHERE id = ?", (str(chat_id), user["id"]))


def test_bot_starts_only_with_valid_token(env):
    core, fake = env

    async def scenario():
        await core.telegram.start(poll=False)
        assert core.telegram.running and core.telegram.username == "aegis_test_bot"
        assert core.telegram.status()["linked_users"] == 0
        core.set("telegram_enabled", "0")
        await core.telegram.restart(poll=False)
        assert not core.telegram.running

    asyncio.run(scenario())


def test_unlinked_account_gets_instructions_and_no_data(env):
    core, fake = env

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Wie viele Tage Urlaub habe ich?"))
        await core.telegram.handle_update(update("/todos"))

    asyncio.run(scenario())
    assert len(fake.texts) == 2 and all("noch nicht verknüpft" in t for t in fake.texts)
    assert core.db.val("SELECT count(*) FROM messages") == 0


def test_link_with_one_time_code(env):
    core, fake = env
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES('ABCD2345', ?, ?)", (admin["id"], now() + 900))
    core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES('ALT99999', ?, ?)", (admin["id"], now() - 1))

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/verbinden FALSCH00"))
        await core.telegram.handle_update(update("/verbinden ALT99999"))
        await core.telegram.handle_update(update("/start abcd2345"))
        await core.telegram.handle_update(update("/verbinden ABCD2345", chat_id=222))  # Code ist verbraucht

    asyncio.run(scenario())
    assert "ungültig oder abgelaufen" in fake.texts[0] and "ungültig oder abgelaufen" in fake.texts[1]
    assert "Verknüpft! Hallo Ada Admin" in fake.texts[2]
    assert "ungültig oder abgelaufen" in fake.texts[3]
    linked = core.db.one("SELECT telegram_chat_id, telegram_username FROM users WHERE id = ?", (admin["id"],))
    assert linked == {"telegram_chat_id": "111", "telegram_username": "ada_tg"}


def test_bot_asks_for_the_security_code_like_a_second_factor(env):
    """0.49.2: Ægis zeigt einen Code, der Bot fragt danach – ohne „/verbinden“ davor."""
    core, fake = env
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES('KX7M2Q9P', ?, ?)", (admin["id"], now() + 900))

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/start"))
        await core.telegram.handle_update(update("kx7m 2q9p"))
        await core.telegram.handle_update(update("/todos"))

    asyncio.run(scenario())
    assert "Sicherheitscode" in fake.texts[0] and "Profil → Telegram verbinden" in fake.texts[0]
    assert "Verknüpft! Hallo Ada Admin" in fake.texts[1]
    assert core.db.val("SELECT telegram_chat_id FROM users WHERE id = ?", (admin["id"],)) == "111"


def test_guessing_security_codes_is_limited(env):
    core, fake = env
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    core.db.x("INSERT INTO telegram_links(code, user_id, expires_at) VALUES('RICHTIG2', ?, ?)", (admin["id"], now() + 900))

    async def scenario():
        await core.telegram.start(poll=False)
        for guess in ("FALSCH01", "FALSCH02", "FALSCH03", "FALSCH04", "FALSCH05", "RICHTIG2"):
            await core.telegram.handle_update(update(guess))

    asyncio.run(scenario())
    assert all("ungültig oder abgelaufen" in t for t in fake.texts[:5])
    assert "Zu viele falsche Codes" in fake.texts[5]
    assert core.db.val("SELECT telegram_chat_id FROM users WHERE id = ?", (admin["id"],)) is None


def test_same_agent_answers_with_source_links(env):
    core, fake = env
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    link(core, "admin@firma.de", 111)

    async def scenario():
        await core.telegram.start(poll=False)
        kb = core.kb.create("Handbuch", "", ["admin", "manager", "mitarbeiter"], admin["id"])
        doc_id = core.kb.add_document(kb["id"], "Mitarbeiterhandbuch.pdf", "application/pdf",
                                      make_pdf(HANDBOOK_PAGES), admin["id"])
        await core.kb.ingest(kb["id"], doc_id)
        await core.telegram.handle_update(update("Wie viele Tage Urlaub stehen mir zu?"))
        return kb["id"], doc_id

    kb_id, doc_id = asyncio.run(scenario())
    reply = fake.sent[-1]
    assert reply["chat_id"] == "111" and reply["parse_mode"] == "HTML"
    assert "30 Tage Urlaub" in reply["text"] and "[1]" in reply["text"]
    assert "<b>Quellen</b>" in reply["text"]
    assert "[1] Mitarbeiterhandbuch.pdf, S. 2 (Handbuch)" in reply["text"]
    assert f"https://aegis.firma.de/#/quelle/{kb_id}/{doc_id}?seite=2" in reply["text"]
    # Die Unterhaltung ist auch in der Weboberfläche sichtbar
    conv = core.db.one("SELECT * FROM conversations WHERE user_id = ?", (admin["id"],))
    assert conv["channel"] == "telegram"
    assert core.db.val("SELECT count(*) FROM messages WHERE conversation_id = ?", (conv["id"],)) == 2


def test_todos_and_commands(env):
    core, fake = env
    link(core, "max@firma.de", 333)
    max_ = core.db.one("SELECT * FROM users WHERE email = 'max@firma.de'")

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/todos", chat_id=333))
        await core.telegram.handle_update(update("Erstelle eine Aufgabe: Reisekosten einreichen", chat_id=333))
        await core.telegram.handle_update(update("/todos", chat_id=333))
        await core.telegram.handle_update(update("/neu", chat_id=333))
        await core.telegram.handle_update(update("/hilfe", chat_id=333))
        await core.telegram.handle_update(update("/trennen", chat_id=333))
        await core.telegram.handle_update(update("Hallo?", chat_id=333))

    asyncio.run(scenario())
    assert "keine offenen Aufgaben" in fake.texts[0]
    assert "Reisekosten einreichen" in fake.texts[1]
    assert "#1 Reisekosten einreichen" in fake.texts[2]
    assert "Neues Gespräch" in fake.texts[3] and "/wissen" in fake.texts[4]
    assert "gelöst" in fake.texts[5] and "noch nicht verknüpft" in fake.texts[6]
    assert [t["title"] for t in todo_service.list_todos(core, max_)] == ["Reisekosten einreichen"]
    assert core.db.val("SELECT count(*) FROM conversations WHERE user_id = ?", (max_["id"],)) == 2


def test_admin_uploads_document_into_knowledge_base(env):
    core, fake = env
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    link(core, "admin@firma.de", 111)
    link(core, "max@firma.de", 333)
    fake.files["FILE1"] = make_pdf(HANDBOOK_PAGES)
    document = {"file_id": "FILE1", "file_name": "Handbuch.pdf", "mime_type": "application/pdf"}

    async def scenario():
        await core.telegram.start(poll=False)
        core.kb.create("Richtlinien", "", ["admin", "manager", "mitarbeiter"], admin["id"])
        await core.telegram.handle_update(update("/wissen Richtlinien", chat_id=333, document=document))
        await core.telegram.handle_update(update("/wissen Gibtsnicht", document=document))
        await core.telegram.handle_update(update("/wissen richtlinien", document=document))
        await core.telegram.handle_update(update("Wie hoch ist die Verpflegungspauschale?", chat_id=333))
        await core.telegram.handle_update(update("/wissen", chat_id=333))

    asyncio.run(scenario())
    assert "Nur Administratoren" in fake.texts[0]
    assert "Vorhanden: Richtlinien" in fake.texts[1]
    assert "wird in „Richtlinien“ indexiert" in fake.texts[2]
    assert "3 Seite(n)" in fake.texts[3]
    assert "28 Euro" in fake.texts[4] and "Handbuch.pdf, S. 3" in fake.texts[4]
    assert "Richtlinien – 1 Dokumente" in fake.texts[5]


def test_document_with_question_is_used_as_attachment(env):
    core, fake = env
    link(core, "max@firma.de", 333)
    fake.files["F2"] = "Rechnung 4711 über 250 Euro, zahlbar bis 30.11.2026.".encode()

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Was steht drin?", chat_id=333,
                                                 document={"file_id": "F2", "file_name": "rechnung.txt"}))

    asyncio.run(scenario())
    stored = core.db.one("SELECT meta FROM messages WHERE role = 'user'")
    assert json.loads(stored["meta"])["attachments"][0]["name"] == "rechnung.txt"
    assert len(fake.sent) == 1


def test_generated_files_are_sent_as_documents(env):
    core, fake = env
    link(core, "max@firma.de", 333)
    max_ = core.db.one("SELECT * FROM users WHERE email = 'max@firma.de'")

    async def scenario():
        await core.telegram.start(poll=False)
        from aegis.agent import runner
        original = runner.run_agent

        async def fake_agent(core_, user, conv_id, text, **kwargs):
            core_.db.x("INSERT INTO files(id, user_id, name, mime, content, created_at) VALUES('f1', ?, "
                       "'Protokoll.txt', 'text/plain', ?, 0)", (user["id"], b"Inhalt"))
            return {"content": "Hier ist das Protokoll.", "meta": {"files": [{"id": "f1"}], "sources": []}}

        import aegis.telegram as tg
        tg.run_agent = fake_agent
        try:
            await core.telegram.handle_update(update("Schreib ein Protokoll", chat_id=333))
        finally:
            tg.run_agent = original

    asyncio.run(scenario())
    assert fake.texts == ["Hier ist das Protokoll."]
    assert fake.documents[0][0] == "Protokoll.txt" and b"Inhalt" in fake.documents[0][1]
    assert max_["id"]


def test_group_chats_are_refused(env):
    core, fake = env
    link(core, "admin@firma.de", 111)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("Wie viele Tage Urlaub?", chat_id=-500, chat_type="group"))

    asyncio.run(scenario())
    assert "nur im privaten Chat" in fake.texts[0]
    assert core.db.val("SELECT count(*) FROM messages") == 0


def test_notifications_are_pushed_to_telegram(env):
    core, fake = env
    link(core, "max@firma.de", 333)
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    max_ = core.db.one("SELECT * FROM users WHERE email = 'max@firma.de'")

    async def scenario():
        await core.telegram.start(poll=False)
        todo_service.create_todo(core, admin, "Inventur vorbereiten", assignee_id=max_["id"])
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    assert fake.sent[0]["chat_id"] == "333" and "Inventur vorbereiten" in fake.sent[0]["text"]


def test_markdown_conversion_and_splitting():
    html = markdown_to_html("## Titel\n**fett** und *kursiv* mit `code` & <tag>\n- Punkt\n[Link](https://x.de/a?b=1)")
    assert "<b>Titel</b>" in html and "<b>fett</b>" in html and "<i>kursiv</i>" in html
    assert "<code>code</code>" in html and "&amp; &lt;tag&gt;" in html and "• Punkt" in html
    assert '<a href="https://x.de/a?b=1">Link</a>' in html
    parts = split_message("Absatz eins.\n\n" + "x" * 3990 + "\n\nAbsatz drei.", 4000)
    assert len(parts) >= 2 and all(len(p) <= 4000 for p in parts)
    assert "".join(parts).replace("\n", "").startswith("Absatz eins.")


def test_new_abilities_work_in_telegram_too(env):
    core, fake = env
    link(core, "admin@firma.de", 111)
    photos: list[str] = []
    original = fake.__call__

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sendPhoto"):
            photos.append(request.content.split(b'filename="')[1].split(b'"')[0].decode())
        return original(request)

    core.http_transport = httpx.MockTransport(handler)

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/auftraege"))
        assert "keine geplanten Aufträge" in fake.texts[-1]
        await core.telegram.handle_update(update("Fasse mir jeden Freitag um 16 Uhr meine offenen Aufgaben zusammen"))
        assert "Jeden Freitag um 16:00 Uhr" in fake.texts[-1] and "per Telegram" in fake.texts[-1]
        await core.telegram.handle_update(update("/auftraege"))
        assert "Jeden Freitag um 16:00 Uhr" in fake.texts[-1]

        await core.telegram.handle_update(update("Merke dir, dass ich Berichte als PDF möchte"))
        await core.telegram.handle_update(update("/gedaechtnis"))
        assert "Berichte als PDF möchte" in fake.texts[-1]

        await core.telegram.handle_update(update("Erstelle ein Diagramm zum Umsatz: Nord 4, Süd 3"))
        assert photos == ["Umsatz.png"] and not fake.documents  # Diagramme kommen als Bild, nicht als Anhang

        # Ein fälliger Auftrag liefert sein Ergebnis auch nach Telegram
        todo_service.create_todo(core, core.db.one("SELECT * FROM users WHERE email = 'admin@firma.de'"), "Bericht Q4")
        schedule = core.db.one("SELECT id FROM schedules")
        from aegis import schedules

        await schedules.run(core, schedule["id"])
        assert "Auftrag: Fasse mir meine offenen Aufgaben zusammen" in fake.texts[-1] and "Bericht Q4" in fake.texts[-1]

    asyncio.run(scenario())


def test_photos_videos_and_files_go_into_open_dossier(env):
    """Wie im Web: Nach „/akte Titel“ landen gesendete Fotos, Videos und Dateien in der Akte."""
    from pathlib import Path

    from aegis.osint import dossier

    from .test_media import photo

    core, fake = env
    link(core, "admin@firma.de", 111)
    admin = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    fake.files["IMG"] = photo()
    fake.files["VID"] = (Path(__file__).parent / "fixtures" / "media" / "clip.mov").read_bytes()
    fake.files["TXT"] = "Zufahrt Nord unbeleuchtet.".encode()

    async def scenario():
        await core.telegram.start(poll=False)
        await core.telegram.handle_update(update("/akte Hafen Ost", document={"file_id": "IMG",
                                                                             "file_name": "IMG_4711.HEIC"}))
        await core.telegram.handle_update(update(video={"file_id": "VID", "file_name": "Rundgang.mov",
                                                        "mime_type": "video/quicktime"}))
        await core.telegram.handle_update(update("Was steht in der Notiz?", document={"file_id": "TXT",
                                                                                      "file_name": "notiz.txt"}))

    asyncio.run(scenario())
    assert any("„IMG_4711.HEIC“ liegt jetzt in der Akte" in t for t in fake.texts)
    item = dossier.resolve(core, admin, "Hafen Ost")
    files = [i for i in dossier.get(core, item["id"], admin)["items"] if i["kind"] == "datei"]
    assert [f["title"] for f in files] == ["IMG_4711.HEIC", "Rundgang.mov", "notiz.txt"]
    assert files[0]["data"]["meta"]["gps"] == {"lat": 52.52, "lon": 13.405}
    assert files[1]["data"]["media"] == "video" and files[2]["data"]["text"].startswith("Zufahrt Nord")
