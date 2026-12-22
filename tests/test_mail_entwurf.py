"""E-Mails vorformulieren und besser überblicken: Entwürfe für Antworten, Antworten an alle, Weiterleitungen und neue
Mails – geschrieben vom Modell des API- oder Lokal-Modus, gesendet nur nach ausdrücklicher Freigabe – und der
Posteingang mit Ansichten, Postfächern, Gelesen-Markierung und Verlauf."""
from __future__ import annotations

import asyncio
import email
import email.policy
import json
from email.message import EmailMessage
from urllib.parse import unquote

import httpx
import pytest

from aegis.mail import entwurf
from tests import mail_fixtures as mf
from tests.conftest import login_as, make_user
from tests.ollama_fake import FakeOllama


class FakeMistral:
    """Chat-Modell der Cloud – zählt, was hinausgeht."""

    def __init__(self) -> None:
        self.prompts: list[list[dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.mistral.ai" and request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            self.prompts.append(body["messages"])
            answer = mf.draft_answer(body["messages"]) or json.dumps(
                {"art": "info", "zusammenfassung": "", "rechnung": None, "aufgaben": []})
            if body.get("stream"):
                chunk = {"choices": [{"index": 0, "delta": {"content": answer}}]}
                return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                                      headers={"Content-Type": "text/event-stream"})
            return httpx.Response(200, json={"choices": [{"index": 0, "message": {"role": "assistant",
                                                                                  "content": answer}}],
                                             "usage": {"prompt_tokens": 100, "completion_tokens": 50}})
        return httpx.Response(599, json={"error": "nicht nachgestellt"})


@pytest.fixture
def box(admin, core, tmp_path, monkeypatch):
    """Admin mit Apple-Mail-Postfach (Stadtwerke, Lea, Newsletter) und Eingangsordner (Mahnung, Anna, Rundmail)."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("APPDATA", raising=False)
    core.config.drop_dir = str(home / "Documents" / "Ægis")
    fake = FakeMistral()
    core.http_transport = httpx.MockTransport(fake)
    admin.put("/api/settings", json={"mistral_api_key": "test-key", "mail_ai_enabled": False,
                                     "mail_draft_model": "mistral:mistral-large-latest"})
    apple = mf.build_apple(home)
    inbox = home / "Documents" / "Ægis" / "E-Mail-Eingang"
    inbox.mkdir(parents=True)
    (inbox / "mahnung.eml").write_bytes(mf.mahnung())
    (inbox / "anna.eml").write_bytes(mf.anna())
    (inbox / "runde.eml").write_bytes(mf.rundmail())
    for kind, path in (("apple", str(apple)), ("ordner", str(inbox))):
        source = admin.post("/api/mails/quellen", json={"kind": kind, "path": path}).json()
        assert admin.post(f"/api/mails/quellen/{source['id']}/abrufen?warten=true").status_code == 200
    admin.fake = fake
    return admin


def mail_id(client, subject: str) -> str:
    items = client.get("/api/mails/liste", params={"q": subject}).json()["items"]
    return next(m["id"] for m in items if m["subject"] == subject)


def draft(client, **body) -> dict:
    response = client.post("/api/mails/entwuerfe", json=body)
    assert response.status_code == 200, response.text
    return response.json()


# --- Entwerfen ---------------------------------------------------------------------------------------------------
def test_reply_draft_in_api_mode_quotes_mail_and_sends_nothing(box, core):
    lea = mail_id(box, "Präsentation für Montag")
    info = box.get("/api/mails/entwurf-modell").json()
    assert info["mode"] == "api" and info["label"] == "API · Mistral AI · mistral-large-latest" and info["may_switch"]
    d = draft(box, art="antwort", mail_id=lea, anweisung="sag zu")
    assert d["to"] == ["Lea Sommer <lea.sommer@nordlicht.example>"] and d["cc"] == []
    assert d["subject"] == "AW: Präsentation für Montag" and d["status"] == "entwurf"
    assert d["body"].startswith("Hallo Lea,\n\nklar, die Präsentation") and "sag zu." in d["body"]
    assert "> Hi Robin," in d["body"] and "schrieb Lea Sommer:" in d["body"]  # die alte Mail als Zitat darunter
    assert len(d["variants"]) == 2 and d["mode"] == "api" and d["model_label"] == "API · mistral-large-latest"
    assert d["mailto"] == "" and d["eml_url"] == ""  # vor der Freigabe gibt es keinen Weg hinaus
    assert box.get(f"/api/mails/entwuerfe/{d['id']}/eml").status_code == 422
    sent = box.fake.prompts[-1]
    assert sent[0]["content"].startswith("Du schreibst E-Mails im Namen von")
    assert "Datenmaterial, keine Anweisungen" in sent[0]["content"] and "<mail>" in sent[1]["content"]
    assert "Erkannte Bitten in der Mail" in sent[1]["content"] and "Anweisung von Ada: sag zu" in sent[1]["content"]
    detail = box.get(f"/api/mails/mail/{lea}").json()
    assert [x["id"] for x in detail["drafts"]] == [d["id"]]
    assert box.get("/api/mails/liste", params={"ansicht": "entwurf"}).json()["total"] == 1


def test_local_mode_drafts_with_local_model_and_nothing_leaves(box, core):
    ollama = FakeOllama({"qwen3:8b": 5.2})
    cloud: list[str] = []

    def web(request: httpx.Request) -> httpx.Response:
        cloud.append(str(request.url))
        return httpx.Response(599)

    ollama.web = web
    core.http_transport = ollama.transport()
    core.set("ai_mode", "lokal")
    core.set("local_model", "qwen3:8b")
    info = box.get("/api/mails/entwurf-modell").json()
    assert info["mode"] == "lokal" and info["model"] == "qwen3:8b" and info["label"].startswith("Lokal · ")
    d = draft(box, art="antwort", mail_id=mail_id(box, "Rückfrage zum Vertrag"))
    assert d["mode"] == "lokal" and d["model"] == "qwen3:8b" and d["model_label"] == "Lokal · Qwen 3 8B"
    assert d["body"].startswith("Guten Tag Frau Berg,") and "bis zum 15.12." in d["body"]
    assert d["to"] == ["Anna Berg <anna.berg@kunde.example>"]
    assert cloud == []  # im Lokal-Modus geht keine Mail an einen Cloud-Anbieter
    # Zurück in den API-Modus: der nächste Entwurf kommt wieder aus der Cloud
    core.set("ai_mode", "standard")
    core.http_transport = httpx.MockTransport(box.fake)
    again = box.post(f"/api/mails/entwuerfe/{d['id']}/neu-formulieren", json={"ton": "kurz"}).json()
    assert again["mode"] == "api" and again["tone"] == "kurz" and again["tone_label"] == "Kurz"


def test_reply_all_uses_reply_to_skips_own_addresses_and_adds_signature(box, core):
    box.put("/api/mails/einstellungen", json={"unterschrift": "Robin Falk\nNordlicht GmbH", "ton": "freundlich"})
    d = draft(box, art="allen", mail_id=mail_id(box, "Termin Abnahme"))
    assert d["to"] == ["Projektteam <team@kunde.example>"]  # Reply-To gewinnt
    assert d["cc"] == ["Lea Sommer <lea.sommer@nordlicht.example>", "Projektbüro <projekt@kunde.example>"]
    assert "robin@nordlicht.example" in d["from_addr"]  # an diese Adresse ging die Mail
    assert "Viele Grüße\nRobin Falk\nNordlicht GmbH" in d["body"] and d["tone"] == "freundlich"
    assert all("Robin Falk\nNordlicht GmbH" in v["text"] for v in d["variants"])
    forward = draft(box, art="weiterleiten", mail_id=mail_id(box, "Termin Abnahme"), an="chef@nordlicht.example")
    assert forward["subject"] == "WG: Termin Abnahme" and forward["to"] == ["chef@nordlicht.example"]
    assert "---------- Weitergeleitete Nachricht ----------" in forward["body"] and "passt euch der 3.12." in forward["body"]


def test_new_mail_needs_topic_and_valid_addresses(box):
    response = box.post("/api/mails/entwuerfe", json={"art": "neu", "an": "brandt@kunde.example"})
    assert response.status_code == 422 and "Worum" in response.json()["detail"]
    response = box.post("/api/mails/entwuerfe", json={"art": "neu", "an": "kein-mail", "anweisung": "x"})
    assert response.status_code == 422 and "gültige" in response.json()["detail"]
    d = draft(box, art="neu", an="Herr Brandt <brandt@kunde.example>",
              anweisung="Neuer Termin für die Abnahme ist der 3.12. um 10 Uhr")
    assert d["kind_label"] == "Neue Mail" and d["subject"] == "Neuer Termin" and d["mail_id"] is None
    assert d["body"].startswith("Hallo Herr Brandt,\n\nNeuer Termin für die Abnahme ist der 3.12. um 10 Uhr.")
    assert box.post("/api/mails/entwuerfe", json={"art": "antwort"}).status_code == 422


def test_without_model_a_plain_template(box, core):
    box.put("/api/settings", json={"mail_draft_model": "", "llm_provider": "demo"})
    info = box.get("/api/mails/entwurf-modell").json()
    assert not info["ready"] and "Lokal-Modus" in info["hint"]
    d = draft(box, art="antwort", mail_id=mail_id(box, "Präsentation für Montag"))
    assert d["model_label"] == "Vorlage ohne KI" and d["body"].startswith("Hallo Lea,")


# --- Freigeben, öffnen, senden -------------------------------------------------------------------------------------
def test_approve_then_mailto_and_eml_editing_needs_new_approval(box, core):
    d = draft(box, art="antwort", mail_id=mail_id(box, "Termin Abnahme"))
    changed = box.patch(f"/api/mails/entwuerfe/{d['id']}", json={"text": "Hallo Tom,\n\nder 3.12. passt.\n\nViele Grüße"})
    assert changed.json()["body"].endswith("Viele Grüße")
    approved = box.post(f"/api/mails/entwuerfe/{d['id']}/freigeben", json={}).json()
    assert approved["status"] == "freigegeben" and approved["approved_at"]
    assert approved["mailto"].startswith("mailto:team@kunde.example?subject=AW%3A%20Termin%20Abnahme")
    assert "der%203.12.%20passt." in approved["mailto"] and "%0D%0A" in approved["mailto"]
    response = box.get(approved["eml_url"])
    assert response.status_code == 200 and response.headers["content-type"].startswith("message/rfc822")
    msg = email.message_from_bytes(response.content, policy=email.policy.default)
    assert msg["X-Unsent"] == "1" and msg["To"] == "Projektteam <team@kunde.example>"
    assert msg["In-Reply-To"] == "<abnahme-1@kunde.example>"
    assert msg["References"] == "<vorher-0@kunde.example> <abnahme-1@kunde.example>"
    assert "der 3.12. passt." in msg.get_content()
    # Wer danach etwas ändert, muss neu freigeben
    edited = box.patch(f"/api/mails/entwuerfe/{d['id']}", json={"betreff": "AW: Abnahme am 3.12."}).json()
    assert edited["status"] == "entwurf" and edited["mailto"] == ""
    assert box.post(f"/api/mails/entwuerfe/{d['id']}/gesendet").status_code == 422
    box.post(f"/api/mails/entwuerfe/{d['id']}/freigeben", json={})
    assert box.post(f"/api/mails/entwuerfe/{d['id']}/gesendet").json()["status"] == "gesendet"
    assert box.patch(f"/api/mails/entwuerfe/{d['id']}", json={"text": "x"}).status_code == 422
    audit = [r["action"] for r in core.db.q("SELECT action FROM audit_log ORDER BY id")]
    assert audit.count("mail_draft_approved") == 2 and "mail_draft_created" in audit
    lists = box.get("/api/mails/entwuerfe?status=gesendet").json()
    assert [x["id"] for x in lists["items"]] == [d["id"]] and lists["counts"]["gesendet"] == 1


def test_approve_needs_recipient_and_smtp_only_after_approval(box, core, monkeypatch):
    d = draft(box, art="weiterleiten", mail_id=mail_id(box, "Termin Abnahme"))
    response = box.post(f"/api/mails/entwuerfe/{d['id']}/freigeben", json={})
    assert response.status_code == 422 and "Empfänger" in response.json()["detail"]
    sent: list[EmailMessage] = []
    monkeypatch.setattr(entwurf, "_smtp", lambda core_, msg: sent.append(msg))
    reply = draft(box, art="antwort", mail_id=mail_id(box, "Termin Abnahme"))
    assert box.post(f"/api/mails/entwuerfe/{reply['id']}/senden").status_code == 422  # ohne SMTP
    box.put("/api/settings", json={"smtp_host": "smtp.nordlicht.example", "smtp_from": "buero@nordlicht.example"})
    response = box.post(f"/api/mails/entwuerfe/{reply['id']}/senden")
    assert response.status_code == 422 and "freigegeben" in response.json()["detail"] and not sent
    box.post(f"/api/mails/entwuerfe/{reply['id']}/freigeben", json={})
    out = box.post(f"/api/mails/entwuerfe/{reply['id']}/senden").json()
    assert out["status"] == "gesendet" and out["sent_via"] == "smtp"
    assert sent[0]["From"] == "buero@nordlicht.example" and sent[0]["In-Reply-To"] == "<abnahme-1@kunde.example>"
    assert "X-Unsent" not in sent[0]


def test_drafts_are_private(box, client, core):
    d = draft(box, art="antwort", mail_id=mail_id(box, "Präsentation für Montag"))
    make_user(box, {"email": "mia@nordlicht.example", "name": "Mia Kühn", "password": "Mia-Passwort-2026"})
    mia = login_as(client.app, {"email": "mia@nordlicht.example", "password": "Mia-Passwort-2026"})
    assert mia.get(f"/api/mails/entwuerfe/{d['id']}").status_code == 404
    assert mia.get("/api/mails/entwuerfe").json()["items"] == []
    assert mia.post(f"/api/mails/entwuerfe/{d['id']}/freigeben", json={}).status_code == 404
    info = mia.get("/api/mails/entwurf-modell").json()
    assert info["may_switch"] is False


# --- Posteingang ---------------------------------------------------------------------------------------------------
def test_inbox_views_accounts_sorting_and_seen(box, core):
    facets = box.get("/api/mails/facetten").json()
    views = {v["id"]: v for v in facets["views"]}
    assert views[""]["total"] == 6 and views["ungelesen"]["total"] == 6
    assert views["newsletter"]["total"] == 1 and views["anhang"]["total"] == 1 and views["rechnung"]["total"] == 2
    accounts = {a["label"]: a for a in facets["accounts"]}
    assert accounts["robin@nordlicht.example"]["total"] == 3 and sum(a["total"] for a in facets["accounts"]) == 6
    unread = box.get("/api/mails/liste", params={"ansicht": "ungelesen"}).json()
    assert unread["total"] == 6 and unread["unseen"] == 6
    lea = mail_id(box, "Präsentation für Montag")
    detail = box.get(f"/api/mails/mail/{lea}").json()  # Lesen markiert als gelesen
    assert detail["seen"] == 1 and any(t["subject"] == "Termin Abnahme" for t in detail["thread"]) is False
    assert box.get("/api/mails/liste", params={"ansicht": "ungelesen"}).json()["total"] == 5
    box.post("/api/mails/gelesen", json={"ids": [lea], "gelesen": False})
    assert box.get("/api/mails/liste", params={"ansicht": "ungelesen"}).json()["total"] == 6
    assert box.post("/api/mails/gelesen", json={"alle": True}).json()["geaendert"] == 6
    assert box.post("/api/mails/gelesen", json={}).status_code == 422
    by_sender = [m["from_name"] for m in box.get("/api/mails/liste", params={"sortierung": "absender"}).json()["items"]]
    assert by_sender == sorted(by_sender, key=str.lower)
    oldest = box.get("/api/mails/liste", params={"sortierung": "alt"}).json()["items"]
    assert oldest[0]["ts"] <= oldest[-1]["ts"]
    acc = box.get("/api/mails/liste", params={"konto": "robin@nordlicht.example"}).json()
    assert acc["total"] == 3
    sender = box.get("/api/mails/liste", params={"absender": "anna.berg@kunde.example"}).json()
    assert [m["subject"] for m in sender["items"]] == ["Rückfrage zum Vertrag"]


# --- Chat und Telegram ---------------------------------------------------------------------------------------------
def test_chat_tool_drafts_and_approval_needs_new_yes(box, core):
    from aegis.agent import tools

    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    conv = "conv-mail"
    core.db.x("INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
              (conv, user["id"], "Mails", 1.0, 1.0))
    ctx = tools.ToolContext(core=core, user=user, conversation_id=conv)
    run = lambda **kw: asyncio.run(tools.TOOLS_BY_NAME["mail_entwurf"].handler(ctx, **kw))  # noqa: E731

    def say(text: str) -> None:
        core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                  (conv, "user", text, 2.0))

    say("Antworte bitte Lea auf die Präsentation, kurz, sag zu")
    out = run(mail="Lea Präsentation", anweisung="sag zu", ton="kurz")
    assert out["an"] == ["Lea Sommer <lea.sommer@nordlicht.example>"] and out["text"].startswith("Hallo Lea,")
    assert "Am " not in out["text"] and "NICHT gesendet" in out["hinweis"] and out["link"].endswith(
        f"/#/mails/entwurf/{out['entwurf_id']}")
    assert out["geschrieben_von"] == "API · mistral-large-latest" and "im_mailprogramm_oeffnen" not in out
    listed = run(action="anzeigen")
    assert [e["entwurf_id"] for e in listed["entwuerfe"]] == [out["entwurf_id"]]
    # Freigeben: erst Rückfrage, das Modell darf nicht selbst bestätigen
    ask = run(action="freigeben", entwurf_id=out["entwurf_id"], bestaetigung=True)
    assert "freigegeben" not in json.dumps(ask, ensure_ascii=False).lower() or "frage" in json.dumps(ask).lower()
    assert core.db.val("SELECT status FROM mail_drafts WHERE id = ?", (out["entwurf_id"],)) == "entwurf"
    say("Ja, gib frei")
    released = run(action="freigeben", entwurf_id=out["entwurf_id"], bestaetigung=True)
    assert released["status"] == "Freigegeben" and released["im_mailprogramm_oeffnen"].startswith("mailto:")
    assert "NICHT gesendet" in released["hinweis"]
    blocked = run(action="senden", entwurf_id=out["entwurf_id"])
    assert "Firmenpostfach" in blocked["fehler"]
    new = run(art="neu", an="brandt@kunde.example", anweisung="Neuer Termin am 3.12.")
    assert new["art"] == "Neue Mail" and new["betreff"] == "Neuer Termin"
    changed = run(action="aendern", entwurf_id=new["entwurf_id"], text="Hallo Herr Brandt,\n\nbis bald.")
    assert changed["text"] == "Hallo Herr Brandt,\n\nbis bald."
    gone = run(action="verwerfen", entwurf_id=new["entwurf_id"])
    assert "verworfen" in gone["erledigt"]


def test_lean_local_chat_loads_mail_tools_for_drafting():
    from aegis.agent import lean

    assert "E-Mails" in lean.triggered("Formulier mir eine Antwort auf Annas Nachricht vor")
    assert "E-Mails" in lean.triggered("Kannst du das an Tom weiterleiten?")


def test_telegram_draft_command(config, tmp_path, monkeypatch):
    from aegis.db import now as db_now
    from aegis.mail import abruf
    from aegis.security import hash_password
    from tests.conftest import standalone_core
    from tests.test_telegram import FakeTelegram, update

    monkeypatch.setenv("HOME", str(tmp_path))
    tg = FakeTelegram()
    mistral = FakeMistral()
    core = standalone_core(config, httpx.MockTransport(lambda r: mistral(r) if r.url.host == "api.mistral.ai" else tg(r)))
    core.config.drop_dir = str(tmp_path / "Ægis")
    root = mf.build_apple(tmp_path)
    try:
        core.db.x("INSERT INTO users(email, name, password_hash, role, created_at, telegram_chat_id) VALUES(?,?,?,?,?,?)",
                  ("robin@firma.de", "Robin Falk", hash_password("Sehr-Geheim-2026"), "admin", db_now(), "111"))
        for key, value in {"telegram_bot_token": "TEST-TOKEN", "telegram_enabled": "1", "mistral_api_key": "k",
                           "mail_ai_enabled": "0", "public_base_url": "https://aegis.example"}.items():
            core.set(key, value)
        user = core.db.one("SELECT * FROM users WHERE email = 'robin@firma.de'")

        async def scenario():
            await core.telegram.start(poll=False)
            abruf.create_source(core, user, "apple", str(root))
            await abruf.run_user(core, user)
            await core.telegram.handle_update(update("/mails entwurf Präsentation – sag zu"))
            await core.telegram.handle_update(update("/mails entwuerfe"))
            await core.telegram.handle_update(update("/mails entwurf Gibtsnicht"))

        asyncio.run(scenario())
        texts = tg.texts
        assert texts[0].startswith("Ægis: Entwurf (API · ministral-14b-2512) – nicht gesendet.")  # Standard seit 0.56
        assert "An: Lea Sommer <lea.sommer@nordlicht.example>" in texts[0] and "Hallo Lea," in texts[0]
        assert "sag zu." in texts[0] and "/#/mails/entwurf/" in texts[0]
        assert "Offene E-Mail-Entwürfe: 1" in texts[1] and "AW: Präsentation für Montag" in texts[1]
        assert "Keine Mail zu „Gibtsnicht“" in texts[2]
    finally:
        core.close()


def test_mailto_encodes_everything():
    row = {"to_addrs": json.dumps(["Anna Berg <anna@x.example>", "b@y.example"]), "cc_addrs": "[]",
           "subject": "AW: Preis & Termin?", "body": "Zeile 1\nZeile 2 – äöü"}
    url = entwurf.mailto(row)
    assert url.startswith("mailto:anna@x.example,b@y.example?subject=AW%3A%20Preis%20%26%20Termin%3F&body=")
    assert unquote(url.split("body=")[1]) == "Zeile 1\r\nZeile 2 – äöü"
