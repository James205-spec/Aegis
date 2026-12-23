"""Programs of the AI team and of users: kept away from the data of Ægis (aegis/sandbox.py)."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys

import pytest

from aegis import sandbox
from aegis.team import code, live, projects
from aegis.team.service import team

from .conftest import EMPLOYEE, login_as, make_user

needs_sandbox = pytest.mark.skipif(not sandbox.strict(), reason="this system can't isolate programs completely")
needs_landlock = pytest.mark.skipif(sandbox.abi() < sandbox.STRICT_ABI, reason="needs Landlock of Linux 6.12 or newer")


@pytest.fixture(autouse=True)
def seeded(admin, core):
    team(core).seed()


@pytest.fixture
def employee(admin, core):
    user = make_user(admin, EMPLOYEE)
    return {"client": login_as(admin.app, EMPLOYEE), "user": core.user_by_id(user["id"])}


def run(core, text: str, user: dict, name: str = "main.py") -> dict:
    ws = code.workspace_for_task("sandbox")
    code.write(core, ws, name, text)
    return asyncio.run(code.run(core, ws, name, user=user))


@needs_sandbox
@pytest.mark.parametrize("attack", [
    "print(open('{data}/master.key').read())",
    "import os; print(os.listdir('{data}'))",
    "open('{data}/neu.txt', 'w').write('x'); print('master')",
    "import os; os.truncate('{data}/aegis.db', 0); print('master')",
    "import os; os.remove('{data}/master.key'); print('master')",
    "print(open('/proc/{pid}/environ').read(), 'master')",
    "import os; os.kill({pid}, 0); print('master')",
    "import socket; socket.create_connection(('127.0.0.1', {port}), 2); print('master')",
])
def test_a_program_reaches_neither_data_nor_server(core, employee, attack):
    import socket

    data = core.config.data_dir
    (data / "master.key").write_text("master-geheim")
    size = (data / "aegis.db").stat().st_size
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        text = attack.format(data=data.as_posix(), pid=os.getpid(), port=server.getsockname()[1])
        result = run(core, text, employee["user"])
    assert not result["ok"] and "master" not in result["ausgabe"], result
    assert (data / "master.key").read_text() == "master-geheim" and (data / "aegis.db").stat().st_size >= size
    assert not (data / "neu.txt").exists()


@needs_sandbox
def test_a_program_still_works_in_its_own_folder(core, employee):
    result = run(core, "import json, sqlite3, ssl, tempfile, subprocess, sys\n"
                       "open('a.txt', 'w').write('fertig')\n"
                       "tempfile.TemporaryFile().write(b'x')\n"
                       "print(subprocess.run([sys.executable, '-c', 'print(40 + 2)'], capture_output=True, text=True).stdout)",
                 employee["user"])
    assert result["ok"] and "42" in result["ausgabe"] and result["neue_dateien"] == ["a.txt"], result
    assert result["ohne_netzwerk"]


@pytest.mark.skipif(os.name != "posix", reason="links")
def test_a_link_to_a_secret_is_not_collected(core, tmp_path):
    """The program may not read the key – so Ægis must not read it for the program either."""
    secret = tmp_path / "geheim"
    secret.mkdir()
    (secret / "master.key").write_text("master-geheim")
    folder = tmp_path / "lauf"
    folder.mkdir()
    (folder / "link.txt").symlink_to(secret / "master.key")
    (folder / "ordner").symlink_to(secret)
    os.link(secret / "master.key", folder / "hart.txt")
    (folder / "echt.txt").write_text("darf")
    assert code.collect(core, "t-link", str(folder), {}) == ["echt.txt"]
    # A folder that is swapped for a link after it was listed
    assert code._read_plain(folder / "ordner" / "master.key", str(folder.resolve()), 1000) is None


def test_without_a_sandbox_only_administrators_run_code(admin, core, employee, monkeypatch):
    monkeypatch.setattr(sandbox, "strict", lambda: False)
    with pytest.raises(code.CodeError, match="nur Administratoren"):
        run(core, "print(1)", employee["user"])
    with pytest.raises(code.CodeError, match="nur Administratoren"):
        asyncio.run(code.run_tests(core, code.workspace_for_task("sandbox"), user=None))
    assert run(core, "print(1)", core.db.one("SELECT * FROM users WHERE role = 'admin'"))["ok"]

    client = employee["client"]
    project = client.post("/api/team/projekte", json={"name": "Meins"}).json()
    code.write(core, code.workspace_for_project(project["id"]), "index.html", "<h1>Hallo</h1>")
    assert client.post(f"/api/team/projekte/{project['id']}/live/start").status_code == 200  # static: nothing runs
    assert client.patch(f"/api/team/projekte/{project['id']}", json={"command": "python -c 1"}).status_code == 200
    # Whose code it is counts, not who presses the button
    for who in (client, admin):
        refused = who.post(f"/api/team/projekte/{project['id']}/live/start")
        assert refused.status_code >= 400 and "Administratoren" in refused.json()["detail"]
    assert live.running(project["id"]) is None


SERVER = ("import os, socket\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
          "def probe(what):\n"
          "    try:\n        what()\n        return 'offen'\n"
          "    except OSError:\n        return 'zu'\n"
          "class H(BaseHTTPRequestHandler):\n"
          "    def do_GET(self):\n"
          "        text = probe(lambda: open('DATA/master.key').read()) + ' ' + \\\n"
          "            probe(lambda: socket.create_connection(('127.0.0.1', OUTSIDE), 2))\n"
          "        self.send_response(200); self.end_headers(); self.wfile.write(text.encode())\n"
          "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n")


@needs_sandbox
def test_test_server_of_an_employee_listens_but_sees_nothing(admin, core, employee):
    import socket

    (core.config.data_dir / "master.key").write_text("master-geheim")
    client = admin  # the process belongs to the event loop of this client: sign in there as the employee
    assert client.post("/api/auth/login", json={k: EMPLOYEE[k] for k in ("email", "password")}).json()["role"] == "mitarbeiter"
    project = client.post("/api/team/projekte", json={"name": "Server"}).json()
    workspace = code.workspace_for_project(project["id"])
    outside = socket.create_server(("127.0.0.1", 0))
    code.write(core, workspace, "server.py", SERVER.replace("DATA", core.config.data_dir.as_posix())
               .replace("OUTSIDE", str(outside.getsockname()[1])))
    started = client.post(f"/api/team/projekte/{project['id']}/live/start").json()
    try:
        assert started["running"], started
        assert client.get(started["url"]).text == "zu zu"
    finally:
        client.post(f"/api/team/projekte/{project['id']}/live/stop")
        outside.close()
    code.write(core, workspace, "package.json", '{"scripts": {"start": "node x.js"}, "dependencies": {"x": "1"}}')
    refused = client.post(f"/api/team/projekte/{project['id']}/live/start")
    assert refused.status_code >= 400 and "npm install" in refused.json()["detail"]


@needs_landlock
def test_the_launcher_refuses_to_start_unprotected(tmp_path):
    broken = subprocess.run([sys.executable, "-I", "-S", str(sandbox.LAUNCHER), "{}", "echo", "ungeschützt"],
                            capture_output=True, text=True)
    assert broken.returncode == 126 and "ungeschützt" not in broken.stdout


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_macos_and_windows_bring_their_own_part(monkeypatch, system):
    """Everybody only talks to aegis/sandbox.py, which passes the question on."""
    import types

    part = types.ModuleType(f"aegis.{sandbox.BACKENDS[system]}")
    part.strict = part.offline = lambda: True
    part.wrap = lambda cmd, folder, data_dir, *, programs=(), network=False, port=None: ["box", *cmd, *programs]
    monkeypatch.setattr(sandbox.sys, "platform", system)
    monkeypatch.setitem(sys.modules, part.__name__, part)
    assert sandbox.strict() and sandbox.offline()
    assert sandbox.wrap(["node", "x.js"], "/a", "/b", programs=("npm",)) == ["box", "node", "x.js", "npm"]
    # Without the module nothing is isolated, and nobody claims it
    monkeypatch.delitem(sys.modules, part.__name__)
    monkeypatch.setitem(sandbox.BACKENDS, system, "sandbox_missing")
    monkeypatch.setattr(sandbox, "abi", lambda: 0)
    assert not sandbox.strict() and sandbox.wrap(["node"], "/a", "/b", port=1) == ["node"]


@pytest.mark.skipif(os.name != "posix", reason="shell script")
def test_tools_never_open_up_the_data_folder(tmp_path, monkeypatch):
    """A tool that lies next to the data (or a virtual environment around it) must not make the data readable."""
    root = tmp_path / "programm"
    (root / "bin").mkdir(parents=True)
    (root / "data").mkdir()
    tool = root / "bin" / "werkzeug"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(root / "bin"))
    assert str(root) not in sandbox._readable(("werkzeug",), str(root / "data"))
    assert "/etc" not in sandbox._readable((), str(root / "data"))
    (tmp_path / ".local" / "bin").mkdir(parents=True)  # ~/.local/share holds keyrings and data of other programs
    tool.rename(tmp_path / ".local" / "bin" / "werkzeug")
    monkeypatch.setenv("PATH", str(tmp_path / ".local" / "bin"))
    folders = sandbox.tool_folders(("werkzeug",), str(root / "data"))
    assert str(tmp_path / ".local" / "bin") in folders and str(tmp_path / ".local") not in folders


def test_unpacking_stops_at_the_limit(core, admin):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for n in range(40):
            archive.writestr(f"app/datei{n}.txt", b"0" * 1_900_000)
    project = projects.create(core, core.db.one("SELECT * FROM users WHERE role = 'admin'"), "Riesig")
    with pytest.raises(code.CodeError, match="größer"):
        code.import_zip(core, code.workspace_for_project(project["id"]), buffer.getvalue())
