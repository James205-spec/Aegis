"""Without a login nobody fills the memory or the disk of the server (aegis/bodylimit.py), and nobody guesses passwords."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from aegis import attempts, bodylimit, security

from .conftest import ADMIN, EMPLOYEE, login_as, make_kb, make_user

BIG = bodylimit.SMALL + 1000


def chunks(size: int):
    """Without Content-Length: the size only shows as the data arrives."""
    for _ in range(0, size, 65536):
        yield b"a" * 65536


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/auth/setup", "/api/conversations", "/api/sync/pair",
                                  "/api/sync/changes", "/api/lokal/knoten/poll", "/api/lokal/scanner/x",
                                  "/api/sicherung/wiederherstellen", "/api/team/live/x/9999999999/falsch/"])
def test_without_a_login_large_requests_are_refused(admin, path):
    stranger = TestClient(admin.app)
    headers = {"Content-Type": "application/json", "Authorization": "Aegis-Sync x:y"}
    assert stranger.post(path, content=b"a" * BIG, headers=headers).status_code == 413
    # Some endpoints refuse before they read anything
    assert stranger.post(path, content=chunks(BIG), headers=headers).status_code in (401, 403, 413, 422)


def test_the_size_counts_as_it_arrives(admin):
    login = TestClient(admin.app)
    headers = {"Content-Type": "application/json"}
    assert login.post("/api/auth/login", content=chunks(BIG), headers=headers).status_code == 413


def test_an_upload_without_a_login_is_not_even_stored(admin):
    kb = make_kb(admin, files={})
    files = [("files", ("gross.txt", b"Text " * 400_000))]
    assert TestClient(admin.app).post(f"/api/kb/{kb}/documents", files=files).status_code == 413
    assert TestClient(admin.app).post(f"/api/kb/{kb}/documents", files=files,
                                      cookies={"aegis_session": "erfunden"}).status_code == 413
    assert admin.post(f"/api/kb/{kb}/documents", files=files).status_code == 200


def test_the_message_follows_the_language(admin):
    answer = TestClient(admin.app).post("/api/auth/login", content=b"a" * BIG, headers={"X-Aegis-Lang": "en"})
    assert answer.json()["detail"] == "Too large – Ægis only accepts this much after signing in."


def test_json_is_limited_even_with_a_login(admin, monkeypatch):
    monkeypatch.setattr(bodylimit, "JSON", 2 * bodylimit.SMALL)
    body = b'{"title": "' + b"a" * (3 * bodylimit.SMALL) + b'"}'
    assert admin.post("/api/conversations", content=body, headers={"Content-Type": "application/json"}).status_code == 413


def test_overlong_input_is_not_a_password(admin, monkeypatch):
    called = []
    monkeypatch.setattr(security, "_hasher", type("H", (), {"verify": lambda *a: called.append(a)})())
    assert TestClient(admin.app).post("/api/auth/login", json={"email": ADMIN["email"], "password": "x" * 100_000}
                                      ).status_code == 422
    assert not security.verify_password("egal", "x" * 100_000) and not called


def test_many_guesses_at_once_count_as_well(admin, core):
    """Counting after the check would let all of them through."""
    def guess(n):
        return TestClient(admin.app).post("/api/auth/login", json={"email": ADMIN["email"], "password": f"falsch-{n}-xx"}
                                          ).status_code

    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(guess, range(24)))
    assert codes.count(401) == attempts.MAX_ATTEMPTS and codes.count(429) == 24 - attempts.MAX_ATTEMPTS


def test_changing_the_password_is_no_way_to_guess_it(admin):
    make_user(admin, EMPLOYEE)
    client = login_as(admin.app, EMPLOYEE)
    wrong = {"current_password": "geraten-123", "new_password": "Neues-Geheim-2027"}
    assert [client.post("/api/me/password", json=wrong).status_code for _ in range(6)] == [403] * 5 + [429]


def test_employees_do_not_see_names_of_closed_databases(admin):
    make_kb(admin, "Gehälter", roles=["admin"], files={})
    make_kb(admin, "Handbuch", files={})
    make_user(admin, EMPLOYEE)
    meta = login_as(admin.app, EMPLOYEE).get("/api/team/meta").json()
    assert [kb["name"] for kb in meta["kbs"]] == ["Handbuch"] and meta["connectors"]["connected"] == []
    assert {kb["name"] for kb in admin.get("/api/team/meta").json()["kbs"]} == {"Gehälter", "Handbuch"}
