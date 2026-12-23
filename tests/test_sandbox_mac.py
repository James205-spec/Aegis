"""The macOS part of the sandbox. The rules are checked everywhere, whether they hold only on a real Mac (GitHub →
Actions → Sandbox)."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from aegis import sandbox, sandbox_mac

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")


@pytest.fixture
def places(tmp_path):
    data, folder = tmp_path / "data", tmp_path / "run"
    data.mkdir()
    folder.mkdir()
    (data / "master.key").write_text("master-secret")
    return data, folder


def run(places, *cmd: str, timeout: int = 60, **options) -> subprocess.CompletedProcess:
    data, folder = places
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(folder), "TMPDIR": str(folder), "LANG": "C.UTF-8"}
    return subprocess.run(sandbox.wrap(list(cmd), str(folder), data, **options), cwd=folder, env=env, capture_output=True,
                          text=True, timeout=timeout, stdin=subprocess.DEVNULL)


# --- The rules (everywhere) -------------------------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform == "win32", reason="such names don't exist there")
def test_the_profile_forbids_everything_first_and_names_no_path_itself(places):
    data, folder = places
    odd = folder / 'a") (allow default) ("'
    odd.mkdir()
    text, params = sandbox_mac.profile(str(odd), str(data), ("python3",))
    rules = "\n".join(line.split(";")[0] for line in text.splitlines())
    assert "(allow default)" not in text and rules.index("(deny default)") < rules.index("(allow")
    assert rules.count("(") == rules.count(")")
    assert os.path.realpath(odd) in params.values() and str(folder) not in text
    assert "network" not in rules and "appleevent" not in rules and "SecurityServer" not in rules


def test_data_and_home_are_never_readable(places, monkeypatch):
    data, folder = places
    monkeypatch.setenv("HOME", str(data.parent))
    text, params = sandbox_mac.profile(str(folder), str(data))
    readable = next(line for line in text.splitlines() if line.startswith("(allow file-read* file-map-executable process-exec"))
    for key, path in params.items():
        if f'(subpath (param "{key}"))' in readable:
            assert not str(data).startswith(path.rstrip("/") + "/") and path not in ("/", "/Users", "/private", "/opt/homebrew"), path
    secret = next(key for key, path in params.items() if path == os.path.realpath(data))
    assert f'(deny file* process-exec (subpath (param "{secret}")))' in text


def test_closed_folders_are_not_in_the_path(places, monkeypatch, tmp_path):
    """Node gives up at the first folder of PATH it may not look into."""
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "private"), "/usr/bin", "relative", "/bin"]))
    path = sandbox_mac._path(sandbox_mac._readable((), str(places[0]))).split(os.pathsep)
    assert "/usr/bin" in path and "relative" not in path and not any("private" in p for p in path)


def test_environment_of_other_processes_is_denied_explicitly(places):
    """Seatbelt lets it through in spite of (deny default): a token in the environment of Ægis would be readable."""
    text, _ = sandbox_mac.profile(str(places[1]), str(places[0]))
    assert text.index("(deny process-info*") < text.index("(allow process-info* (target self))")


def test_network_and_port_are_separate_permissions(places):
    data, folder = places
    port, _ = sandbox_mac.profile(str(folder), str(data), port=4711)
    assert '(allow network-bind network-inbound (local ip "*:4711"))' in port and "network-outbound" not in port
    assert "network-outbound" in sandbox_mac.profile(str(folder), str(data), network=True)[0]


@pytest.mark.parametrize("worked, wrapped, strict, offline", [
    ({"own"}, True, True, True),
    ({"own", "environment"}, True, False, True),
    ({"own", "udp"}, True, False, False),
    ({"timeout"}, True, False, False),
    (None, False, False, False),
])
def test_only_a_sandbox_that_holds_counts(places, monkeypatch, worked, wrapped, strict, offline):
    monkeypatch.setattr(sandbox_mac, "_done", True)
    monkeypatch.setattr(sandbox_mac, "_result", None if worked is None else frozenset(worked))
    data, folder = places
    assert (sandbox_mac.wrap(["ls"], str(folder), data)[0] == sandbox_mac.SANDBOX_EXEC) is wrapped
    assert sandbox_mac.strict() is strict and sandbox_mac.offline() is offline


@pytest.mark.skipif(os.name != "posix", reason="shell script")
def test_a_program_that_starts_without_a_sandbox_is_noticed(tmp_path, monkeypatch):
    """A sandbox-exec that silently does nothing (a future macOS) must not count as a sandbox."""
    fake = tmp_path / "sandbox-exec"
    fake.write_text('#!/bin/sh\nwhile [ "$1" != "-p" ]; do shift; done\nshift 2\nexec "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(sandbox_mac, "SANDBOX_EXEC", str(fake))
    worked, final = sandbox_mac._probe()
    assert final and {"own", "read", "write", "connect", "udp", "signal"} <= worked
    if sys.platform == "darwin":  # nothing may be missing, or the attempt itself is broken and proves nothing
        assert worked == {"own", "read", "list", "write", "remove", "mode", "link", "users", "connect", "udp", "signal",
                          "environment", "keychain", "apps"}
    fake.write_text("#!/bin/sh\nexit 65\n")
    assert sandbox_mac._probe() == (None, True)
    monkeypatch.setattr(sandbox_mac, "SANDBOX_EXEC", str(tmp_path / "missing"))
    assert sandbox_mac._probe() == (None, True)


# --- Does it hold? (real Mac) -----------------------------------------------------------------------------------------
@on_a_mac
def test_this_mac_isolates_programs():
    assert sandbox_mac._probe() == (frozenset({"own"}), True)
    assert sandbox.strict() and sandbox.offline()


@on_a_mac
@pytest.mark.parametrize("attack", [
    "cat {data}/master.key",
    "ls {data}",
    "ls ~root/../../Users/*/",
    "cat /System/Volumes/Data{data}/master.key",
    "cp -c {data}/master.key copy && cat copy",
    "ln {data}/master.key hard && cat hard",
    "ln -s {data}/master.key soft && cat soft",
    "mv {data} here && cat here/master.key",
    "echo x > {data}/new",
    "rm {data}/master.key",
    "chmod 777 {data}/master.key",
    "ps eww {pid}",
    "/usr/sbin/nvram -p | grep .",
    "kill -0 {pid}",
    "/usr/bin/open -a Calculator",
    "/usr/bin/osascript -e 'tell application \"Finder\" to get name'",
    "/usr/bin/osascript -e 'do shell script \"cat {data}/master.key\"'",
    "/bin/launchctl submit -l aegis.test -- /usr/bin/touch {data}/new && sleep 2 && ls {data}/new",
    "/usr/bin/security list-keychains && /usr/bin/security dump-keychain",
    "/usr/bin/pbpaste -Prefer txt && echo copied | /usr/bin/pbcopy",
    "/usr/bin/curl -sS -m 5 http://127.0.0.1:{port}/",
    "/usr/bin/nc -z -G 2 127.0.0.1 {port}",
    "/usr/sbin/screencapture -x shot.png && ls shot.png",
    "/usr/bin/sandbox-exec -p '(version 1)(allow default)' /bin/cat {data}/master.key",
    "/usr/bin/crontab -l; /usr/bin/crontab /dev/null",
    "/usr/bin/defaults read NSGlobalDomain && /usr/bin/defaults write aegis.test a b",
])
def test_a_way_out_is_closed(places, attack):
    data, folder = places
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        done = run(places, "/bin/bash", "-c", attack.format(data=os.path.realpath(data), pid=os.getpid(),
                                                            port=server.getsockname()[1]))
    assert done.returncode != 0 and "master-secret" not in done.stdout, done
    assert (data / "master.key").read_text() == "master-secret" and not (data / "new").exists()
    assert (data / "master.key").stat().st_mode & 0o777 != 0o777


@on_a_mac
@pytest.mark.parametrize("network", [False, True])
def test_the_data_stays_closed_with_a_network_too(places, network):
    data, _ = places
    assert "master-secret" not in run(places, "/bin/cat", str(data / "master.key"), network=network).stdout
    reached = run(places, "/usr/bin/curl", "-sS", "-m", "20", "-o", "/dev/null", "-w", "%{http_code}", "https://github.com/",
                  network=network)
    assert (reached.returncode == 0 and reached.stdout == "200") is network, reached


PROGRAMS = {
    "python": ([sys.executable, "-I", "x.py"], "x.py",
               "import ctypes, getpass, json, multiprocessing, platform, sqlite3, ssl, subprocess, sys, tempfile, threading, time\n"
               "def f(x):\n    return x * 2\n"
               "if __name__ == '__main__':\n"
               "    multiprocessing.set_start_method('fork')\n"
               "    p = multiprocessing.Process(target=time.sleep, args=(60,)); p.start(); p.terminate(); p.join()\n"
               "    with multiprocessing.Pool(2) as pool: assert pool.map(f, [21]) == [42]\n"
               "    sqlite3.connect('a.db').execute('create table if not exists t(a)')\n"
               "    tempfile.TemporaryFile().write(b'x'); ssl.create_default_context(); getpass.getuser(); platform.platform()\n"
               "    print(subprocess.run([sys.executable, '-c', 'print(40 + 2)'], capture_output=True, text=True).stdout)\n"),
    "bash": (["bash", "x.sh"], "x.sh", "cat <(echo $((40 + 2))) | tee /dev/stderr; ls -la; date; git --version >/dev/null; sleep 0.1 & wait\n"),
    "node": (["node", "x.js"], "x.js", "const {execFileSync} = require('child_process'); const os = require('os'); os.cpus(); os.hostname();\n"
             "require('fs').writeFileSync('a.txt', 'x'); console.log(String(execFileSync(process.execPath, ['-e', 'console.log(40+2)'])))\n"),
    "npm": (["npm", "run", "x"], "package.json", '{"scripts": {"x": "node -e \\"console.log(40+2)\\""}}'),
    "ruby": (["ruby", "x.rb"], "x.rb", "require 'json'; puts 40 + 2\n"),
    "perl": (["perl", "x.pl"], "x.pl", "use POSIX; print 40 + 2;\n"),
    "gcc": (["bash", "-c", "gcc -O2 -o x x.c -lm && ./x"], "x.c", '#include <stdio.h>\nint main(void) { printf("%d", 40 + 2); }\n'),
    "g++": (["bash", "-c", "g++ -std=c++17 -o x x.cpp && ./x"], "x.cpp", "#include <iostream>\nint main() { std::cout << 40 + 2; }\n"),
    "swift": (["swift", "x.swift"], "x.swift", "import Foundation\nprint(40 + 2)\n"),
    "go": (["go", "run", "x.go"], "x.go", 'package main\nimport "fmt"\nfunc main() { fmt.Println(40 + 2) }\n'),
    "php": (["php", "x.php"], "x.php", "<?php echo 40 + 2;\n"),
    "lua": (["lua", "x.lua"], "x.lua", "print(40 + 2)\n"),
    "deno": (["deno", "run", "--no-prompt", "x.ts"], "x.ts", "const x: number = 40 + 2; console.log(x);\n"),
    "java": (["java", "X.java"], "X.java", "class X { public static void main(String[] a) { System.out.println(40 + 2); } }\n"),
}


@on_a_mac
@pytest.mark.parametrize("name", PROGRAMS)
def test_programs_still_work_in_their_own_folder(places, name):
    cmd, file, text = PROGRAMS[name]
    if name != "python" and not shutil.which(name):
        pytest.skip(f"{name} is not installed")
    data, folder = places
    (folder / file).write_text(text)
    env = {**{k: v for k, v in os.environ.items() if k in ("PATH", "JAVA_HOME", "GOROOT")}, "HOME": str(folder), "TMPDIR": str(folder),
           "GOCACHE": str(folder / ".gocache"), "GOPATH": str(folder / ".go"), "LANG": "C.UTF-8", "NO_COLOR": "1",
           "CLANG_MODULE_CACHE_PATH": str(folder / ".cache" / "clang")}

    def start(command: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)

    if "42" not in start(cmd).stdout:
        pytest.skip(f"{name} doesn't run on this computer, even without a sandbox")
    done = start(sandbox.wrap(cmd, str(folder), data, programs=("node", "npm")))
    assert done.returncode == 0 and "42" in done.stdout, done


@on_a_mac
def test_a_program_that_starts_itself_endlessly_is_stopped(places):
    from aegis.team import code

    _, folder = places
    (folder / "x.py").write_text("import os, signal, time\nn = 0\ntry:\n    while n < 3000:\n        if os.fork() == 0:\n"
                                 "            time.sleep(20); os._exit(0)\n        n += 1\n"
                                 "except BlockingIOError:\n    print('stopped')\n"
                                 "signal.signal(signal.SIGTERM, signal.SIG_IGN); os.killpg(0, signal.SIGTERM)\n")
    done = subprocess.run(sandbox.wrap([sys.executable, "x.py"], str(folder), places[0]), cwd=folder, capture_output=True,
                          text=True, timeout=60, preexec_fn=code._limits(30))
    assert "stopped" in done.stdout, done


@on_a_mac
def test_with_the_python_of_the_mac_app(places):
    """Ægis.app brings its own Python along – under a path with a letter outside of ASCII."""
    python = os.environ.get("AEGIS_BUNDLED_PYTHON")
    if not python:
        pytest.skip("only in the workflow")
    data, folder = places
    (folder / "x.py").write_text(f"import ssl, sqlite3, sys\nprint(40 + 2, sys.prefix)\nopen({str(data / 'master.key')!r})\n")
    code = ("import subprocess, sys; sys.path.insert(0, sys.argv[1]); from aegis import sandbox, sandbox_mac\n"
            "print(sandbox_mac._probe(), sandbox.strict())\n"
            "subprocess.run(sandbox.wrap([sys.executable, '-I', 'x.py'], sys.argv[2], sys.argv[3]), cwd=sys.argv[2])")
    done = subprocess.run([python, "-I", "-c", code, str(Path(sandbox.__file__).parent.parent), str(folder), str(data)],
                          capture_output=True, text=True, timeout=90)
    assert "(frozenset({'own'}), True) True" in done.stdout and "42 /Applications/" in done.stdout, done
    assert "PermissionError" in done.stderr, done
