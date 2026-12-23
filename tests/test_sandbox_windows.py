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
import os, sys, json, subprocess, tempfile, socket, winreg, ctypes
def t(name, f):
    try: print(name, '->', repr(f())[:400], flush=True)
    except BaseException as e: print(name, '!!', type(e).__name__, str(e)[:300], flush=True)
def reg(root, path):
    k = winreg.OpenKey(root, path); return winreg.QueryInfoKey(k)
def sh(c, **o): 
    d = subprocess.run(c, capture_output=True, text=True, timeout=12, **o); return d.returncode, d.stdout[-300:], d.stderr[-200:]
def md():
    d = tempfile.mkdtemp(); open(os.path.join(d, 'a'), 'w').write('x'); return os.listdir(d)
def udp(a=('1.1.1.1', 53)):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3)
    s.sendto(bytes.fromhex('123401000001000000000000076578616d706c6503636f6d0000010001'), a); return s.recvfrom(500)
def shot():
    u, g = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
    for f in (u.GetDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject): f.restype = ctypes.c_void_p
    v = ctypes.c_void_p; dc = v(u.GetDC(None)); m = v(g.CreateCompatibleDC(dc)); b = v(g.CreateCompatibleBitmap(dc, 200, 200)); g.SelectObject(m, b)
    ok = g.BitBlt(m, 0, 0, 200, 200, dc, 0, 0, 0xCC0020)
    return ok, len({g.GetPixel(m, x, y) for x in range(0, 200, 5) for y in range(0, 200, 5)}), g.GetPixel(m, 5, 5)
