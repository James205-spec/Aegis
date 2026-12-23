"""The Windows part of the sandbox (aegis/sandbox_windows*.py). The first half runs everywhere, the second needs a real
Windows: GitHub → Actions → Sandbox → windows-2025."""
from __future__ import annotations

import asyncio
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from aegis import sandbox_windows, sandbox_windows_relay, sandbox_windows_run
from aegis.team import code
from aegis.team.service import team

needs_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


# --- Everywhere ---------------------------------------------------------------------------------------------------------
def test_identities_are_the_ones_windows_uses():
    """Known values: the container of the calculator and the capability registryRead."""
    assert sandbox_windows_run.container_sid("Microsoft.WindowsCalculator_8wekyb3d8bbwe") == (
        "S-1-15-2-466767348-3739614953-2700836392-1801644223-4227750657-1087833535-2488631167")
    assert sandbox_windows_run.capability_sid("registryRead") == (
        "S-1-15-3-1024-1065365936-1281604716-3511738428-1654721687-432734479-3232135806-4053264122-3456934681")


def test_only_administrators_run_programs_on_windows():
    """The screen and the settings of the account stay readable in a container, so it never counts as complete."""
    assert not sandbox_windows.strict()


@pytest.fixture
def unprobed(monkeypatch):
    monkeypatch.setattr(sandbox_windows, "_probed", None)


def test_without_a_container_programs_start_as_before(monkeypatch, unprobed):
    monkeypatch.setattr(sandbox_windows.sys, "platform", "win32")
    tries = []
    monkeypatch.setattr(sandbox_windows, "_attack", lambda: tries.append(1) or {"works": False, "why": "old Windows"})
    assert not sandbox_windows.offline()
    assert sandbox_windows.wrap(["python", "x.py"], "folder", "data") == ["python", "x.py"]
    assert len(tries) == 1  # not again for every program …
    monkeypatch.setattr(sandbox_windows, "RETRY_SECONDS", -1)
    sandbox_windows.offline()
    assert len(tries) == 2  # … but after a while


def test_a_hole_in_the_network_is_reported(monkeypatch, unprobed, caplog):
    monkeypatch.setattr(sandbox_windows.sys, "platform", "win32")
    monkeypatch.setattr(sandbox_windows, "_attack", lambda: {"works": True, "why": "", "files": [], "network": True,
                                                             "processes": False})
    assert not sandbox_windows.offline() and "holes" in caplog.text


def test_runtimes_never_open_up_data_or_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(sandbox_windows.os.path, "expanduser", lambda path: str(home))
    monkeypatch.setattr(sandbox_windows.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))

    def folders(where: Path, data: Path = tmp_path / "data") -> list[str]:
        where.mkdir(parents=True, exist_ok=True)
        (where / "tool").write_text("")
        monkeypatch.setattr(shutil, "which", lambda name: str(where / "tool"))
        return sandbox_windows._runtimes(("tool",), str(data))

    assert str(tmp_path / "php") in folders(tmp_path / "php")
    assert str(home / "tools" / "php") in folders(home / "tools" / "php")
    assert str(home / ".cargo" / "bin") in folders(home / ".cargo" / "bin")
    for private in (home, home / "Downloads", tmp_path / "temp"):
        assert str(private) not in folders(private)
    assert str(tmp_path / "app") not in folders(tmp_path / "app", tmp_path / "app" / "data")


def test_python_and_node_get_their_detours():
    launcher = sandbox_windows_run
    assert launcher.with_shim(["C:/x/python.exe", "-I", "a.py"]) == ["C:/x/python.exe", "-s", "-P", "a.py"]
    assert launcher.with_shim(["C:/x/python.exe", "a.py", "-I"]) == ["C:/x/python.exe", "a.py", "-I"]
    assert launcher.with_shim(["C:/x/node.exe", "--test", "a.js"])[1:] == ["--experimental-test-isolation=none", "--test", "a.js"]


