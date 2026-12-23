"""The Windows part of the sandbox (aegis/sandbox_windows*.py). The first half runs everywhere, the second needs a real
Windows: GitHub → Actions → Sandbox → windows-2025."""
from __future__ import annotations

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

needs_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


# --- Everywhere ---------------------------------------------------------------------------------------------------------
def test_identities_are_the_ones_windows_uses():
    """Known values: the container of the calculator and the capability registryRead."""
    assert sandbox_windows_run.container_sid("Microsoft.WindowsCalculator_8wekyb3d8bbwe") == (
        "S-1-15-2-466767348-3739614953-2700836392-1801644223-4227750657-1087833535-2488631167")
    assert sandbox_windows_run.capability_sid("registryRead") == (
        "S-1-15-3-1024-1065365936-1281604716-3511738428-1654721687-432734479-3232135806-4053264122-3456934681")


def test_without_a_container_nothing_counts_as_closed(monkeypatch):
    monkeypatch.setattr(sandbox_windows.sys, "platform", "linux")
    sandbox_windows.probe.cache_clear()
    try:
        assert not sandbox_windows.strict() and not sandbox_windows.offline()
        assert sandbox_windows.wrap(["python", "x.py"], "folder", "data") == ["python", "x.py"]
    finally:
        sandbox_windows.probe.cache_clear()


@pytest.mark.parametrize("found", [{"files": True}, {"network": True}, {"processes": True}, {"works": False}])
def test_one_successful_attack_is_enough(monkeypatch, found):
    closed = {"works": True, "files": False, "network": False, "processes": False}
    monkeypatch.setattr(sandbox_windows, "probe", lambda data_dir="": closed)
    assert sandbox_windows.strict()
    monkeypatch.setattr(sandbox_windows, "probe", lambda data_dir="": {**closed, **found})
    assert not sandbox_windows.strict()


