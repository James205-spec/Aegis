"""Server-Skills (2026-12-10)

Ein echter SSH-Server läuft dafür im Test (asyncssh, Passwort-Anmeldung, Befehle über die lokale Shell)."""
from __future__ import annotations

import asyncio
import json
import sys
import threading

import pytest

from aegis.agent.tools import TOOLS_BY_NAME, ToolContext
from aegis.terminal import fernbefehl, hosts

from .conftest import EMPLOYEE, login_as, make_user

asyncssh = pytest.importorskip("asyncssh")
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Test-Server nutzt /bin/sh")
PASSWORD = "Himbeere-2026"


class _Server(asyncssh.SSHServer):
    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return username == "pi" and password == PASSWORD


async def _handle(process):
    proc = await asyncio.create_subprocess_shell(process.command or "true", stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    process.stdout.write(out.decode())
    process.exit(proc.returncode)


@pytest.fixture(scope="module")
def ssh_server():
    """SSH-Server auf 127.0.0.1 in eigenem Thread: (port, Server-Schlüssel)."""
    loop = asyncio.new_event_loop()
    key = asyncssh.generate_private_key("ssh-ed25519")
    ready = threading.Event()
    info = {}

    async def start():
        server = await asyncssh.create_server(_Server, "127.0.0.1", 0, server_host_keys=[key], process_factory=_handle)
        info["port"] = server.sockets[0].getsockname()[1]
        info["server"] = server
        ready.set()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(start())
        loop.run_forever()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert ready.wait(10)
    yield info["port"], key
    loop.call_soon_threadsafe(loop.stop)


def _core(client):
    return client.app.state.core


def _admin_user(core):
    return dict(core.db.one("SELECT * FROM users WHERE role = 'admin'"))


def _host(admin, port, password=PASSWORD, name="Pi im Keller"):
    response = admin.post("/api/terminal/server", json={"name": name, "host": "127.0.0.1", "port": port,
                                                         "username": "pi", "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def _skill(admin, host_id, commands, **config):
    response = admin.post("/api/skills", json={"name": config.pop("name", "Pi prüfen"), "description": "Zustand des Pi",
                                               "kind": "server", "config": {"host_id": host_id, "commands": commands, **config}})
    assert response.status_code == 200, response.text
    return response.json()


def test_password_is_encrypted_and_never_returned(admin, ssh_server):
    port, _ = ssh_server
    core = _core(admin)
    host = _host(admin, port)
    assert host["has_password"] is True and "password" not in host
    stored = core.db.val("SELECT password FROM terminal_hosts WHERE id = ?", (host["id"],))
    assert stored.startswith("aes256gcm:v1:") and PASSWORD not in stored
    assert hosts.secret_of(core, host["id"]) == PASSWORD
    assert all("password" not in h for h in admin.get("/api/terminal/server").json())
    # leer lassen = behalten, forget_password = löschen
    admin.put(f"/api/terminal/server/{host['id']}", json={"name": host["name"], "host": "127.0.0.1", "port": port, "username": "pi"})
    assert hosts.secret_of(core, host["id"]) == PASSWORD
    admin.put(f"/api/terminal/server/{host['id']}", json={"name": host["name"], "host": "127.0.0.1", "port": port, "username": "pi", "forget_password": True})
    assert hosts.secret_of(core, host["id"]) == ""


def test_server_skill_runs_exactly_the_stored_commands(admin, ssh_server):
    port, _ = ssh_server
    core = _core(admin)
    host = _host(admin, port)
    skill = _skill(admin, host["id"], ["echo eins", "echo Hallo {name}", "printf '%s' {name} | wc -c"])
    assert skill["server"]["name"] == "Pi im Keller" and skill["steps"] == 3
    tool = TOOLS_BY_NAME["server_skill"]
    assert "befehl" not in json.dumps(tool.parameters), "das Werkzeug nimmt keinen Befehlstext an"
    ctx = ToolContext(core, _admin_user(core))
    assert tool.available(ctx)
    out = asyncio.run(tool.handler(ctx, skill=skill["slug"], werte={"name": "Robin"}))
    assert out["erfolgreich"], out
    assert [s["ausgabe"].strip() for s in out["schritte"]] == ["eins", "Hallo Robin", "5"]
    # Shell-Zeichen, Leerzeichen und Optionen als Wert: abgelehnt, nichts ausgeführt
    for bad in ("x; rm -rf ~", "$(id)", "-rf", "a b"):
        out = asyncio.run(tool.handler(ctx, skill=skill["slug"], werte={"name": bad}))
        assert "fehler" in out and "nicht erlaubt" in out["fehler"], bad
    out = asyncio.run(tool.handler(ctx, skill=skill["slug"]))
    assert "Es fehlen Werte für: name" in out["fehler"]
    # Schritte wählen geht nur, wenn der Skill es erlaubt – sonst laufen immer alle
    out = asyncio.run(tool.handler(ctx, skill=skill["slug"], schritte=[1], werte={"name": "x"}))
    assert [s["schritt"] for s in out["schritte"]] == [1, 2, 3]
    log = core.db.q("SELECT * FROM audit_log WHERE action = 'server_skill'")
    assert log and "Pi prüfen auf Pi im Keller" in log[-1]["detail"]


def test_steps_stop_on_error_and_load_skill(admin, ssh_server):
    port, _ = ssh_server
    core = _core(admin)
    host = _host(admin, port)
    skill = _skill(admin, host["id"], ["echo start", "exit 3", "echo nie"], mode="auswahl", name="Wartung")
    ctx = ToolContext(core, _admin_user(core))
    out = asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill="wartung"))
    assert not out["erfolgreich"] and [s["exit"] for s in out["schritte"]] == [0, 3] and out["nicht_ausgefuehrt"] == [3]
    out = asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill="wartung", schritte=[3, 1]))
    assert [s["schritt"] for s in out["schritte"]] == [3, 1] and out["erfolgreich"]
    out = asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill="wartung", schritte=[9]))
    assert "gibt es nicht" in out["fehler"]
    loaded = asyncio.run(TOOLS_BY_NAME["load_skill"].handler(ctx, slug="wartung"))
    assert "1. echo start" in loaded["anleitung"] and "Andere Befehle" in loaded["anleitung"]
    # Probelauf aus der Oberfläche
    response = admin.post(f"/api/skills/{skill['id']}/probelauf", json={"steps": [1]})
    assert response.status_code == 200 and response.json()["schritte"][0]["ausgabe"].strip() == "start"


