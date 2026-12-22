"""Long-running helper for desktop access (roadmap D4, 0.88.0): one PowerShell / osascript per computer instead of a new
process for every action – with a fallback to one process per action when the helper is broken.

The protocol is tested with a small Python stand-in; the real PowerShell loop runs with ``pwsh`` when it is installed
(PowerShell 7 on Linux understands the same script; the Windows-only start-up lines are left out there)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import textwrap
import time

import pytest

from aegis.zugriff import helfer as helfer_mod
from aegis.zugriff import plattform
from aegis.zugriff.aktionen import ZugriffError
from aegis.zugriff.helfer import Helfer, HelferKaputt

STAND_IN = textwrap.dedent("""
    import base64, json, os, sys, time
    def send(obj):
        sys.stdout.write(base64.b64encode(json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode() + "\\n")
        sys.stdout.flush()
    time.sleep(float(os.environ.get("STAND_IN_START", "0")))
    if os.environ.get("STAND_IN_KAPUTT"):
        sys.exit(1)
    send({"id": 0, "ok": True, "out": "bereit"})
    for line in sys.stdin:
        req = json.loads(base64.b64decode(line.strip()).decode("utf-8"))
        op, a = req["op"], req.get("args") or {}
        if op == "absturz":
            sys.exit(3)
        if op == "schlafen":
            time.sleep(a.get("s", 1))
        if op == "fehler":
            send({"id": req["id"], "ok": False, "error": "läuft nicht"})
            continue
        if op == "laerm":
            sys.stdout.write("WARNUNG: kein base64\\n")
            send({"id": req["id"] - 1, "ok": True, "out": "alte Antwort"})
        send({"id": req["id"], "ok": True, "out": json.dumps({"op": op, "args": a, "pid": os.getpid()},
                                                              ensure_ascii=False)})
""")


@pytest.fixture
def stand_in(tmp_path):
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, "utf-8")

    def make(**kwargs) -> Helfer:
        env = kwargs.pop("env", None)
        return Helfer([sys.executable, "-I", str(script)], "Test", env=env, **kwargs)
    return make


def test_one_process_answers_many_requests(stand_in):
    helper = stand_in()
    try:
        first = json.loads(helper.aufrufen("tippen", {"text": "Grüße – ÆØÅ 😀"}))
        second = json.loads(helper.aufrufen("fenster"))
        assert first["args"] == {"text": "Grüße – ÆØÅ 😀"} and first["op"] == "tippen"
        assert first["pid"] == second["pid"] and helper.starts == 1  # no new process per action
        started = time.monotonic()
        for _ in range(20):
            helper.aufrufen("klick", {"x": 1, "y": 2})
        assert (time.monotonic() - started) / 20 < 0.05  # a request costs milliseconds, not a process start
    finally:
        helper.beenden()
    assert not helper.laeuft()


def test_errors_timeouts_and_crashes(stand_in):
    helper = stand_in()
    try:
        with pytest.raises(ZugriffError, match="läuft nicht") as info:
            helper.aufrufen("fehler")
        assert not isinstance(info.value, HelferKaputt)  # a message from the operation, the helper is fine
        assert helper.laeuft()
        # stray output and late answers to earlier requests are ignored
        assert json.loads(helper.aufrufen("laerm"))["op"] == "laerm"

        with pytest.raises(ZugriffError, match="nicht rechtzeitig"):
            helper.aufrufen("schlafen", {"s": 3}, timeout=0.3)
        assert not helper.laeuft()  # a stuck helper is replaced …
        assert json.loads(helper.aufrufen("fenster"))["op"] == "fenster" and helper.starts == 2  # … on the next call

        with pytest.raises(HelferKaputt):
            helper.aufrufen("absturz")
        assert json.loads(helper.aufrufen("fenster"))["op"] == "fenster" and helper.starts == 3
    finally:
        helper.beenden()


def test_broken_helpers_say_so(stand_in, tmp_path):
    with pytest.raises(HelferKaputt, match="startet nicht"):
        Helfer([str(tmp_path / "gibt-es-nicht")], "Test").aufrufen("fenster")
    with pytest.raises(HelferKaputt, match="meldet sich nicht|unerwartet"):
        stand_in(env={"STAND_IN_KAPUTT": "1"}).aufrufen("fenster")
    slow = stand_in(env={"STAND_IN_START": "2"}, start_zeit=0.3)
    with pytest.raises(HelferKaputt, match="meldet sich nicht"):
        slow.aufrufen("fenster")
    assert not slow.laeuft()


def test_idle_helper_ends_by_itself(stand_in):
    helper = stand_in(leerlauf=0.3)
    helper.aufrufen("fenster")
    assert helper.laeuft()
    time.sleep(0.8)
    assert not helper.laeuft()
    helper.aufrufen("fenster")  # starts again when needed
    assert helper.starts == 2
    helper.beenden()


def test_protocol_lines_are_plain_ascii():
    line = helfer_mod.kodieren({"id": 1, "op": "tippen", "args": {"text": "„Ä“ \n x"}})
    assert line.isascii() and "\n" not in line
    assert helfer_mod.dekodieren(line)["args"]["text"] == "„Ä“ \n x"


# --- Windows and macOS controllers ----------------------------------------------------------------------------------
class _Python(plattform.WindowsSteuerung):
    """Windows controller whose helper is the Python stand-in (no Windows needed)."""

    def __init__(self, cmd):
        super().__init__()
        self.cmd = cmd

    def _neuer_helfer(self):
        return Helfer(self.cmd, "Windows-Test")


def _apps_stand_in(tmp_path) -> list[str]:
    script = tmp_path / "apps.py"
    script.write_text(textwrap.dedent("""
        import base64, json, sys
        def send(o):
            sys.stdout.write(base64.b64encode(json.dumps(o, ensure_ascii=False).encode()).decode() + "\\n"); sys.stdout.flush()
        send({"id": 0, "ok": True, "out": "bereit"})
        for line in sys.stdin:
            req = json.loads(base64.b64decode(line.strip()).decode())
            out = {"apps": json.dumps([{"Name": "Rechner", "AppID": "Microsoft.WindowsCalculator!App"}]),
                   "fenster": json.dumps([{"programm": "Editor", "titel": "Unbenannt – Editor"}])}.get(req["op"], "ok")
            if req["op"] == "beenden":
                send({"id": req["id"], "ok": False, "error": "läuft nicht"}); continue
            send({"id": req["id"], "ok": True, "out": out})
    """), "utf-8")
    return [sys.executable, "-I", str(script)]


def test_windows_uses_the_helper_and_caches_the_start_menu(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(plattform, "_runner", lambda cmd, **kw: calls.append((cmd, kw)) or
                        __import__("subprocess").CompletedProcess(cmd, 0, "", ""))
    ctl = _Python(_apps_stand_in(tmp_path))
    try:
        assert ctl.fenster() == [{"programm": "Editor", "titel": "Unbenannt – Editor"}]
        ctl.oeffnen("Rechner")
        ctl.oeffnen("rechner")
        assert [c[0][0] for c in calls] == ["explorer.exe", "explorer.exe"]  # no PowerShell process at all
        assert ctl.helfer().starts == 1
        with pytest.raises(ZugriffError, match="„Paint“ beenden hat nicht geklappt: läuft nicht"):
            ctl.beenden("Paint")
    finally:
        ctl.beenden_helfer()


def test_windows_falls_back_to_one_process_per_action(tmp_path, monkeypatch):
    calls = []
    answer = base64.b64encode(json.dumps([{"programm": "Explorer", "titel": "Dokumente"}]).encode()).decode()

    def runner(cmd, **kw):
        calls.append((cmd, kw))
        import subprocess
        return subprocess.CompletedProcess(cmd, 0, answer, "")
    monkeypatch.setattr(plattform, "_runner", runner)
    ctl = _Python([str(tmp_path / "gibt-es-nicht")])
    assert ctl.fenster() == [{"programm": "Explorer", "titel": "Dokumente"}]
    cmd, kw = calls[0]
    assert cmd[0] == "powershell.exe" and "-EncodedCommand" in cmd and "-Command" not in cmd
    script = base64.b64decode(cmd[-1]).decode("utf-16-le")
    assert "AegisOp_fenster" in script and "AegisOp_elemente" not in script  # only the one operation
    assert json.loads(kw["env"]["AEGIS_ARGS"]) == {}

    monkeypatch.setenv("AEGIS_ZUGRIFF_HELFER", "aus")  # switched off: never starts a helper
    ctl2 = _Python(_apps_stand_in(tmp_path))
    ctl2.fenster()
    assert ctl2._helfer is None and len(calls) == 2


def test_helper_scripts_only_know_fixed_operations():
    ps = plattform.ps_helfer_skript()
    for op in plattform._PS_OPS:
        assert f"function AegisOp_{op}($a)" in ps and f"'{op}' {{ return AegisOp_{op} $a }}" in ps
    assert "Invoke-Expression" not in ps and "iex " not in ps.lower() and "exit" not in ps.split("while ($true)")[0]
    assert all("exit " not in body for body in plattform._PS_OPS.values())  # exit would end the helper
    assert "$env:" not in "".join(plattform._PS_OPS.values())  # values come as $a, never from the environment
    assert len(" ".join(plattform.ps_kommando(ps))) < 30000  # fits a Windows command line

    jxa = plattform.jxa_helfer_skript()
    for op in plattform._JXA_OPS:
        assert f'"{op}": function (a)' in jxa
    assert "eval(" not in jxa and "function run(" not in jxa and "hasOwnProperty.call(OPS, req.op)" in jxa
    assert "AEGIS_" not in "".join(plattform._JXA_OPS.values())
    one = plattform.jxa_einzeln_skript("klick")
    assert "AEGIS_ARGS" in one and "CGEventPost" in one and "keystroke" not in one


def test_controllers_warm_up_and_fake_needs_no_helper(monkeypatch, tmp_path):
    ctl = _Python(_apps_stand_in(tmp_path))
    assert ctl.vorwaermen() and ctl.helfer().laeuft()
    ctl.beenden_helfer()
    broken = _Python([str(tmp_path / "gibt-es-nicht")])
    assert broken.vorwaermen() is False and broken.helfer() is None  # resting for five minutes
    monkeypatch.setattr(plattform, "_instance", plattform.FakeSteuerung("mac"))
    assert plattform.vorwaermen() is False  # the simulated computer (tests) has no helper


# --- the real PowerShell loop ---------------------------------------------------------------------------------------
PWSH = os.environ.get("AEGIS_TEST_PWSH") or shutil.which("pwsh") or ("/tmp/pwsh/pwsh" if os.path.exists("/tmp/pwsh/pwsh")
                                                                     else "")


@pytest.mark.skipif(not PWSH, reason="PowerShell (pwsh) not installed")
def test_real_powershell_helper_loop():
    ops = dict(plattform._PS_OPS)  # the real operations; Windows-only types are only touched when they run
    ops["gruss"] = "\"Hallo $($a.name) – ÄÖÜ\""
    helper = Helfer(plattform.ps_kommando(plattform.ps_helfer_skript(ops, vorspann=""), exe=PWSH), "pwsh",
                    start_zeit=40.0)
    try:
        assert helper.aufrufen("gruss", {"name": "Robin"}) == "Hallo Robin – ÄÖÜ"
        assert json.loads(helper.aufrufen("fenster")) == [] or isinstance(json.loads(helper.aufrufen("fenster")), list)
        with pytest.raises(ZugriffError, match="läuft nicht"):
            helper.aufrufen("beenden", {"app": "gibt-es-nicht-xyz"})
        with pytest.raises(ZugriffError, match="kein offenes Fenster"):
            helper.aufrufen("vorn", {"app": "gibt-es-nicht-xyz"})
        with pytest.raises(ZugriffError, match="Unbekannte Aktion"):
            helper.aufrufen("Remove-Item", {})
        started = time.monotonic()
        for _ in range(10):
            helper.aufrufen("gruss", {"name": "x"})
        assert (time.monotonic() - started) / 10 < 0.5 and helper.starts == 1
    finally:
        helper.beenden()


@pytest.mark.skipif(not PWSH, reason="PowerShell (pwsh) not installed")
def test_real_powershell_single_process_fallback(monkeypatch):
    import subprocess

    monkeypatch.setattr(plattform, "_PS_VORSPANN", "")
    monkeypatch.setitem(plattform._PS_OPS, "gruss", "\"Hallo $($a.name) – ÄÖÜ\"")
    cmd = plattform.ps_kommando(plattform.ps_einzeln_skript("gruss"), exe=PWSH)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                         env={**os.environ, "AEGIS_ARGS": json.dumps({"name": "Robin"})})
    assert out.returncode == 0, out.stderr
    assert base64.b64decode(out.stdout.strip()).decode("utf-8") == "Hallo Robin – ÄÖÜ"
    cmd = plattform.ps_kommando(plattform.ps_einzeln_skript("beenden"), exe=PWSH)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                         env={**os.environ, "AEGIS_ARGS": json.dumps({"app": "gibt-es-nicht-xyz"})})
    assert out.returncode == 2 and "läuft nicht" in out.stderr


# --- D5: wait for the program instead of a fixed pause (0.89.0) -----------------------------------------------------
def test_front_program_matching():
    passt = plattform.passt
    assert passt("Rechner", {"programm": "Rechner", "titel": ""})
    assert passt("excel", {"programm": "EXCEL.EXE", "titel": "Mappe1 - Excel"})
    assert passt("Rechner", {"programm": "ApplicationFrameHost.exe", "titel": "Rechner"})  # Windows store apps
    assert passt("Microsoft Excel", {"programm": "excel.exe", "titel": ""})
    assert passt("Safari", {"programm": "Safari", "titel": ""})
    assert not passt("Mail", {"programm": "Safari", "titel": "Start"})
    assert not passt("", {"programm": "Safari"}) and not passt("Mail", None)
    assert not passt("Notizen", {"programm": "", "titel": ""})


def test_wait_returns_as_soon_as_the_program_is_in_front():
    ctl = plattform.FakeSteuerung("mac")
    ctl.verzoegerung = 0.3
    before = ctl.vorne()
    ctl.oeffnen("Rechner")
    ready = ctl.warte_bereit("Rechner", before, 5.0)
    assert ready["bereit"] is True and 250 <= ready["ms"] < 1500 and ready["vorne"]["programm"] == "Rechner"

    ctl.verzoegerung = 0.0
    before = ctl.vorne()
    ctl.vordergrund("Mail")
    fast = ctl.warte_bereit("Mail", before, 5.0)
    assert fast["bereit"] is True and fast["ms"] < 400  # instead of the old 800 ms

    # the model wrote another name than the program shows: a changed front window counts as ready
    before = ctl.vorne()
    ctl._nach_vorn("Rechner")
    assert ctl.warte_bereit("Calculator", before, 5.0)["bereit"] is True

    # never comes to the front: give up after the limit and carry on (no error)
    ctl.verzoegerung = 10
    before = ctl.vorne()
    ctl.oeffnen("Numbers")
    slow = ctl.warte_bereit("Numbers", before, 0.4)
    assert slow["bereit"] is False and 350 <= slow["ms"] < 1200


def test_without_sight_the_old_pause_is_kept(monkeypatch):
    monkeypatch.setattr(plattform, "PAUSE_OHNE_SICHT", 0.2)
    ctl = plattform.Steuerung()  # cannot tell what is in front
    ready = ctl.warte_bereit("Rechner", None, 5.0)
    assert ready["bereit"] is None and 150 <= ready["ms"] < 800

    class Kaputt(plattform.FakeSteuerung):
        def vorne(self):
            raise OSError("kein Zugriff")
    assert Kaputt("windows").warte_bereit("Excel", None, 5.0)["bereit"] is None


def test_steps_wait_for_the_program_and_record_durations(monkeypatch, tmp_path):
    from aegis.zugriff import service

    ctl = plattform.FakeSteuerung("windows")
    ctl.verzoegerung = 0.25
    monkeypatch.setattr(plattform, "_instance", ctl)
    row = {"schritte": json.dumps([{"aktion": "oeffnen", "programm": "Rechner"}, {"aktion": "tippen", "text": "1+1="}]),
           "decided_via": "chat", "user_id": 1}
    started = time.monotonic()
    result = service._run_steps(None, row, {})
    took = time.monotonic() - started
    first, second = result["schritte"]
    assert not result["fehler"] and first["bereit"] is True and 200 <= first["bereit_ms"] < 1500
    assert first["ms"] >= first["bereit_ms"] and "ms" in second and "bereit" not in second
    assert took < 2 and ctl.calls == [("oeffnen", "Rechner", ""), ("tippen", "1+1=")]
    # the chat message does not grow: durations are for the log, not for the model
    text = service.ergebnis_text("RobinsPC", "chat", result["schritte"])
    assert "ms" not in text and "bereit" not in text


def test_mac_helper_knows_the_front_program_and_refreshes_appkit():
    jxa = plattform.jxa_helfer_skript()
    assert '"vorne": function (a)' in jxa and "frontmostApplication" in plattform._JXA_OPS["vorne"]
    loop = jxa.split("function schleife()")[1]
    assert loop.index("runUntilDate") < loop.index("OPS[req.op]")  # fresh AppKit state before every request