def test_runtimes_never_open_up_data_or_home(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox_windows.shutil, "which", lambda name: str(tmp_path / "tools" / name))
    monkeypatch.setattr(sandbox_windows.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    assert str(tmp_path / "tools") in sandbox_windows._runtimes(("node",), str(tmp_path / "data"))
    assert str(tmp_path / "tools") not in sandbox_windows._runtimes(("node",), str(tmp_path / "tools" / "data"))
    monkeypatch.setattr(sandbox_windows.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    assert str(tmp_path) not in sandbox_windows._runtimes(("node",), str(tmp_path / "data"))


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


def contained(folder: Path, code: str, data: Path | str = "", **options) -> subprocess.CompletedProcess:
    (folder / "main.py").write_text(code, encoding="utf-8")
    cmd = sandbox_windows.wrap([sys.executable, "-I", "main.py"], str(folder), str(data), **options)
    assert str(sandbox_windows.LAUNCHER) in cmd, sandbox_windows.probe()
    return subprocess.run(cmd, cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=90,
                          stdin=subprocess.DEVNULL)


@needs_windows
def test_the_container_holds():
    assert sandbox_windows.strict() and sandbox_windows.offline(), sandbox_windows.probe()


EXPLORE = r'''
import os, sys, json, subprocess, traceback, tempfile, socket
def t(name, f):
    try: print(name, '->', repr(f())[:300])
    except BaseException as e: print(name, '!!', type(e).__name__, str(e)[:300])
import winreg
def reg(root, path):
    k = winreg.OpenKey(root, path); return winreg.QueryInfoKey(k)
t('hkcu env', lambda: reg(winreg.HKEY_CURRENT_USER, 'Environment'))
t('hkcu soft', lambda: reg(winreg.HKEY_CURRENT_USER, 'Software'))
t('hkcu root', lambda: reg(winreg.HKEY_CURRENT_USER, ''))
t('hkcu write', lambda: winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run\x'))
t('temp', lambda: (os.environ.get('TEMP'), os.environ.get('LOCALAPPDATA'), tempfile.gettempdir()))
def md():
    d = tempfile.mkdtemp(); open(os.path.join(d, 'a'), 'w').write('x'); return os.listdir(d)
t('mkdtemp', md)
t('tempfile', lambda: tempfile.TemporaryFile().write(b'x'))
t('sub', lambda: subprocess.run([sys.executable, '-c', 'print(42)'], capture_output=True, text=True))
t('cmd', lambda: subprocess.run('echo hi & whoami /groups & tasklist', shell=True, capture_output=True, text=True))
t('ps', lambda: subprocess.run(['powershell','-NoProfile','-c','1+1; Get-Clipboard'], capture_output=True, text=True))
t('nul', lambda: open('NUL','w').write('x'))
t('ssl', lambda: __import__('ssl').create_default_context())
t('sqlite', lambda: __import__('sqlite3').connect('a.db').execute('create table x(a)'))
t('users', lambda: os.listdir('C:\\Users'))
t('croot', lambda: os.listdir('C:\\'))
t('d', lambda: os.listdir('D:\\'))
t('progdata', lambda: os.listdir('C:\\ProgramData'))
t('public', lambda: os.listdir('C:\\Users\\Public'))
t('userprofile', lambda: os.listdir(os.environ.get('WINPROFILE', 'C:\\Users\\runneradmin')))
t('real', lambda: os.path.realpath('main.py'))
t('inet', lambda: socket.create_connection(('1.1.1.1', 443), 4))
t('dns', lambda: socket.gethostbyname('example.com'))
def udp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); return s.sendto(b'x', ('1.1.1.1', 53))
t('udp', udp)
import ctypes
u = ctypes.WinDLL('user32')
t('clip', lambda: (u.OpenClipboard(None), u.IsClipboardFormatAvailable(13), bool(u.GetClipboardData(13))))
t('dc', lambda: (u.GetDC(None), u.GetForegroundWindow()))
t('asyncio', lambda: __import__('asyncio').run(__import__('asyncio').sleep(0, 5)))
t('mp', lambda: __import__('multiprocessing').get_context('spawn').Pool(2).map(abs, [-1, -2]) if __name__ == '__main__' else None)
'''


@needs_windows
def test_explore(folder, tmp_path):
    out = [str(sandbox_windows.probe()), sys.version, sys.executable]
    def add(name, done):
        out.append(f"### {name}: {done.returncode}\n{done.stdout}\n{done.stderr[-1500:]}")
    try:
        add("offline", contained(folder, EXPLORE))
        add("network", contained(folder, EXPLORE, network=True))
        (folder / "a.js").write_text("const fs=require('fs');fs.writeFileSync('n.txt','x');console.log('node ok', process.version, require('./b.js'), require('os').tmpdir());"
            "console.log(require('child_process').execSync('node -v').toString())")
        (folder / "b.js").write_text("module.exports=7")
        def go(cmd, **o):
            c = sandbox_windows.wrap(cmd, str(folder), "", **o)
            return subprocess.run(c, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100, stdin=subprocess.DEVNULL)
        add("node", go(["node", "a.js"]))
        (folder / "package.json").write_text('{"name":"x","dependencies":{"left-pad":"1.3.0"},"scripts":{"start":"node a.js"}}')
        add("npm i", go(["npm", "install", "--no-audit", "--no-fund"], network=True))
        add("npm start", go(["npm", "run", "start"]))
        (folder / "m.c").write_text('#include <stdio.h>\nint main(){puts("c ok");return 3;}')
        add("gcc", go(["gcc", "-o", "m.exe", "m.c"]))
        add("c", go([str(folder / "m")]))
        port = sandbox_windows_run.free_port()
        (folder / "s.py").write_text("import http.server,os\nhttp.server.test(http.server.SimpleHTTPRequestHandler, port=int(os.environ['PORT']), bind='127.0.0.1')")
        for net in (False, True):
            port = sandbox_windows_run.free_port()
            c = sandbox_windows.wrap([sys.executable, "-I", "s.py"], str(folder), "", port=port, network=net)
            p = subprocess.Popen(c, cwd=folder, env={**os.environ, "PORT": str(port)}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            t0 = time.time()
            try:
                wait_for(port); out.append(f"server net={net} {time.time()-t0:.1f}s {fetch(port, 'b.js')}")
            except Exception as e:
                out.append(f"server net={net} {e!r}")
            p.kill(); out.append(str(p.communicate(timeout=10)[0])[-800:])
    except Exception as e:
        import traceback
        out.append(traceback.format_exc())
    pytest.fail("\n".join(out)[-24000:], pytrace=False)
