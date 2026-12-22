"""e2e/changed.mjs runs only the UI flows a change touches (Q1, nightly list)."""
from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAP = json.loads((ROOT / "e2e" / "flows.json").read_text(encoding="utf-8"))
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


def chosen(*files: str) -> set[str]:
    out = subprocess.run([NODE, str(ROOT / "e2e" / "changed.mjs"), "--list", "--files", *files], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1]
    return set(out.partition("): ")[2].split(", ")) - {""}


def test_the_map_names_only_files_and_flows_that_exist():
    files = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if ".venv" not in p.parts and "node_modules" not in p.parts]
    for area in [MAP["core"], *MAP["areas"].values()]:
        for pattern in area["files"]:
            assert fnmatch.filter(files, pattern.replace("**", "*")), f"{pattern}: no such file"
    parts = set(re.search(r"KNOWN_PARTS = \[([^\]]+)\]", (ROOT / "e2e" / "run.mjs").read_text(encoding="utf-8")).group(1)
                .replace("'", "").replace(" ", "").split(","))
    for area in [MAP["core"], *MAP["areas"].values()]:
        for flow in area["flows"]:
            name, _, part = flow.partition(":")
            assert (ROOT / "e2e" / f"{name}.mjs").exists(), flow
            assert not part or part in parts, flow
    assert {f"run:{p}" for p in parts} <= set(MAP["core"]["flows"]), "a change to the core runs every part of run.mjs"


@needs_node
def test_a_change_runs_only_the_flows_it_touches():
    assert chosen("aegis/web/js/views/radar.js") == {"radar"}
    assert chosen("docs/roadmap.md", "CHANGELOG.md", "aegis/__init__.py") == set()
    osint = chosen("aegis/osint/person.py")
    assert {"run:person", "run:osint", "tiefenrecherche"} <= osint and "feintuning" not in osint
    # a flow follows its own script, its test server and the fixtures behind it
    assert "terminal" in chosen("e2e/terminal.mjs")
    assert {"mails", "mails-entwurf"} <= chosen("tests/mail_fixtures.py")
    assert "radar" in chosen("tests/radar_fixtures.py")


@needs_node
def test_core_and_unknown_files_run_the_core_flows():
    core = set(MAP["core"]["flows"])
    assert core <= chosen("aegis/web/js/ui.js")
    assert core <= chosen("aegis/something_new.py")
