"""Ersteinrichtung, Anmeldung, Sitzungen, Rollen."""
from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import ADMIN, EMPLOYEE, MANAGER, login_as, make_user


def test_first_start_requires_setup_and_creates_admin(client):
    status = client.get("/api/auth/status").json()
    assert status["setup_required"] is True and status["user"] is None
    assert client.get("/api/me").status_code == 401

    response = client.post("/api/auth/setup", json=ADMIN)
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert client.get("/api/me").json()["email"] == ADMIN["email"]
    assert client.get("/api/auth/status").json()["setup_required"] is False


def test_setup_works_only_once(admin):
    other = TestClient(admin.app)
    response = other.post("/api/auth/setup", json={**EMPLOYEE})
    assert response.status_code == 409


def test_setup_rejects_weak_password_and_bad_email(client):
    assert client.post("/api/auth/setup", json={**ADMIN, "password": "kurz"}).status_code == 422
    assert client.post("/api/auth/setup", json={**ADMIN, "email": "keine-mail"}).status_code == 422
    assert client.get("/api/auth/status").json()["setup_required"] is True


def test_login_with_email_and_password(admin):
    fresh = TestClient(admin.app)
    bad = fresh.post("/api/auth/login", json={"email": ADMIN["email"], "password": "Falsches-Passwort-1"})
    assert bad.status_code == 401
    unknown = fresh.post("/api/auth/login", json={"email": "niemand@firma.de", "password": "Falsches-Passwort-1"})
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == bad.json()["detail"]  # keine Auskunft, ob das Konto existiert

    ok = fresh.post("/api/auth/login", json={"email": ADMIN["email"].upper(), "password": ADMIN["password"]})
    assert ok.status_code == 200
    cookie = ok.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert fresh.get("/api/me").status_code == 200


def test_session_token_is_stored_only_as_hash(admin, core):
    token = admin.cookies.get("aegis_session")
    stored = [r["token_hash"] for r in core.db.q("SELECT token_hash FROM sessions")]
    assert token and token not in stored and len(stored[0]) == 64


def test_logout_ends_session(admin):
    assert admin.post("/api/auth/logout").status_code == 200
    assert admin.get("/api/me").status_code == 401


def test_lockout_after_repeated_failures(admin):
    fresh = TestClient(admin.app)
    for _ in range(5):
        assert fresh.post("/api/auth/login", json={"email": ADMIN["email"], "password": "x" * 12}).status_code == 401
    locked = fresh.post("/api/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]})
    assert locked.status_code == 429


def test_roles_restrict_admin_area(admin):
    make_user(admin, EMPLOYEE)
    make_user(admin, MANAGER, "manager")
    for data in (EMPLOYEE, MANAGER):
        user = login_as(admin.app, data)
        assert user.get("/api/users").status_code == 403
        assert user.get("/api/settings").status_code == 403
        assert user.put("/api/settings", json={"company_name": "Gekapert"}).status_code == 403
        assert user.get("/api/audit").status_code == 403
        assert user.post("/api/kb", json={"name": "Fremd"}).status_code == 403
        assert user.post("/api/users", json={**ADMIN, "email": "x@firma.de", "role": "admin"}).status_code == 403
        assert user.get("/api/colleagues").status_code == 200


def test_admin_manages_users(admin):
    user = make_user(admin, EMPLOYEE)
    assert user["role"] == "mitarbeiter"
    assert admin.post("/api/users", json={**EMPLOYEE}).status_code == 409  # doppelte E-Mail
    assert admin.post("/api/users", json={**MANAGER, "role": "kaiser"}).status_code == 422

    updated = admin.patch(f"/api/users/{user['id']}", json={"role": "manager", "department": "Vertrieb"}).json()
    assert updated["role"] == "manager" and updated["department"] == "Vertrieb"

    session = login_as(admin.app, EMPLOYEE)
    assert session.get("/api/me").status_code == 200
    admin.patch(f"/api/users/{user['id']}", json={"active": False})
    assert session.get("/api/me").status_code == 401  # Sitzung endet sofort
    blocked = TestClient(admin.app).post("/api/auth/login", json={"email": EMPLOYEE["email"],
                                                                  "password": EMPLOYEE["password"]})
    assert blocked.status_code == 401


def test_admin_resets_password(admin):
    user = make_user(admin, EMPLOYEE)
    assert admin.patch(f"/api/users/{user['id']}", json={"password": "kurz"}).status_code == 422
    assert admin.patch(f"/api/users/{user['id']}", json={"password": "Neues-Passwort-77"}).status_code == 200
    fresh = TestClient(admin.app)
    assert fresh.post("/api/auth/login", json={"email": EMPLOYEE["email"],
                                               "password": EMPLOYEE["password"]}).status_code == 401
    assert fresh.post("/api/auth/login", json={"email": EMPLOYEE["email"],
                                               "password": "Neues-Passwort-77"}).status_code == 200


def test_last_admin_cannot_be_removed(admin):
    me = admin.get("/api/me").json()
    assert admin.patch(f"/api/users/{me['id']}", json={"role": "mitarbeiter"}).status_code == 409
    assert admin.patch(f"/api/users/{me['id']}", json={"active": False}).status_code == 409


def test_change_own_password(admin):
    wrong = admin.post("/api/me/password", json={"current_password": "falsch", "new_password": "Ganz-Neu-2026!"})
    assert wrong.status_code == 403
    ok = admin.post("/api/me/password", json={"current_password": ADMIN["password"],
                                              "new_password": "Ganz-Neu-2026!"})
    assert ok.status_code == 200
    fresh = TestClient(admin.app)
    assert fresh.post("/api/auth/login", json={"email": ADMIN["email"],
                                               "password": "Ganz-Neu-2026!"}).status_code == 200


def test_self_registration_is_off_by_default(admin):
    fresh = TestClient(admin.app)
    assert fresh.post("/api/auth/register", json=EMPLOYEE).status_code == 403
    admin.put("/api/settings", json={"allow_registration": True})
    response = fresh.post("/api/auth/register", json=EMPLOYEE)
    assert response.status_code == 200 and response.json()["role"] == "mitarbeiter"


def test_cross_origin_writes_are_rejected(admin):
    response = admin.post("/api/auth/logout", headers={"Origin": "https://boese.example"})
    assert response.status_code == 403
    assert admin.get("/api/me").status_code == 200


def test_security_headers(client):
    response = client.get("/")
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_audit_log_records_logins(admin):
    TestClient(admin.app).post("/api/auth/login", json={"email": ADMIN["email"], "password": "Falsch-Falsch-1"})
    actions = [entry["action"] for entry in admin.get("/api/audit").json()]
    assert "setup" in actions and "login_failed" in actions and "settings_changed" in actions
