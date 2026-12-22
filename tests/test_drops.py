"""Ablage auf dem Rechner: Ægis legt erzeugte Dateien im Ægis-Ordner ab – lokal sofort, vom Server per Warteschlange."""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from aegis import drops
from aegis.agent import tools
from aegis.agent.tools import ToolContext

from .conftest import EMPLOYEE, ask, login_as, make_user


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def ctx(admin, core):
    user = core.db.one("SELECT * FROM users WHERE role = 'admin'")
    return ToolContext(core=core, user=user)


@pytest.fixture
def folder(core, tmp_path):
    target = tmp_path / "Dokumente" / "Ægis"
    core.config.drop_dir = str(target)
    return target


# --- Namen und Ordner -----------------------------------------------------------------
@pytest.mark.parametrize("raw, expected", [
    ("Bericht.pdf", "Bericht.pdf"),
    ("../../etc/passwd.txt", "passwd.txt"),
    ("/Users/robin/.ssh/id_rsa.txt", "id_rsa.txt"),
    ("..\\..\\Windows\\boot.md", "boot.md"),
    (".versteckt.txt", "versteckt.txt"),
    ("Angebot: Müller/Söhne?.docx", "Söhne.docx"),
    ("Angebot: Müller?.docx", "Angebot- Müller.docx"),
    ("Quartal\u0000‮.csv", "Quartal.csv"),
    ("CON.txt", "_CON.txt"),
    ("Präsentation.PPTX", "Präsentation.pptx"),
])
def test_safe_filename(raw, expected):
    assert drops.safe_filename(raw) == expected


@pytest.mark.parametrize("raw", ["installer.pkg", "start.command", "run.sh", "Ægis.app", "x.exe", "makro.docm",
                                 "skript.applescript", "ohne_endung", "link.webloc", "tool.py"])
def test_programs_and_scripts_are_refused(raw):
    with pytest.raises(drops.DropError):
        drops.safe_filename(raw)


def test_safe_subfolder():
    assert drops.safe_subfolder("Berichte/2026") == "Berichte/2026"
    assert drops.safe_subfolder("/etc/../../tmp") == "etc/tmp"
    assert drops.safe_subfolder("~/Library/../.ssh") == "Library/ssh"
    assert drops.safe_subfolder("") == ""
    with pytest.raises(drops.DropError):
        drops.safe_subfolder("a/b/c/d")


def test_never_overwrites(tmp_path):
    first = drops.write_local(tmp_path, "", "Bericht.pdf", b"eins")
    second = drops.write_local(tmp_path, "", "Bericht.pdf", b"zwei")
    third = drops.write_local(tmp_path, "Ablage", "Bericht.pdf", b"drei")
    assert (first.name, second.name) == ("Bericht.pdf", "Bericht 2.pdf")
    assert first.read_bytes() == b"eins" and second.read_bytes() == b"zwei"
    assert third == tmp_path / "Ablage" / "Bericht.pdf"


def test_symlink_out_of_the_folder_is_refused(tmp_path):
    root = tmp_path / "Ægis"
    root.mkdir()
    outside = tmp_path / "anderswo"
    outside.mkdir()
    os.symlink(outside, root / "Link")
    with pytest.raises(drops.DropError):
        drops.write_local(root, "Link", "x.txt", b"nein")
    assert not list(outside.iterdir())


def test_folder_from_mac_app_config(core, tmp_path):
    assert drops.local_folder(core) is None  # Server ohne Ablage: Warteschlange
    core.config.desktop_token = "x" * 40
    assert drops.local_folder(core) == drops.default_folder()  # Mac-App: Dokumente/Ægis
    config = tmp_path / "ablage.json"
    config.write_text(json.dumps({"folder": str(tmp_path / "Eigener Ordner")}))
    core.config.drop_config = str(config)
    assert drops.local_folder(core) == tmp_path / "Eigener Ordner"
    config.write_text(json.dumps({"folder": str(tmp_path / "Gewechselt")}))
    assert drops.local_folder(core) == tmp_path / "Gewechselt"  # wirkt ohne Neustart


# --- Tool -------------------------------------------------------------------------------
def test_tool_saves_created_file_locally(ctx, folder, admin):
    run(tools.create_file(ctx, "Angebot Müller", "# Angebot\n\nPosition 1", "docx"))
    out = run(tools.save_to_computer(ctx, subfolder="Angebote/2026"))
    assert out["abgelegt"] == "Angebot Müller.docx", out
    path = folder / "Angebote" / "2026" / "Angebot Müller.docx"
    assert path.read_bytes()[:2] == b"PK"
    assert ctx.drops[0]["status"] == "abgelegt" and ctx.drops[0]["local"] is True
    listing = admin.get("/api/drops").json()
    assert listing["local"] is True and listing["drops"][0]["path"] == drops.display_path(path)
    assert admin.get("/api/drops?pending=true").json()["drops"] == []