def test_employees_only_when_allowed(admin, ssh_server):
    port, _ = ssh_server
    core = _core(admin)
    host = _host(admin, port)
    skill = _skill(admin, host["id"], ["echo ok"])
    make_user(admin, EMPLOYEE)
    worker = dict(core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],)))
    ctx = ToolContext(core, worker)
    assert not TOOLS_BY_NAME["server_skill"].available(ctx)
    out = asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill=skill["slug"]))
    assert "nur Admins" in out["fehler"]
    config = {**skill["config"], "everyone": True}
    admin.put(f"/api/skills/{skill['id']}", json={"name": skill["name"], "description": skill["description"], "config": config})
    assert TOOLS_BY_NAME["server_skill"].available(ctx)
    assert asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill=skill["slug"]))["erfolgreich"]
    # Mitarbeiter sehen keine Befehle und keine Server
    other = login_as(admin.app, EMPLOYEE)
    listed = next(s for s in other.get("/api/skills").json() if s["slug"] == skill["slug"])
    assert "config" not in listed and "server" not in listed
    assert other.post("/api/skills", json={"name": "x", "description": "y", "kind": "server", "config": config}).status_code == 403


def test_free_terminal_skill_is_off_and_guarded(admin, ssh_server, monkeypatch):
    port, _ = ssh_server
    core = _core(admin)
    host = _host(admin, port)
    user = _admin_user(core)
    free = TOOLS_BY_NAME["server_befehl"]
    terminal = next(s for s in admin.get("/api/skills").json() if s["slug"] == "terminal")
    assert terminal["kind"] == "terminal" and not terminal["enabled"], "kommt ausgeschaltet"
    assert not free.available(ToolContext(core, user))
    # Das Modell kann sich die freien Befehle nicht selbst einschalten
    out = asyncio.run(TOOLS_BY_NAME["manage_skills"].handler(ToolContext(core, user), action="aktivieren", skill="terminal"))
    assert "nur unter Skills & Tools" in out["fehler"]
    assert not core.db.val("SELECT enabled FROM skills WHERE slug = 'terminal'")
    # Admin schaltet ihn in der Oberfläche ein
    admin.put(f"/api/skills/{terminal['id']}", json={"name": terminal["name"], "description": terminal["description"],
                                                     "instructions": terminal["instructions"], "enabled": True,
                                                     "config": {"confirm": True}})
    ctx = ToolContext(core, user, channel="web", conversation_id="c1")
    assert free.available(ctx)
    assert not free.available(ToolContext(core, user, channel="telegram")), "nie über Telegram"
    worker = dict(core.db.one("SELECT * FROM users WHERE id = ?", (make_user(admin, EMPLOYEE)["id"],)))
    assert not free.available(ToolContext(core, worker))
    # Rückfrage vor jedem Befehl
    asked = asyncio.run(free.handler(ctx, server=host["alias"], befehl="echo frei"))
    assert asked["ausgefuehrt"] is False and "echo frei" in asked["rueckfrage"]
    # ohne Rückfrage (Einstellung) läuft er – auf dem Server und auf diesem Gerät
    admin.put(f"/api/skills/{terminal['id']}", json={"name": terminal["name"], "description": terminal["description"],
                                                     "instructions": terminal["instructions"], "enabled": True,
                                                     "config": {"confirm": False}})
    out = asyncio.run(free.handler(ctx, server=host["alias"], befehl="echo frei && whoami >/dev/null"))
    assert out["exit"] == 0 and out["ausgabe"].strip() == "frei" and out["server"] == "Pi im Keller"
    monkeypatch.setenv("AEGIS_GEHEIM_TEST", "nicht-zeigen")
    out = asyncio.run(free.handler(ctx, server="dieses-geraet", befehl="echo lokal; env | grep -c AEGIS_ || true"))
    assert out["ausgabe"].split() == ["lokal", "0"], "Ægis-Geheimnisse gehen nicht in die Umgebung"
    assert core.db.q("SELECT * FROM audit_log WHERE action = 'server_befehl'")