'''
LINES = r'''
t('mkdtemp', lambda: (os.mkdir('q', 0o700), os.listdir('q'), open('q/a','w').write('x')))
t('devnull', lambda: (os.devnull, sh([sys.executable, '-c', 'print(1)'], stdin=subprocess.DEVNULL)))
t('hklm', lambda: reg(winreg.HKEY_LOCAL_MACHINE, 'Software\\Microsoft\\Windows NT\\CurrentVersion'))
t('hkcu env', lambda: reg(winreg.HKEY_CURRENT_USER, 'Environment'))
t('hkcu soft', lambda: reg(winreg.HKEY_CURRENT_USER, 'Software'))
t('hkcu ms', lambda: reg(winreg.HKEY_CURRENT_USER, 'Software\\Microsoft\\Windows\\CurrentVersion\\Explorer'))
t('hkcu write', lambda: winreg.CreateKey(winreg.HKEY_CURRENT_USER, 'Software\\Microsoft\\Windows\\CurrentVersion\\Run\\x'))
t('temp', lambda: (os.environ.get('TEMP'), os.environ.get('LOCALAPPDATA'), tempfile.gettempdir()))
t('md', md) if os.path.isdir(os.environ['TEMP']) else print('no temp dir')
t('tempfile', lambda: tempfile.TemporaryFile().write(b'x'))
t('users', lambda: os.listdir('C:\\Users')); t('croot', lambda: os.listdir('C:\\')); t('d', lambda: os.listdir('D:\\'))
t('progdata', lambda: os.listdir('C:\\ProgramData')); t('public', lambda: os.listdir('C:\\Users\\Public'))
t('tools', lambda: os.listdir('C:\\tools')); t('hosted', lambda: os.listdir('C:\\hostedtoolcache'))
t('real', lambda: os.path.realpath('main.py'))
t('nul', lambda: open('NUL','w').write('x'))
t('ssl', lambda: __import__('ssl').create_default_context())
t('sqlite', lambda: __import__('sqlite3').connect('a.db').execute('create table x(a)'))
====
t('sub', lambda: sh([sys.executable, '-c', 'print(42)']))
====
t('cmd', lambda: sh('echo hi', shell=True))
====
t('groups', lambda: sh('whoami /groups', shell=True))
====
t('tasklist', lambda: sh(['tasklist']))
====
t('ps', lambda: sh(['powershell','-NoProfile','-c','1+1']))
====
t('ps clip', lambda: sh(['powershell','-NoProfile','-sta', '-c','Get-Clipboard']))
====
t('inet', lambda: socket.create_connection(('1.1.1.1', 443), 4)); t('udp', udp)
t('meta', lambda: socket.create_connection(('168.63.129.16', 80), 4))
====
t('dns', lambda: socket.gethostbyname('example.com'))
====
u = ctypes.WinDLL('user32')
t('shot', shot)
t('dc', lambda: (u.GetDC(None), u.GetForegroundWindow()))
t('clip', lambda: (u.OpenClipboard(None), u.IsClipboardFormatAvailable(13), bool(u.GetClipboardData(13))))
====
t('asyncio', lambda: __import__('asyncio').run(__import__('asyncio').sleep(0, 5)))
====
if __name__ == '__main__': t('mp', lambda: __import__('multiprocessing').get_context('spawn').Pool(2).map(abs, [-1, -2]))
====
s = socket.create_server(('127.0.0.1', 0))
t('self loop', lambda: socket.create_connection(s.getsockname(), 4))
t('self loop child', lambda: sh([sys.executable, '-c', f'import socket; print(socket.create_connection({s.getsockname()!r}, 4))']))
====
t('wmi', lambda: sh(['schtasks', '/create', '/tn', 'xx', '/tr', 'cmd', '/sc', 'once', '/st', '00:00']))
====
t('start', lambda: sh('start /wait "" cmd /c echo out > started.txt & type started.txt', shell=True))
====
t('pytest', lambda: sh([sys.executable, '-m', 'pytest', '--version']))
'''


@needs_windows
def test_explore(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    sandbox_windows.probe()
    subprocess.run(["powershell", "-c", "Set-Clipboard geheim"], timeout=30)
    n = iter(range(1000))

    def go(cmd, files, limit=30, env=None, **o):
        where = tmp_path / f"r{next(n)}"
        where.mkdir()
        for name, text in files.items():
            (where / name).write_text(text, encoding="utf-8")
        c = sandbox_windows.wrap([x.replace("{w}", str(where)) for x in cmd], str(where), "", **o)
        p = subprocess.Popen(c, cwd=where, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env={**os.environ, **(env or {})})
        t0 = time.time()
        extra = ""
        if o.get("port"):
            try:
                wait_for(o["port"])
                extra = f"{time.time() - t0:.1f}s {fetch(o['port'], 'b.js')}"
            except (Exception, AssertionError) as e:
                extra = repr(e)
            p.kill()
        try:
            text = p.communicate(timeout=limit)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            text = b"TIMEOUT " + p.communicate()[0]
        return f"### {cmd[-1][:40]} {o} rc={p.returncode} {time.time() - t0:.1f}s {extra}\n{text.decode('utf-8', 'replace')[-2600:]}"

    a = {"a.js": "const fs=require('fs');fs.writeFileSync('n.txt','x');console.log('node ok',process.version,require('./b.js'),require('os').tmpdir());require('child_process').execSync('node -v',{stdio:'inherit'});try{require('child_process').execSync('node -v')}catch(e){console.log('ERR',e.message)}",
         "b.js": "module.exports=7",
         "package.json": '{"name":"x","dependencies":{"left-pad":"1.3.0"},"scripts":{"start":"node a.js"}}'}
    srv = {"b.js": "7", "s.py": "import http.server,os\nhttp.server.test(http.server.SimpleHTTPRequestHandler, port=int(os.environ['PORT']), bind='127.0.0.1')",
           "s.js": "require('http').createServer((q,r)=>r.end('js')).listen(process.env.PORT,'127.0.0.1')"}
    py = [sys.executable, "-I"]
    jobs = [((py + ["main.py"], {"main.py": EXPLORE + block}), {}) for block in LINES.split("====")]
    B = LINES.split("====")
    jobs += [((py + ["main.py"], {"main.py": EXPLORE + B[k]}), {"network": True}) for k in (7, 8)]
    for x in ("lpac", "lpac,+registryRead", "lpac,+registryRead,+lpacCom,+lpacCryptoServices,+lpacInstrumentation"):
        e = {"env": {"AEGIS_X": x}, "limit": 25}
        jobs += [((py + ["main.py"], {"main.py": EXPLORE + B[k] + f"\nprint({x!r})"}), e) for k in (0, 1, 2, 5, 9, 10, 12)]
        jobs += [((["node", "a.js"], a), e), ((["pwsh", "-NoProfile", "-File", "x.ps1"], {"x.ps1": "1+1"}), e)]
    jobs += [((["node", "a.js"], a), {}), ((["npm", "install", "--no-audit", "--no-fund"], a), {"network": True}),
             ((["npm", "run", "start"], a), {}), ((["gcc", "-v", "-o", "m.exe", "m.c"], {"m.c": "int main(){return 3;}"}), {}),
             ((["bash", "x.sh"], {"x.sh": "echo bash ok; ls"}), {}), ((["pwsh", "-NoProfile", "-File", "x.ps1"], {"x.ps1": "1+1"}), {}),
             ((["go", "run", "x.go"], {"x.go": "package main\nfunc main(){println(5)}"}), {}),
             ((py + ["-m", "pytest", "-q", "-p", "no:cacheprovider"], {"test_x.py": "def test_a(tmp_path):\n    (tmp_path/'a').write_text('x')\n"}), {})]
    for net in (False, True):
        for cmd in (py + ["s.py"], ["node", "s.js"]):
            port = sandbox_windows_run.free_port()
            jobs.append(((cmd, srv), {"port": port, "network": net, "env": {"PORT": str(port)}, "limit": 10}))
    with ThreadPoolExecutor(6) as pool:
        out = list(pool.map(lambda j: go(*j[0], **j[1]), jobs))
    left = list(Path(os.environ["LOCALAPPDATA"], "Packages").glob("aegis.*"))
    pytest.fail("\n".join(out) + f"\nleft {left}", pytrace=False)
