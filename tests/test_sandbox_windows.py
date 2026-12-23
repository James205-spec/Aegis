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
def shot(name=None):
    if name:
        u = ctypes.WinDLL('user32', use_last_error=True); u.OpenDesktopW.restype = ctypes.c_void_p
        for r in (0x10000000, 0x80000000, 0x1ff, 0x1, 0x41, 0x81, 0x2000000):
            h = u.OpenDesktopW(name, 0, False, r)
            if h: break
        if not h: return 'no desktop', ctypes.get_last_error()
        print('opened', hex(r), 'set', u.SetThreadDesktop(ctypes.c_void_p(h)), ctypes.get_last_error())
    u, g = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
    for f in (u.GetDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject): f.restype = ctypes.c_void_p
    v = ctypes.c_void_p; dc = v(u.GetDC(None)); m = v(g.CreateCompatibleDC(dc)); b = v(g.CreateCompatibleBitmap(dc, 200, 200)); g.SelectObject(m, b)
    ok = g.BitBlt(m, 0, 0, 200, 200, dc, 0, 0, 0xCC0020)
    return ok, len({g.GetPixel(m, x, y) for x in range(0, 200, 5) for y in range(0, 200, 5)}), g.GetPixel(m, 5, 5)
'''
LINES = r'''
t('shot', shot)
t('hkcu env', lambda: reg(winreg.HKEY_CURRENT_USER, 'Environment'))
====
t('shot default', lambda: shot('Default'))
====
t('devnull', lambda: sh([sys.executable, '-c', 'import tkinter; print(tkinter.Tk().winfo_screenwidth())'], stdin=subprocess.DEVNULL))
t('ps', lambda: sh(['powershell','-NoProfile','-c','1+1']))
====
t('startfile url', lambda: os.startfile('https://example.com/'))
__import__('time').sleep(3)
====
t('startfile txt', lambda: (open('a.txt','w').close(), os.startfile(os.path.abspath('a.txt'))))
t('startfile exe', lambda: os.startfile('C:\\Windows\\System32\\notepad.exe'))
t('ms-settings', lambda: os.startfile('ms-settings:'))
t('explorer', lambda: sh(['C:\\Windows\\explorer.exe', 'https://example.com/']))
__import__('time').sleep(3)
'''


@needs_windows
def test_explore(tmp_path, capsys):
    from concurrent.futures import ThreadPoolExecutor
    sandbox_windows.probe()
    subprocess.run(["powershell", "-c", "Set-Clipboard geheim"], timeout=30)
    from aegis.team import code
    n = iter(range(1000))

    def tasks():
        return {line.split('","')[0].strip('"') + line.split('","')[1] for line in subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout.splitlines() if '","' in line}


    def go(cmd, files, limit=30, env=None, **o):
        where = tmp_path / f"r{next(n)}"
        where.mkdir()
        for name, text in files.items():
            (where / name).write_text(text, encoding="utf-8")
        c = sandbox_windows.wrap([x.replace("{w}", str(where)) for x in cmd], str(where), "", **o)
        p = subprocess.Popen(c, cwd=where, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env={**code._env(str(where)), **(env or {})})
        t0 = time.time()
        extra = ""
        before = tasks()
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
        extra += f" new outside: {sorted(tasks() - before)}" if "main.py" in cmd else ""
        return f"### {o.get('env')} {cmd[-1][:40]} {o} rc={p.returncode} {time.time() - t0:.1f}s {extra}\n{text.decode('utf-8', 'replace')[-2600:]}"

    a = {"a.js": "const fs=require('fs');fs.writeFileSync('n.txt','x');console.log('node ok',process.version,require('./b.js'),require('os').tmpdir());require('child_process').execSync('node -v',{stdio:'inherit'});try{require('child_process').execSync('node -v')}catch(e){console.log('ERR',e.message)}",
         "b.js": "module.exports=7",
         "package.json": '{"name":"x","dependencies":{"left-pad":"1.3.0"},"scripts":{"start":"node a.js"}}'}
    srv = {"b.js": "7", "s.py": "import http.server,os\nhttp.server.test(http.server.SimpleHTTPRequestHandler, port=int(os.environ['PORT']), bind='127.0.0.1')",
           "s.js": "require('http').createServer((q,r)=>r.end('js')).listen(process.env.PORT,'127.0.0.1')"}
    py = [sys.executable, "-I"]
    B = LINES.split("====")
    W = {"env": {"AEGIS_X": "w32"}}
    m = [((py + ["main.py"], {"main.py": EXPLORE + block}), {}) for block in B]
    c = {"x.ps1": "1+1", "x.php": "<?php echo 'hi';", "x.r": "print('hi')", "X.java": 'class X{public static void main(String[] a){System.out.println("hi");}}'}
    m += [((["node", "--test", "a.test.js"], {"a.test.js": "require('node:test')('x', () => {})"}), {}),
          ((["node", "a.js"], a), {}), ((["npm", "run", "start"], a), {}), ((["npm", "install"], a), {"network": True}),
          ((["pwsh", "-NoProfile", "-File", "x.ps1"], c), {}), ((["php", "x.php"], c), {}), ((["Rscript", "x.r"], c), {}), ((["java", "X.java"], c), {}),
          ((["node", "s.js"], srv), {"port": 58000, "env": {"PORT": "58000"}})]
    ve = tmp_path / "ve"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(ve)])
    sandbox_windows._readable(str(ve))
    m.append((([str(ve / "Scripts" / "python.exe"), "-c", "import subprocess,sys; print(sys.prefix, subprocess.run([sys.executable,'-c','print(5)'],capture_output=True))"], {}), {}))
    ui = {"AEGIS_X": "ui"}
    jobs = [(x, {**o, "env": {**o.get("env", {}), **ui}}) for x, o in m]
    there = [subprocess.run(["powershell", "-c", "(Get-Acl HKCU:\\Environment).Sddl; (Get-Acl HKCU:\\Software).Sddl"], capture_output=True, text=True).stdout]
    print("captured")
    for net in ():
        for cmd in (py + ["s.py"], ["node", "s.js"]):
            port = sandbox_windows_run.free_port()
            jobs.append(((cmd, srv), {"port": port, "network": net, "env": {"PORT": str(port)}, "limit": 10}))
    with ThreadPoolExecutor(1) as pool:
        out = list(pool.map(lambda j: go(*j[0], **j[1]), jobs))
    left = list(Path(os.environ["LOCALAPPDATA"], "Packages").glob("aegis.*"))
    pytest.fail(str(list(there)) + "\n".join(out) + f"\nleft {left} {capsys.readouterr().out}", pytrace=False)
