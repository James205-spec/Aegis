"""Neue Konnektoren 0.76.0 (2026-12-10).

Jeder Dienst wird nachgestellt: Die Tests prüfen, dass Ægis die richtige Adresse, Anmeldung und den richtigen Körper
schickt, dass die Antwort schlank beim Modell ankommt und dass schreibende Aktionen erst nach Rückfrage laufen."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs

import httpx
import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.tresor import connectors

from .conftest import ADMIN

CALLS: list[dict] = []

_DAV = """<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">
<d:response><d:href>/remote.php/dav/files/robin/Dokumente/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype>
<d:getlastmodified>Wed, 09 Dec 2026 10:00:00 GMT</d:getlastmodified></d:prop></d:propstat></d:response>
<d:response><d:href>/remote.php/dav/files/robin/Dokumente/Angebote/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype>
<d:getlastmodified>Tue, 08 Dec 2026 10:00:00 GMT</d:getlastmodified></d:prop></d:propstat></d:response>
<d:response><d:href>/remote.php/dav/files/robin/Dokumente/Notiz%20Polarstern.md</d:href><d:propstat><d:prop><d:resourcetype/>
<d:getcontentlength>42</d:getcontentlength><d:getcontenttype>text/markdown</d:getcontenttype>
<d:getlastmodified>Mon, 07 Dec 2026 10:00:00 GMT</d:getlastmodified></d:prop></d:propstat></d:response>
</d:multistatus>"""


def _handler(request: httpx.Request) -> httpx.Response:  # noqa: C901 – ein Dienst je Zweig
    host, path, method = request.url.host, request.url.path, request.method
    kind = request.headers.get("content-type", "")
    body: object = None
    if request.content:
        if kind.startswith("application/json"):
            body = json.loads(request.content)
        elif kind.startswith("application/x-www-form-urlencoded"):
            body = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        else:
            body = request.content.decode(errors="replace")
    CALLS.append({"host": host, "path": path, "raw": request.url.raw_path.decode(), "method": method, "query": dict(request.url.params), "body": body,
                  "headers": {k.lower(): v for k, v in request.headers.items()}})
    auth = request.headers.get("authorization", "")
    if host.endswith("logic.azure.com") or host == "chat.firma.de":
        return httpx.Response(202)
    if host == "matrix.firma.de":
        if auth != "Bearer syt_aegis_token":
            return httpx.Response(401, json={"errcode": "M_UNKNOWN_TOKEN", "error": "Unbekanntes Token"})
        if path.endswith("/joined_rooms"):
            return httpx.Response(200, json={"joined_rooms": ["!team:matrix.firma.de"]})
        if "/send/m.room.message/" in path:
            return httpx.Response(200, json={"event_id": "$abc"})
        if path.endswith("/messages"):
            return httpx.Response(200, json={"chunk": [{"sender": "@anna:matrix.firma.de", "type": "m.room.message",
                                                        "content": {"body": "Lieferung ist da"}, "origin_server_ts": 1}]})
    if host == "signal.local":
        if path == "/v1/about":
            return httpx.Response(200, json={"versions": ["v1", "v2"], "mode": "json-rpc"})
        if path == "/v2/send":
            return httpx.Response(201, json={"timestamp": "1765400000"})
    if host == "ntfy.sh":
        return httpx.Response(200, json={"id": "x1", "time": 1765400000, "topic": body.get("topic") if isinstance(body, dict) else ""})
    if host == "api.pushover.net":
        ok = isinstance(body, dict) and body.get("token") == "azGDORePK8gMaC0QOYAMyEEuzJnyUi"
        return httpx.Response(200 if ok else 400, json={"status": 1 if ok else 0, "request": "r1",
                                                        **({} if ok else {"errors": ["application token is invalid"]})})
    if host == "api.twilio.com":
        if path.endswith("/Messages.json") and method == "POST":
            return httpx.Response(201, json={"sid": "SM1", "status": "queued", "to": body["To"], "price": None})
        return httpx.Response(200, json={"friendly_name": "Ægis", "status": "active", "sid": "AC123"})
    if host == "api.brevo.com":
        if path == "/v3/account":
            return httpx.Response(200, json={"email": "info@firma.de", "companyName": "Nordlicht", "plan": [{"type": "free"}]})
        return httpx.Response(201, json={"messageId": "<m1@brevo>"})
    if host == "mastodon.social":
        if path.endswith("verify_credentials"):
            return httpx.Response(200, json={"acct": "aegis", "display_name": "Ægis", "followers_count": 12,
                                             "statuses_count": 3, "note": "x" * 900})
        if path.endswith("/statuses"):
            return httpx.Response(200, json={"id": "11", "url": "https://mastodon.social/@aegis/11", "visibility": "public"})
    if host == "cloud.firma.de":
        if auth != "Basic " + base64.b64encode(b"robin:app-pw-12345").decode():
            return httpx.Response(401)
        if method == "PROPFIND":
            return httpx.Response(207, content=_DAV.encode(), headers={"content-type": "application/xml"})
        if method == "GET" and path.endswith(".md"):
            return httpx.Response(200, text="# Polarstern\nAngebot bis Freitag.", headers={"content-type": "text/markdown"})
        if method == "GET":
            return httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"})
        if method == "MKCOL":
            return httpx.Response(405)  # gibt es schon
        if method == "PUT":
            return httpx.Response(201)
    if host == "paperless.local":
        if auth != "Token pl-token-123":
            return httpx.Response(401, json={"detail": "Ungültiges Token."})
        if path == "/api/tags/":
            return httpx.Response(200, json={"results": [{"id": 1, "name": "Rechnung", "document_count": 41, "color": "#f00"}]})
        if path == "/api/documents/":
            return httpx.Response(200, json={"results": [{"id": 7, "title": "Stadtwerke Kiel Abrechnung 2026",
                                                          "created": "2026-11-02", "correspondent": 3, "tags": [1],
                                                          "content": "lang " * 500}]})
    if host == "api.lexware.io":
        if path == "/v1/profile":
            return httpx.Response(200, json={"companyName": "Nordlicht GmbH", "organizationId": "o1", "created": {}})
        if path == "/v1/voucherlist":
            return httpx.Response(200, json={"content": [{"id": "v1", "voucherType": "invoice", "voucherNumber": "RE-1042",
                                                          "voucherDate": "2026-11-20", "dueDate": "2026-12-04",
                                                          "contactName": "Polarstern GmbH", "totalAmount": 1190.0,
                                                          "openAmount": 1190.0, "currency": "EUR",
                                                          "voucherStatus": "overdue", "archived": False}]})
    if host == "my.sevdesk.de":
        if auth != "sev-token-abc":
            return httpx.Response(401, json={"error": {"message": "Authentication required"}})
        return httpx.Response(200, json={"objects": [{"id": "1", "name": "Polarstern GmbH", "customerNumber": "1001",
                                                      "category": {"id": 3}}]})
    if host == "nordlicht.pipedrive.com":
        if path == "/api/v2/deals/search":
            return httpx.Response(200, json={"success": True, "data": {"items": [{"result_score": 1.2, "item": {
                "id": 5, "title": "Polarstern Wartung", "value": 4800, "currency": "EUR", "status": "open",
                "person": {"name": "Hanna W."}}}]}})
        if path == "/api/v2/deals" and method == "GET":
            return httpx.Response(200, json={"success": True, "data": [{"id": 5, "title": "Polarstern Wartung", "value": 4800,
                                                                        "currency": "EUR", "status": "open"}]})
        if path == "/api/v2/deals":
            return httpx.Response(200, json={"success": True, "data": {"id": 6, **body}})
    if host == "shop.firma.de":
        return httpx.Response(200, json=[{"number": "1007", "status": "processing", "total": "59.90", "currency": "EUR",
                                          "date_created": "2026-12-09", "billing": {"first_name": "Lukas", "last_name": "B."},
                                          "line_items": [{"x": 1}] * 30}])
    if host == "firma.atlassian.net":
        if path == "/rest/api/3/myself":
            return httpx.Response(200, json={"displayName": "Robin", "emailAddress": "ich@firma.de", "avatarUrls": {}})
        if path == "/rest/api/3/search/jql":
            return httpx.Response(200, json={"issues": [{"key": "WEB-42", "fields": {
                "summary": "Kontaktformular hängt", "status": {"name": "In Arbeit"}, "priority": {"name": "Hoch"}}}]})
        if path == "/rest/api/3/issue":
            return httpx.Response(201, json={"key": "WEB-43", "self": "https://firma.atlassian.net/rest/api/3/issue/1043"})
    if host == "api.linear.app":
        query = (body or {}).get("query", "")
        if "teams" in query:
            return httpx.Response(200, json={"data": {"teams": {"nodes": [{"id": "t-1", "key": "ENG", "name": "Technik"}]}}})
        if "issueCreate" in query:
            if not body["variables"]["t"].startswith("t-"):
                return httpx.Response(200, json={"errors": [{"message": "Argument Validation Error"}]})
            return httpx.Response(200, json={"data": {"issueCreate": {"success": True, "issue": {
                "identifier": "ENG-12", "url": "https://linear.app/x/issue/ENG-12"}}}})
    if host == "gitlab.com":
        if path.startswith("/api/v4/projects/") and path.endswith("/issues"):
            return httpx.Response(200, json=[{"iid": 3, "title": "Login langsam", "author": {"username": "kai"},
                                              "created_at": "2026-12-01", "web_url": "https://gitlab.com/nl/web/-/issues/3"}])
        return httpx.Response(200, json=[{"path_with_namespace": "nl/web", "open_issues_count": 1,
                                          "last_activity_at": "2026-12-09", "web_url": "https://gitlab.com/nl/web"}])
    if host == "app.asana.com":
        return httpx.Response(200, json={"data": [{"gid": "120", "name": "Nordlicht", "resource_type": "workspace"}]})
    if host in ("api-free.deepl.com", "api.deepl.com"):
        if path == "/v2/usage":
            return httpx.Response(200, json={"character_count": 1200, "character_limit": 500000})
        return httpx.Response(200, json={"translations": [{"detected_source_language": "DE", "text": "Delivery arrives Tuesday"}]})
    return httpx.Response(404, json={"message": f"unbekannt: {host}{path}"})


@pytest.fixture
def svc(admin, core):
    core.http_transport = httpx.MockTransport(_handler)
    CALLS.clear()
    assert admin.post("/api/tresor/entsperren", json={"password": ADMIN["password"]}).status_code == 200
    return admin


def _make(client, kind: str, values: dict, name: str | None = None) -> dict:
    response = client.post("/api/tresor/konnektoren", json={"type": kind, "values": values, **({"name": name} if name else {})})
    assert response.status_code == 200, response.text
    return response.json()


def _check(client, made: dict) -> dict:
    return client.post(f"/api/tresor/konnektoren/{made['id']}/pruefen").json()


def _do(client, made: dict, action: str, params: dict | None = None):
    return client.post(f"/api/tresor/konnektoren/{made['id']}/ausfuehren", json={"action": action, "params": params or {}})


def test_catalog_grew_and_every_connector_has_icon_category_and_valid_actions():
    import re
    from pathlib import Path

    assert len(connectors.CATALOG) >= 39
    icons = set(re.findall(r"^  ([a-z0-9]+): \{", (Path(__file__).parent.parent / "aegis/web/js/brand-icons.js").read_text(), re.M))
    for spec in connectors.CATALOG:
        assert spec["icon"] in icons, spec["type"]
        assert spec["category"] in connectors.CATEGORIES, spec["type"]
        ids = [a["id"] for a in spec["actions"]]
        assert len(ids) == len(set(ids)), spec["type"]
        assert spec.get("test") in (None, *ids), spec["type"]
        for action in spec["actions"]:
            assert action.get("http") or spec.get("mail") or spec.get("webdav") or spec.get("webhook") or spec.get("rest") \
                or spec["type"] == "kalender", (spec["type"], action["id"])
    for new in ("teams", "mattermost", "matrix", "signal", "ntfy", "pushover", "twilio", "brevo", "mastodon", "nextcloud",
                "paperless", "lexware", "sevdesk", "pipedrive", "woocommerce", "jira", "linear", "gitlab", "asana", "deepl"):
        assert new in connectors.CATALOG_BY_TYPE, new
    assert all("http" not in a for spec in connectors.catalog_public() for a in spec["actions"])


def test_teams_and_mattermost_post_messages(svc, core):
    teams = _make(svc, "teams", {"webhook": "https://prod-12.westeurope.logic.azure.com/workflows/abc?sig=XyZ987secret"})
    out = _do(svc, teams, "nachricht", {"text": "Server-Update fertig"})
    assert out.status_code == 200, out.text
    card = CALLS[-1]["body"]["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert card["content"]["body"][0]["text"] == "Server-Update fertig"
    assert "XyZ987secret" not in json.dumps(svc.get("/api/tresor").json())
    mm = _make(svc, "mattermost", {"webhook": "https://chat.firma.de/hooks/xyz"})
    _do(svc, mm, "nachricht", {"text": "Hallo Team"})
    assert CALLS[-1]["body"] == {"text": "Hallo Team", "username": "Ægis"}


def test_matrix_rooms_send_with_unique_txn_and_read(svc, core):
    made = _make(svc, "matrix", {"url": "https://matrix.firma.de/", "token": "syt_aegis_token",
                                 "room": "!team:matrix.firma.de"})
    assert _check(svc, made)["status"] == "ok"
    _do(svc, made, "nachricht", {"text": "eins"})
    first = CALLS[-1]["path"]
    _do(svc, made, "nachricht", {"text": "zwei"})
    assert CALLS[-1]["method"] == "PUT" and CALLS[-1]["body"] == {"msgtype": "m.text", "body": "zwei"}
    assert first.startswith("/_matrix/client/v3/rooms/!team:matrix.firma.de/send/m.room.message/")
    assert first != CALLS[-1]["path"], "jede Nachricht braucht eine eigene Transaktions-ID"
    read = _do(svc, made, "lesen", {"anzahl": 5}).json()["ergebnis"]
    assert read == [{"sender": "@anna:matrix.firma.de", "content.body": "Lieferung ist da", "origin_server_ts": 1}]
    assert CALLS[-1]["query"] == {"dir": "b", "limit": "5"}


def test_signal_ntfy_pushover_twilio(svc, core):
    sig = _make(svc, "signal", {"url": "http://signal.local:8080", "number": "+4915112345678"})
    assert _check(svc, sig)["status"] == "ok"
    _do(svc, sig, "senden", {"an": "+4917099999999", "text": "Bin gleich da"})
    assert CALLS[-1]["body"] == {"message": "Bin gleich da", "number": "+4915112345678", "recipients": ["+4917099999999"]}

    ntfy = _make(svc, "ntfy", {"topic": "aegis-7f3k9"})
    _do(svc, ntfy, "mitteilung", {"text": "Training fertig", "titel": "Feintuning"})
    assert CALLS[-1]["body"] == {"topic": "aegis-7f3k9", "message": "Training fertig", "title": "Feintuning", "priority": 3}
    assert "authorization" not in CALLS[-1]["headers"], "ohne Token keine leere Anmeldung"

    po = _make(svc, "pushover", {"user_key": "uQiRzpo4DXghDmr9QzzfQu27cmVRsG", "app_token": "falsch"})
    assert _check(svc, po)["status"] == "fehler"
    svc.put(f"/api/tresor/konnektoren/{po['id']}", json={"values": {"app_token": "azGDORePK8gMaC0QOYAMyEEuzJnyUi"}})
    assert _check(svc, po)["status"] == "ok"
    _do(svc, po, "mitteilung", {"text": "Rechnung bezahlt"})
    assert CALLS[-1]["body"] == {"message": "Rechnung bezahlt", "token": "azGDORePK8gMaC0QOYAMyEEuzJnyUi",
                                 "user": "uQiRzpo4DXghDmr9QzzfQu27cmVRsG"}
    assert CALLS[-1]["headers"]["content-type"].startswith("application/x-www-form-urlencoded")

    tw = _make(svc, "twilio", {"account_sid": "AC123", "auth_token": "tw-secret", "from_number": "+4915735990000"})
    assert _check(svc, tw)["status"] == "ok"
    assert CALLS[-1]["path"] == "/2010-04-01/Accounts/AC123.json"
    sms = _do(svc, tw, "sms", {"an": "+4917011111111", "text": "Termin morgen 9 Uhr"}).json()["ergebnis"]
    assert sms == {"sid": "SM1", "status": "queued", "to": "+4917011111111"}
    assert CALLS[-1]["body"] == {"To": "+4917011111111", "From": "+4915735990000", "Body": "Termin morgen 9 Uhr"}
    assert CALLS[-1]["headers"]["authorization"] == "Basic " + base64.b64encode(b"AC123:tw-secret").decode()


def test_brevo_and_mastodon(svc, core):
    br = _make(svc, "brevo", {"key": "xkeysib-123", "sender_email": "info@firma.de"})
    assert _check(svc, br)["status"] == "ok" and CALLS[-1]["headers"]["api-key"] == "xkeysib-123"
    _do(svc, br, "email_senden", {"an": "anna@kunde.de", "betreff": "Angebot", "text": "Anbei das Angebot."})
    assert CALLS[-1]["body"] == {"sender": {"email": "info@firma.de", "name": "Ægis"}, "to": [{"email": "anna@kunde.de"}],
                                 "subject": "Angebot", "textContent": "Anbei das Angebot."}
    md = _make(svc, "mastodon", {"url": "https://mastodon.social", "token": "mast-tok"})
    checked = svc.post(f"/api/tresor/konnektoren/{md['id']}/ausfuehren", json={"action": "ich"}).json()
    assert checked["ergebnis"] == {"acct": "aegis", "display_name": "Ægis", "followers_count": 12, "statuses_count": 3}
    _do(svc, md, "posten", {"text": "Neue Version ist da"})
    assert CALLS[-1]["body"] == {"status": "Neue Version ist da", "visibility": "public", "language": "de"}


def test_nextcloud_lists_reads_and_files_stay_inside(svc, core):
    made = _make(svc, "nextcloud", {"url": "https://cloud.firma.de", "username": "robin", "app_password": "app-pw-12345"})
    assert _check(svc, made)["status"] == "ok"
    listing = _do(svc, made, "dateien", {"ordner": "Dokumente"}).json()["ergebnis"]
    assert [e["name"] for e in listing["eintraege"]] == ["Angebote/", "Notiz Polarstern.md"]
    assert listing["eintraege"][1]["groesse"] == 42 and CALLS[-1]["headers"]["depth"] == "1"
    text = _do(svc, made, "lesen", {"pfad": "Dokumente/Notiz Polarstern.md"}).json()["ergebnis"]
    assert text["text"].startswith("# Polarstern") and CALLS[-1]["raw"].endswith("/Dokumente/Notiz%20Polarstern.md")
    pdf = _do(svc, made, "lesen", {"pfad": "Dokumente/Vertrag.pdf"}).json()["ergebnis"]
    assert "text" not in pdf and pdf["hinweis"].startswith("Keine Textdatei")
    saved = _do(svc, made, "ablegen", {"pfad": "Ægis/Bericht.md", "text": "Hallo"}).json()["ergebnis"]
    assert saved == {"abgelegt": True, "pfad": "Ægis/Bericht.md", "neu": True}
    assert CALLS[-1]["method"] == "PUT" and CALLS[-1]["body"] == "Hallo"
    for bad in ("../andere/geheim.txt", "Dokumente/../../x"):
        assert _do(svc, made, "lesen", {"pfad": bad}).status_code == 422, bad


def test_paperless_search_and_token_prefix(svc, core):
    made = _make(svc, "paperless", {"url": "http://paperless.local:8000/", "token": "pl-token-123"})
    assert _check(svc, made)["status"] == "ok"
    hits = _do(svc, made, "suchen", {"suche": "Stadtwerke"}).json()["ergebnis"]
    assert hits[0]["title"] == "Stadtwerke Kiel Abrechnung 2026" and "content" not in hits[0]
    assert CALLS[-1]["query"]["query"] == "Stadtwerke" and CALLS[-1]["headers"]["authorization"] == "Token pl-token-123"


def test_lexware_and_sevdesk_bookkeeping_read_only(svc, core):
    lx = _make(svc, "lexware", {"key": "lx-key"})
    assert _check(svc, lx)["status"] == "ok"
    open_items = _do(svc, lx, "belege").json()["ergebnis"]
    assert open_items[0]["voucherNumber"] == "RE-1042" and "archived" not in open_items[0]
    assert CALLS[-1]["query"]["voucherType"] == "invoice" and CALLS[-1]["query"]["voucherStatus"] == "open,overdue"
    assert not any(a.get("write") for a in connectors.CATALOG_BY_TYPE["lexware"]["actions"])
    sev = _make(svc, "sevdesk", {"token": "sev-token-abc"})
    assert _check(svc, sev)["status"] == "ok" and CALLS[-1]["headers"]["authorization"] == "sev-token-abc"
    assert not any(a.get("write") for a in connectors.CATALOG_BY_TYPE["sevdesk"]["actions"])


def test_pipedrive_search_nested_pick_and_domain_cleanup(svc, core):
    made = _make(svc, "pipedrive", {"firma": "https://nordlicht.pipedrive.com/", "token": "pd-token"})
    assert json.loads(core.db.val("SELECT config FROM connectors WHERE id = ?", (made["id"],)))["firma"] == "nordlicht"
    assert _check(svc, made)["status"] == "ok" and CALLS[-1]["headers"]["x-api-token"] == "pd-token"
    hits = _do(svc, made, "suchen", {"suche": "Polarstern"}).json()["ergebnis"]
    assert hits == [{"item.id": 5, "item.title": "Polarstern Wartung", "item.value": 4800, "item.currency": "EUR",
                     "item.status": "open", "item.person.name": "Hanna W."}]
    _do(svc, made, "deal_anlegen", {"titel": "Neuer Wartungsvertrag", "wert": 1200})
    assert CALLS[-1]["body"] == {"title": "Neuer Wartungsvertrag", "value": 1200, "currency": "EUR"}


def test_woocommerce_basic_auth_and_slim_orders(svc, core):
    made = _make(svc, "woocommerce", {"url": "https://shop.firma.de", "consumer_key": "ck_1", "consumer_secret": "cs_2"})
    assert _check(svc, made)["status"] == "ok"
    assert CALLS[-1]["path"] == "/wp-json/wc/v3/orders"
    assert CALLS[-1]["headers"]["authorization"] == "Basic " + base64.b64encode(b"ck_1:cs_2").decode()
    orders = _do(svc, made, "bestellungen").json()["ergebnis"]
    assert orders == [{"number": "1007", "status": "processing", "total": "59.90", "currency": "EUR",
                       "date_created": "2026-12-09", "billing.first_name": "Lukas", "billing.last_name": "B."}]


def test_jira_linear_gitlab(svc, core):
    jira = _make(svc, "jira", {"site": "https://firma.atlassian.net/", "email": "ich@firma.de", "token": "atl-tok"})
    assert _check(svc, jira)["status"] == "ok"
    assert CALLS[-1]["headers"]["authorization"] == "Basic " + base64.b64encode(b"ich@firma.de:atl-tok").decode()
    found = _do(svc, jira, "suchen").json()["ergebnis"]
    assert found[0]["key"] == "WEB-42" and "currentUser()" in CALLS[-1]["query"]["jql"]
    _do(svc, jira, "anlegen", {"projekt": "WEB", "titel": "Captcha einbauen", "typ": "Aufgabe"})
    assert CALLS[-1]["body"] == {"fields": {"project": {"key": "WEB"}, "summary": "Captcha einbauen",
                                            "issuetype": {"name": "Aufgabe"}}}

    lin = _make(svc, "linear", {"key": "lin_api_123"})
    assert _check(svc, lin)["status"] == "ok" and CALLS[-1]["headers"]["authorization"] == "lin_api_123"
    bad = _do(svc, lin, "issue_anlegen", {"team": "falsch", "titel": "Test"})
    assert bad.status_code == 422 and "Argument Validation Error" in bad.json()["detail"]
    good = _do(svc, lin, "issue_anlegen", {"team": "t-1", "titel": "Dark Mode"}).json()["ergebnis"]
    assert good == {"success": True, "issue.identifier": "ENG-12", "issue.url": "https://linear.app/x/issue/ENG-12"}

    gl = _make(svc, "gitlab", {"token": "glpat-1"})
    assert _check(svc, gl)["status"] == "ok" and CALLS[-1]["headers"]["private-token"] == "glpat-1"
    _do(svc, gl, "issues", {"projekt": "nl/web"})
    assert CALLS[-1]["raw"].startswith("/api/v4/projects/nl%2Fweb/issues")


def test_asana_and_deepl(svc, core):
    asana = _make(svc, "asana", {"token": "asana-pat"})
    assert _check(svc, asana)["status"] == "ok"
    deepl = _make(svc, "deepl", {"key": "dl-key:fx"})
    assert _check(svc, deepl)["status"] == "ok"
    assert CALLS[-1]["host"] == "api-free.deepl.com" and CALLS[-1]["headers"]["authorization"] == "DeepL-Auth-Key dl-key:fx"
    out = _do(svc, deepl, "uebersetzen", {"text": "Lieferung kommt Dienstag", "ziel": "EN-GB"}).json()["ergebnis"]
    assert out == [{"detected_source_language": "DE", "text": "Delivery arrives Tuesday"}]
    assert CALLS[-1]["body"] == {"text": ["Lieferung kommt Dienstag"], "target_lang": "EN-GB"}
    assert connectors.CATALOG_BY_TYPE["deepl"]["actions"][0].get("write") is None, "Übersetzen schreibt nichts nach außen"


def test_new_write_actions_ask_first_via_chat_tool(svc, core):
    import asyncio

    made = _make(svc, "signal", {"url": "http://signal.local:8080", "number": "+4915112345678"}, name="Signal Handy")
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    ctx = ToolContext(core=core, user=user, channel="web", conversation_id="c-neu")
    core.db.x("INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES(?,?,?,?,?)",
              ("c-neu", user["id"], "Test", 0, 0))
    core.db.x("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
              ("c-neu", "user", "Schick Anna per Signal: bin gleich da", 0))
    CALLS.clear()
    ask = asyncio.run(TOOLS_BY_NAME["konnektor"].handler(ctx, aktion="ausfuehren", konnektor="Signal Handy", befehl="senden",
                                                         werte={"an": "+4917099999999", "text": "bin gleich da"}))
    assert ask.get("rueckfrage") and not CALLS, "ohne Bestätigung wird nichts verschickt"
    assert made["id"]


def test_imap_connector_goes_to_mail_code_not_http(svc, core, monkeypatch):
    """0.76.0: „E-Mail (IMAP/SMTP)“ lief ohne mail-Kennzeichen in den HTTP-Zweig und stürzte ab."""
    seen = {}

    def fake(conf, action, params):
        seen.update(conf=conf, action=action)
        return {"emails": [], "anzahl": 0}

    monkeypatch.setattr(connectors, "_mail_sync", fake)
    made = _make(svc, "email", {"email": "ich@gmx.de", "imap_host": "imap.gmx.net", "smtp_host": "mail.gmx.net",
                                "password": "gmx-pw"})
    assert _check(svc, made)["status"] == "ok"
    assert seen["action"] == "posteingang" and seen["conf"]["imap"] == "imap.gmx.net" and seen["conf"]["gmail"] is False
