"""deploy/docker.sh: the one-line Docker install, run for real with a stand-in for docker and a local download.

The real image is built and started by deploy/test-docker.sh (needs Docker)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy/docker.sh"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")

FAKE_DOCKER = r"""#!/bin/sh
echo "$*" >> "$FAKE/calls"
case "$1" in
  volume) [ -f "$FAKE/volume" ] ;;
  info) [ ! -f "$FAKE/off" ] ;;
esac
"""
FAKE_CURL = r"""#!/bin/sh
for last; do :; done
case "$*" in
  */api/health*) [ ! -f "$FAKE/dead" ] ;;
  */api/auth/status*) cat "$FAKE/status" ;;
  *) cp "$FAKE/source.tar.gz" "$last" ;;
esac
"""


@pytest.fixture
def machine(tmp_path):
    fake = tmp_path / "fake"
    bin_dir = fake / "bin"
    bin_dir.mkdir(parents=True)
    for name, text in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    (fake / "status").write_text('{"setup_required":true,"setup_code":true}')
    with tarfile.open(fake / "source.tar.gz", "w:gz") as tar:
        tar.add(ROOT / "docker-compose.yml", "Aegis-main/docker-compose.yml")

    class Machine:
        home = tmp_path / "home"
        aegis = home / "aegis"
        env_file = aegis / ".env"

        def run(self, *options: str) -> subprocess.CompletedProcess:
            """Exactly like ``curl … | sh -s -- options``."""
            self.home.mkdir(exist_ok=True)
            return subprocess.run(["sh", "-s", "--", *options], input=SCRIPT.read_text(), text=True, capture_output=True, timeout=30, cwd=tmp_path,
                                  env={"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(self.home), "FAKE": str(fake), "AEGIS_WAIT_SECONDS": "0"})

        def env(self) -> dict[str, str]:
            return dict(line.split("=", 1) for line in self.env_file.read_text().splitlines() if line and not line.startswith("#"))

        def calls(self) -> str:
            return (fake / "calls").read_text() if (fake / "calls").exists() else ""

    machine = Machine()
    machine.fake = fake
    return machine


def test_one_line_installs_and_prints_the_link(machine):
    result = machine.run()
    assert result.returncode == 0, result.stderr
    env = machine.env()
    assert re.fullmatch(r"[0-9a-f]{64}", env["AEGIS_MASTER_KEY"])
    assert re.fullmatch(r"([A-HJ-NP-Z2-9]{4}-){2}[A-HJ-NP-Z2-9]{4}", env["AEGIS_SETUP_CODE"])
    assert env["AEGIS_BIND"] == "127.0.0.1"  # nobody else in the network, unless asked for
    assert f"http://localhost:8000/#/?code={env['AEGIS_SETUP_CODE']}" in result.stdout
    assert env["AEGIS_MASTER_KEY"] not in result.stdout + result.stderr + machine.calls()
    assert machine.env_file.stat().st_mode & 0o777 == 0o600
    assert (machine.aegis / "source/docker-compose.yml").stat().st_mode & 0o044 == 0o044  # the container user reads the source
    assert "up -d --build" in machine.calls()


def test_running_it_again_updates_and_keeps_key_and_options(machine):
    assert machine.run("--port", "9000", "--ollama").returncode == 0
    before = machine.env()
    (machine.fake / "status").write_text('{"setup_required":false,"setup_code":false}')
    (machine.aegis / "source/left-over").write_text("from the old version")
    result = machine.run("--ollama")
    assert result.returncode == 0 and "up to date" in result.stdout and before["AEGIS_SETUP_CODE"] not in result.stdout
    assert machine.env() == before and before["COMPOSE_PROFILES"] == "ollama" and before["AEGIS_PORT"] == "9000"
    assert not (machine.aegis / "source/left-over").exists()


def test_two_installations_never_share_a_key(machine):
    machine.run()
    first = machine.env()
    machine.env_file.unlink()
    machine.run()
    assert machine.env()["AEGIS_MASTER_KEY"] != first["AEGIS_MASTER_KEY"]


def test_existing_data_without_its_key_is_never_covered_by_a_new_key(machine):
    (machine.fake / "volume").touch()
    result = machine.run()
    assert result.returncode == 1 and "key is missing" in result.stderr
    assert not machine.env_file.exists() and " up " not in machine.calls()


def test_https_and_network(machine):
    machine.run("--domain", "ai.example.com", "--mail", "it@example.com")
    env = machine.env()
    assert (env["AEGIS_DOMAIN"], env["AEGIS_TLS"], env["AEGIS_SECURE_COOKIES"], env["COMPOSE_PROFILES"]) == ("ai.example.com", "it@example.com", "1", "https")
    assert env["AEGIS_BIND"] == "127.0.0.1"
    machine.run("--network", "--ollama")
    assert machine.env()["AEGIS_BIND"] == "0.0.0.0" and machine.env()["COMPOSE_PROFILES"] == "https,ollama"


@pytest.mark.parametrize("options", [("--port", "80; rm"), ("--domain", "a b"), ("--domain",), ("--what",)])
def test_wrong_options_change_nothing(machine, options):
    result = machine.run(*options)
    assert result.returncode == 1 and result.stderr.strip()
    assert not machine.aegis.exists()


def test_clear_words_when_docker_is_off_or_ægis_does_not_start(machine):
    (machine.fake / "off").touch()
    assert "Docker isn't running" in machine.run().stderr
    (machine.fake / "off").unlink()
    (machine.fake / "dead").touch()
    result = machine.run()
    assert result.returncode == 1 and "doesn't answer" in result.stderr


def test_half_a_download_of_the_script_does_nothing(machine):
    lines = SCRIPT.read_text().splitlines()
    assert lines[-1] == 'main "$@"' and not [line for line in lines[:-1] if line.startswith("main ")]


def test_stop_keeps_the_data(machine):
    machine.run()
    assert machine.run("--stop").returncode == 0
    last = machine.calls().strip().splitlines()[-1]
    assert last.endswith(" down") and "-v" not in last.split() and machine.env_file.exists()


@pytest.mark.skipif(not shutil.which("docker"), reason="docker isn't installed")
def test_compose_file_understands_what_the_script_writes(machine):
    machine.run("--ollama", "--domain", "ai.example.com")
    result = subprocess.run(["docker", "compose", "--env-file", str(machine.env_file), "-f", str(ROOT / "docker-compose.yml"), "config"],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "host_ip: 127.0.0.1" in result.stdout and "ollama/ollama" in result.stdout and "caddy" in result.stdout
