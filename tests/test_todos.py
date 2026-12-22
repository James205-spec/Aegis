"""Aufgaben unter Mitarbeitenden und die Rollenaufteilung dabei."""
from __future__ import annotations

from .conftest import EMPLOYEE, MANAGER, login_as, make_user

ERIK = {"name": "Erik Einkauf", "email": "erik@firma.de", "password": "Einkauf-Geheim-26"}


def _team(admin):
    max_ = make_user(admin, EMPLOYEE)
    lea = make_user(admin, MANAGER, "manager")
    erik = make_user(admin, ERIK)
    return max_, lea, erik, login_as(admin.app, EMPLOYEE), login_as(admin.app, MANAGER), login_as(admin.app, ERIK)


def test_create_assign_and_notify(admin):
    max_, lea, erik, max_c, lea_c, erik_c = _team(admin)
    todo = lea_c.post("/api/todos", json={"title": "Messestand buchen", "assignee_id": max_["id"],
                                          "due_date": "2026-12-01", "priority": "hoch"}).json()
    assert todo["assignee_name"] == "Max Mitarbeiter" and todo["creator_name"] == "Lea Leitung"
    assert todo["status"] == "offen" and todo["priority"] == "hoch" and todo["due_date"] == "2026-12-01"

    notes = max_c.get("/api/notifications").json()
    assert notes["unread"] == 1 and "Messestand buchen" in notes["items"][0]["text"]
    max_c.post("/api/notifications/read")
    assert max_c.get("/api/notifications").json()["unread"] == 0
    assert erik_c.get("/api/notifications").json()["unread"] == 0


def test_employees_see_only_their_own_todos(admin):
    max_, lea, erik, max_c, lea_c, erik_c = _team(admin)
    own = max_c.post("/api/todos", json={"title": "Eigene Aufgabe"}).json()
    for_erik = max_c.post("/api/todos", json={"title": "Für Erik", "assignee_id": erik["id"]}).json()
    lea_c.post("/api/todos", json={"title": "Nur Leitung"})

    assert {t["title"] for t in max_c.get("/api/todos").json()} == {"Eigene Aufgabe", "Für Erik"}
    assert {t["title"] for t in erik_c.get("/api/todos").json()} == {"Für Erik"}
    assert {t["title"] for t in max_c.get("/api/todos", params={"scope": "meine"}).json()} == {"Eigene Aufgabe"}
    # Teamleitung und Administratoren sehen alles
    assert len(lea_c.get("/api/todos").json()) == 3
    assert len(admin.get("/api/todos").json()) == 3
    # Fremde Aufgaben sind weder lesbar noch änderbar
    assert erik_c.patch(f"/api/todos/{own['id']}", json={"status": "erledigt"}).status_code == 404
    assert erik_c.get(f"/api/todos/{own['id']}/comments").status_code == 404
    assert erik_c.patch(f"/api/todos/{for_erik['id']}", json={"status": "in_arbeit"}).status_code == 200


def test_status_flow_and_completion_notice(admin):
    max_, lea, erik, max_c, lea_c, erik_c = _team(admin)
    todo = lea_c.post("/api/todos", json={"title": "Bericht", "assignee_id": max_["id"]}).json()
    done = max_c.patch(f"/api/todos/{todo['id']}", json={"status": "erledigt"}).json()
    assert done["status"] == "erledigt" and done["completed_at"]
    assert any("erledigt" in n["text"] for n in lea_c.get("/api/notifications").json()["items"])
    reopened = max_c.patch(f"/api/todos/{todo['id']}", json={"status": "offen"}).json()
    assert reopened["completed_at"] is None
    assert max_c.patch(f"/api/todos/{todo['id']}", json={"status": "quatsch"}).status_code == 422
    assert max_c.patch(f"/api/todos/{todo['id']}", json={"due_date": "morgen"}).status_code == 422
    assert max_c.patch(f"/api/todos/{todo['id']}", json={"due_date": ""}).json()["due_date"] is None


def test_comments_and_delete_permissions(admin):
    max_, lea, erik, max_c, lea_c, erik_c = _team(admin)
    todo = max_c.post("/api/todos", json={"title": "Abstimmen", "assignee_id": erik["id"]}).json()
    comment = erik_c.post(f"/api/todos/{todo['id']}/comments", json={"text": "Bin dran"}).json()
    assert comment["user_name"] == "Erik Einkauf"
    assert [c["text"] for c in max_c.get(f"/api/todos/{todo['id']}/comments").json()] == ["Bin dran"]
    assert max_c.get("/api/todos").json()[0]["comment_count"] == 1
    assert erik_c.post(f"/api/todos/{todo['id']}/comments", json={"text": "  "}).status_code == 422

    assert erik_c.delete(f"/api/todos/{todo['id']}").status_code == 403  # nur zugewiesen, nicht Ersteller
    assert lea_c.delete(f"/api/todos/{todo['id']}").status_code == 200   # Teamleitung darf
    assert max_c.get("/api/todos").json() == []


def test_validation(admin):
    assert admin.post("/api/todos", json={"title": "  "}).status_code == 422
    assert admin.post("/api/todos", json={"title": "x", "assignee_id": 999}).status_code == 422
    assert admin.post("/api/todos", json={"title": "x", "priority": "mega"}).status_code == 422
    assert admin.get("/api/todos").status_code == 200