def test_changed_host_key_is_refused(admin, ssh_server):
    port, _ = ssh_server
    core = _core(admin)
    host = hosts.host_by_id(core, _host(admin, port)["id"])
    out = asyncio.run(fernbefehl.run_on_host(core, host, ["echo erst"]))
    assert out[0]["ausgabe"].strip() == "erst"
    known = fernbefehl.known_hosts_path(core)
    assert f"[127.0.0.1]:{port} ssh-ed25519" in known.read_text()
    other = asyncssh.generate_private_key("ssh-ed25519").export_public_key("openssh").decode()
    known.write_text(f"[127.0.0.1]:{port} {other}")
    with pytest.raises(Exception, match="Server-Schlüssel .* hat sich geändert"):
        asyncio.run(fernbefehl.run_on_host(core, host, ["echo nie"]))


def test_wrong_password_and_missing_server(admin, ssh_server):
    port, _ = ssh_server
    core = _core(admin)
    host = _host(admin, port, password="falsch")
    skill = _skill(admin, host["id"], ["echo x"])
    ctx = ToolContext(core, _admin_user(core))
    out = asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill=skill["slug"]))
    assert "abgelehnt" in out["fehler"]
    admin.delete(f"/api/terminal/server/{host['id']}")
    out = asyncio.run(TOOLS_BY_NAME["server_skill"].handler(ctx, skill=skill["slug"]))
    assert "nicht mehr gespeichert" in out["fehler"]
    bad = admin.post("/api/skills", json={"name": "x", "description": "y", "kind": "server", "config": {"host_id": "gibtsnicht", "commands": ["ls"]}})
    assert bad.status_code == 422 and "Server" in bad.json()["detail"]
    assert admin.post("/api/skills", json={"name": "x", "description": "y", "kind": "terminal", "config": {}}).status_code == 422