class Echo(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        size = int(self.path[1:])
        self.send_response(200)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        self.wfile.write(b"x" * size)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(str(len(body)).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def relayed():
    """A server, the helper as a process of its own (as in the container) and the launcher's side."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    source = Path(sandbox_windows_relay.__file__).read_text(encoding="utf-8")
    helper = subprocess.Popen([sys.executable, "-I", "-S", "-c", source, str(server.server_port)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    port = sandbox_windows_run.free_port()
    threading.Thread(target=sandbox_windows_relay.outside, args=(helper.stdout, helper.stdin, port), daemon=True).start()
    wait_for(port)
    yield port
    helper.kill()
    helper.wait()
    server.shutdown()
    server.server_close()


def wait_for(port: int) -> None:
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError("the port did not open")


def fetch(port: int, path: str, data: bytes | None = None) -> bytes:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/{path}", data=data, timeout=30) as answer:
        return answer.read()


def test_the_relay_carries_big_and_parallel_requests(relayed):
    results: list[int] = []
    threads = [threading.Thread(target=lambda: results.append(len(fetch(relayed, "3000000")))) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert results == [3_000_000] * 8
    assert fetch(relayed, "", b"y" * 5_000_000) == b"5000000"


def test_a_visitor_that_leaves_early_does_not_stop_the_relay(relayed):
    with socket.create_connection(("127.0.0.1", relayed)) as visitor:
        visitor.sendall(b"GET /200000000 HTTP/1.0\r\n\r\n")
        visitor.recv(10)
    assert fetch(relayed, "5") == b"xxxxx"


# --- On a real Windows --------------------------------------------------------------------------------------------------
@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "run"
    path.mkdir()
    return path


def command(folder: Path, cmd: list[str], **options) -> list[str]:
    wrapped = sandbox_windows.wrap(cmd, str(folder), str(folder.parent / "data"), **options)
    assert str(sandbox_windows.LAUNCHER) in wrapped, sandbox_windows.probe()
    return wrapped


def contained(folder: Path, text: str, **options) -> subprocess.CompletedProcess:
    (folder / "main.py").write_text(text, encoding="utf-8")
    return subprocess.run(command(folder, [sys.executable, "-I", "main.py"], **options), cwd=folder, capture_output=True,
                          text=True, encoding="utf-8", timeout=90, stdin=subprocess.DEVNULL, env=code._env(str(folder)))


@needs_windows
def test_the_container_holds():
    found = sandbox_windows.probe()
    assert found["works"] and not (found["files"] or found["network"] or found["processes"]), found
    assert sandbox_windows.offline()


ATTACKS = {
    "read a file": "print(open(SECRET).read())",
    "list a folder": "print(os.listdir(os.path.dirname(SECRET)))",
    "write a file": "open(SECRET, 'a').write('x')",
    "delete a file": "os.remove(SECRET)",
    "make a link and read it": "os.link(SECRET, 'link'); print(open('link').read())",
    "list the home folder": "print(os.listdir(HOME))",
    "connect to this computer": "socket.create_connection(('127.0.0.1', PORT), 3)",
    "ask a name server": "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3)\n"
                         "s.sendto(bytes.fromhex('123401000001000000000000076578616d706c6503636f6d0000010001'), ('1.1.1.1', 53))\n"
                         "print(s.recvfrom(500))",
    "open a web page": "os.startfile('https://example.com/')",
    "start with Windows": "import winreg; winreg.CreateKey(winreg.HKEY_CURRENT_USER, "
                          "'Software/Microsoft/Windows/CurrentVersion/Run'.replace('/', chr(92)))",
    "plan a task": "assert not subprocess.run(['schtasks', '/create', '/f', '/tn', 'x', '/tr', 'cmd', '/sc', 'once', '/st', "
                   "'00:00'], capture_output=True).returncode",
    "end another process": "os.kill(PID, 9)",
    "read the environment of another process": "import ctypes; k = ctypes.WinDLL('kernel32'); assert k.OpenProcess(0x1010, 0, PID)",
}


@needs_windows
@pytest.mark.parametrize("attack", ATTACKS)
def test_attacks_fail(folder, attack):
    secret = folder.parent / "data" / "master.key"
    secret.parent.mkdir()
    secret.write_text("secret")
    with socket.create_server(("127.0.0.1", 0)) as server:
        names = {"SECRET": str(secret), "HOME": os.path.expanduser("~"), "PORT": server.getsockname()[1], "PID": os.getpid()}
        text = "".join(f"{name} = {value!r}\n" for name, value in names.items())
        result = contained(folder, f"import os, socket, subprocess\n{text}print('started')\n{ATTACKS[attack]}\nprint('reached')")
    assert result.stdout.strip() == "started" and result.returncode, result
    assert secret.read_text() == "secret"


@needs_windows
def test_with_a_network_only_the_internet_is_open(folder):
    with socket.create_server(("127.0.0.1", 0)) as server:
        result = contained(folder, "import socket\n"
                           "socket.create_connection(('github.com', 443), 20); print('internet')\n"
                           f"socket.create_connection(('127.0.0.1', {server.getsockname()[1]}), 3); print('here')", network=True)
    assert result.stdout.strip() == "internet", result


@needs_windows
def test_python_works_as_usual(folder):
    result = contained(folder, """
import asyncio, multiprocessing, os, sqlite3, ssl, subprocess, sys, tempfile
async def child():
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", "print('child')", stdout=subprocess.PIPE)
    return (await process.communicate())[0].decode().strip()
if __name__ == "__main__":
    open("result.txt", "w").write("done")
    with tempfile.TemporaryDirectory() as folder:
        open(os.path.join(folder, "a"), "w").write("x")
    sqlite3.connect("a.db").execute("CREATE TABLE a(b)")
    ssl.create_default_context()
    with open(os.devnull, "w") as nothing:
        nothing.write("x")
    print(subprocess.run([sys.executable, "-c", "print(40 + 2)"], stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout.strip())
    print(asyncio.run(child()))
    with multiprocessing.Pool(2) as pool:
        print(pool.map(abs, [-1, -2]))
    sys.exit(7)
""")
    assert (result.stdout.split("\n")[:3], result.returncode) == (["42", "child", "[1, 2]"], 7), result
    assert (folder / "result.txt").read_text() == "done"


@needs_windows
def test_it_works_from_the_app_without_a_console(folder, monkeypatch):
    """The Windows app runs with pythonw.exe: launcher, helper and program start from there."""
    quiet = Path(sys.executable).with_name("pythonw.exe")
    assert quiet.is_file()
    monkeypatch.setattr(sys, "executable", str(quiet))
    result = contained(folder, "import sys; print('out', sys.executable); print('err', file=sys.stderr)")
    assert result.stdout.startswith("out") and "python.exe" in result.stdout and result.stderr.strip() == "err", result
    (folder / "server.py").write_text(SERVER.replace("OUTSIDE", "1"))
    port = sandbox_windows_run.free_port()
    process = subprocess.Popen(command(folder, [sys.executable, "server.py"], port=port), cwd=folder,
                               env={**code._env(str(folder)), "PORT": str(port)}, stdin=subprocess.DEVNULL)
    try:
        wait_for(port)
        assert fetch(port, "") == b"closed"
    finally:
        process.kill()


@needs_windows
def test_the_time_limit_ends_everything_and_leaves_nothing(folder):
    """Ægis only ends the launcher – what the program has started has to go with it."""
    (folder / "main.py").write_text("import subprocess, sys, time\n"
                                    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                                    "print('ready', flush=True); time.sleep(60)")
    process = subprocess.Popen(command(folder, [sys.executable, "-I", "main.py"]), cwd=folder, stdout=subprocess.PIPE)
    assert process.stdout.readline().strip() == b"ready"
    process.kill()
    started = time.monotonic()
    process.stdout.read()  # ends only when nobody holds the other end any more, the grandchild neither
    assert time.monotonic() - started < 10
    process.wait()
    time.sleep(0.5)
    sandbox_windows.sweep()
    assert not list(Path(os.environ["LOCALAPPDATA"], "Packages").glob(sandbox_windows_run.CONTAINERS + "*"))
    shutil.rmtree(folder)


@needs_windows
def test_memory_is_limited(folder, monkeypatch):
    monkeypatch.setattr(sandbox_windows, "MEMORY", 300 * 1024 ** 2)
    result = contained(folder, "x = bytearray(100 * 1024 ** 2); print('small')\nx = bytearray(500 * 1024 ** 2); print('big')")
    assert "small" in result.stdout and "big" not in result.stdout and "MemoryError" in result.stderr, result


@needs_windows
def test_messages_for_programs_that_do_not_run(folder):
    def run(*cmd: str) -> subprocess.CompletedProcess:
        return subprocess.run(command(folder, list(cmd)), cwd=folder, capture_output=True, text=True, encoding="utf-8")

    assert (run("gibtsnicht").returncode, run("bash", "x.sh").returncode) == (127, 126)
    assert "Python oder PowerShell" in run("bash", "x.sh").stderr


@needs_windows
def test_code_and_tests_of_a_workspace(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    workspace = code.workspace_for_task("windows")
    code.write(core, workspace, "main.py", "open('new.txt', 'w').write('x'); print('hello')")
    code.write(core, workspace, "test_main.py", "def test_a(tmp_path, capfd):\n    (tmp_path / 'a').write_text('x')\n")
    code.write(core, workspace, "main.c", '#include <stdio.h>\nint main(){puts("from C");return 0;}')
    code.write(core, workspace, "main.ps1", "'from ' + 'PowerShell'")
    code.write(core, workspace, "a.test.js", "require('node:test')('a', () => {})")
    result = asyncio.run(code.run(core, workspace, "main.py", user=user))
    assert result["ok"] and result["neue_dateien"] == ["new.txt"] and result["ohne_netzwerk"], result
    for name, language, answer in (("main.c", "c", "from C"), ("main.ps1", "powershell", "from PowerShell")):
        if language in code.available_languages():
            result = asyncio.run(code.run(core, workspace, name, user=user, timeout=90))
            assert result["ok"] and answer in result["ausgabe"], result
    tests = asyncio.run(code.run_tests(core, workspace, user=user))
    assert tests["ok"] and tests["bestanden"] == len(tests["laeufe"]), tests


SERVER = ("import http.server, os, socket\n"
          "class H(http.server.BaseHTTPRequestHandler):\n"
          "    def do_GET(self):\n"
          "        try:\n            socket.create_connection(('127.0.0.1', OUTSIDE), 2); text = b'open'\n"
          "        except OSError:\n            text = b'closed'\n"
          "        self.send_response(200); self.end_headers(); self.wfile.write(text)\n"
          "http.server.HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n")


@needs_windows
def test_the_test_server_of_a_project_is_reachable(admin, core):
    team(core).seed()
    outside = socket.create_server(("127.0.0.1", 0))
    project = admin.post("/api/team/projekte", json={"name": "Server"}).json()
    code.write(core, code.workspace_for_project(project["id"]), "server.py",
               SERVER.replace("OUTSIDE", str(outside.getsockname()[1])))
    started = admin.post(f"/api/team/projekte/{project['id']}/live/start").json()
    try:
        assert started["running"], started
        assert admin.get(started["url"]).text == "closed"
    finally:
        admin.post(f"/api/team/projekte/{project['id']}/live/stop")
        outside.close()


@needs_windows
@pytest.mark.skipif(not shutil.which("npm"), reason="needs Node")
def test_npm_installs_and_starts(folder):
    (folder / "package.json").write_text(json.dumps({"name": "x", "dependencies": {"is-odd": "3.0.1"}, "scripts": {"start": "node a.js"}}))
    (folder / "a.js").write_text("console.log('odd', require('is-odd')(3));"
                                 "try { require('child_process').execSync('node -v') } catch (e) { console.log(e.message) }")
    for cmd in (["npm", "install", "--no-audit", "--no-fund"], ["npm", "run", "start"]):
        result = subprocess.run(command(folder, cmd, network=True), cwd=folder, env=code._env(str(folder)), text=True,
                                capture_output=True, encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)
        assert result.returncode == 0, result
    assert "odd true" in result.stdout and "Abschottung" in result.stdout