def test_tool_saves_text_directly(ctx, folder):
    out = run(tools.save_to_computer(ctx, content="Milch\nBrot", filename="Einkauf.md"))
    assert (folder / "Einkauf.md").read_text("utf-8") == "Milch\nBrot"
    assert out["pfad"].endswith("Einkauf.md")
    run(tools.save_to_computer(ctx, content="Noch mal", filename="Einkauf.md"))
    assert (folder / "Einkauf 2.md").exists() and (folder / "Einkauf.md").read_text("utf-8") == "Milch\nBrot"


def test_tool_refuses_scripts_and_unknown_files(ctx, folder):
    assert "fehler" in run(tools.save_to_computer(ctx, content="rm -rf ~", filename="aufräumen.command"))
    assert "fehler" in run(tools.save_to_computer(ctx, content="x", filename="../../.zshrc"))
    assert "fehler" in run(tools.save_to_computer(ctx, file="gibt es nicht.pdf"))
    assert not folder.exists() or not any(folder.rglob("*"))


def test_tool_finds_earlier_files_by_name(ctx, folder, core):
    run(tools.create_file(ctx, "Protokoll Montag", "Inhalt", "txt"))
    later = ToolContext(core=core, user=ctx.user)  # neue Antwort, Datei stammt aus einem früheren Gespräch
    out = run(tools.save_to_computer(later, file="protokoll montag"))
    assert out["abgelegt"] == "Protokoll Montag.txt"


def test_files_of_others_cannot_be_dropped(ctx, admin, core, folder):
    run(tools.create_file(ctx, "Chef", "geheim", "txt"))
    make_user(admin, EMPLOYEE)
    employee = core.db.one("SELECT * FROM users WHERE email = ?", (EMPLOYEE["email"],))
    other = ToolContext(core=core, user=employee)
    assert "fehler" in run(tools.save_to_computer(other, file=ctx.files[0]["id"]))
    with pytest.raises(drops.DropError):
        drops.create(core, employee["id"], ctx.files[0]["id"], "Chef.txt")


# --- Warteschlange (Ægis auf dem Pi/Server) --------------------------------------------
def test_queue_for_remote_devices(ctx, admin, core):
    out = run(tools.save_to_computer(ctx, content="Bericht", filename="Bericht.txt", subfolder="Berichte"))
    assert out["bereit_zum_ablegen"] == "Bericht.txt" and out["ziel"] == "Ægis/Berichte"
    pending = admin.get("/api/drops?pending=true").json()
    assert pending["local"] is False and len(pending["drops"]) == 1
    drop = pending["drops"][0]
    assert drop["status"] == "wartet" and drop["subfolder"] == "Berichte" and admin.get(drop["url"]).content == b"Bericht"

    # Andere Nutzer sehen die Ablage nicht und können sie nicht abholen
    make_user(admin, EMPLOYEE)
    employee = login_as(admin.app, EMPLOYEE)
    assert employee.get("/api/drops").json()["drops"] == []
    assert employee.post(f"/api/drops/{drop['id']}/delivered", json={}).status_code == 404

    done = admin.post(f"/api/drops/{drop['id']}/delivered",
                      json={"path": "~/Documents/Ægis/Berichte/Bericht.txt", "device": "Mac"}).json()
    assert done["status"] == "abgelegt" and done["device"] == "Mac"
    assert admin.get("/api/drops?pending=true").json()["drops"] == []

    run(tools.save_to_computer(ctx, content="Zweiter", filename="Zwei.txt"))
    second = admin.get("/api/drops?pending=true").json()["drops"][0]
    assert admin.post(f"/api/drops/{second['id']}/dismiss").json()["status"] == "verworfen"
    assert admin.get("/api/drops?pending=true").json()["drops"] == []


def test_drop_through_chat_in_demo_mode(admin, folder):
    message, events = ask(admin, "Lege eine Notiz „Einkauf“ auf meinem Mac ab: Milch, Brot, Kaffee")
    assert (folder / "Einkauf.md").read_text("utf-8").startswith("# Einkauf")
    assert message["meta"]["drops"][0]["name"] == "Einkauf.md"
    assert "liegt auf Ihrem Rechner" in message["content"]
    assert any(e["type"] == "step_done" and e.get("drops") for e in events)
