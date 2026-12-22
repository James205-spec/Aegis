"""Betrieb auf dem Raspberry Pi: ARM-taugliche Abhängigkeiten, Hauptschlüssel aus Datei/Credential,
Docker-Image, Installationsskript, systemd-Dienst und Caddy-Vorlagen."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aegis.crypto import KeyError_, KeyRing

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
# shellcheck kommt per pip (shellcheck-py) in dieselbe Umgebung wie pytest
SHELLCHECK = shutil.which("shellcheck") or shutil.which("shellcheck", path=str(Path(sys.executable).parent))


# --- Abhängigkeiten ---------------------------------------------------------------------------
def test_requirements_use_sqlcipher_with_arm64_wheels():
    lines = [line.split("#")[0].strip() for line in (ROOT / "requirements.txt").read_text().splitlines()]
    assert not any(line.startswith("sqlcipher3-binary") for line in lines), "sqlcipher3-binary hat keine ARM64-Pakete"
    assert any(re.fullmatch(r"sqlcipher3>=0\.6\.\d+", line) for line in lines)


def test_bundled_sqlcipher_encrypts_with_aes256():
    import sqlcipher3

    connection = sqlcipher3.connect(":memory:")
    assert connection.execute("PRAGMA cipher_version").fetchone()[0].startswith("4.")
    connection.execute(f"PRAGMA key = \"x'{'ab' * 32}'\"")
    assert connection.execute("PRAGMA cipher_provider").fetchone()[0]


# --- Hauptschlüssel -----------------------------------------------------------------------------
@pytest.fixture
def clean_env(monkeypatch):
    for name in ("AEGIS_MASTER_KEY", "AEGIS_MASTER_KEY_FILE", "CREDENTIALS_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_master_key_from_file(tmp_path, clean_env):
    key_file = tmp_path / "secret"
    key_file.write_text("cd" * 32 + "\n")
    clean_env.setenv("AEGIS_MASTER_KEY_FILE", str(key_file))
    keys = KeyRing.load(tmp_path / "data")
    assert keys.derive("x") == KeyRing(bytes.fromhex("cd" * 32)).derive("x")
    assert not (tmp_path / "data" / "master.key").exists()


def test_missing_master_key_file_is_an_error_not_a_new_key(tmp_path, clean_env):
    clean_env.setenv("AEGIS_MASTER_KEY_FILE", str(tmp_path / "fehlt"))
    with pytest.raises(KeyError_):
        KeyRing.load(tmp_path / "data")
    assert not (tmp_path / "data" / "master.key").exists()


def test_master_key_from_systemd_credential(tmp_path, clean_env):
    credentials = tmp_path / "credentials"
    credentials.mkdir()
    (credentials / "master.key").write_text("ef" * 32)
    clean_env.setenv("CREDENTIALS_DIRECTORY", str(credentials))
    keys = KeyRing.load(tmp_path / "data")
    assert keys.derive("x") == KeyRing(bytes.fromhex("ef" * 32)).derive("x")
    assert not (tmp_path / "data" / "master.key").exists()


def test_environment_value_wins_over_files(tmp_path, clean_env):
    (tmp_path / "f").write_text("cd" * 32)
    clean_env.setenv("AEGIS_MASTER_KEY_FILE", str(tmp_path / "f"))
    clean_env.setenv("AEGIS_MASTER_KEY", "ab" * 32)
    assert KeyRing.load(tmp_path).derive("x") == KeyRing(bytes.fromhex("ab" * 32)).derive("x")


# --- Docker -----------------------------------------------------------------------------------
def test_dockerfile_is_lean_and_arm_ready():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert re.search(r"^FROM python:3\.\d+-slim", dockerfile, re.M), "offizielles Multi-Arch-Image"
    assert "--only-binary=:all:" in dockerfile, "auf ARM64 nichts kompilieren"
    assert "compileall" in dockerfile
    assert "ARG OCR=1" in dockerfile
    assert "MALLOC_ARENA_MAX=2" in dockerfile
    assert "HEALTHCHECK" in dockerfile and "/api/health" in dockerfile
    assert re.search(r"^USER aegis$", dockerfile, re.M)


def test_dockerignore_keeps_the_build_context_small():
    rules = (ROOT / ".dockerignore").read_text().splitlines()
    assert rules[rules.index("*")] == "*"
    assert "!aegis/" in rules and "!requirements.txt" in rules


def test_compose_offers_https_for_the_app():
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "profiles: [\"https\"]" in compose and "caddy:2-alpine" in compose
    assert "./deploy/caddy/Caddyfile.docker:/etc/caddy/Caddyfile:ro" in compose
    caddyfile = (DEPLOY / "caddy" / "Caddyfile.docker").read_text()
    assert "reverse_proxy aegis:8000" in caddyfile and "flush_interval -1" in caddyfile


# --- Installationsskript ---------------------------------------------------------------------------
def test_install_script_is_valid_bash():
    for script in ("install.sh", "test-install.sh"):
        subprocess.run(["bash", "-n", str(DEPLOY / script)], check=True)
        assert (DEPLOY / script).stat().st_mode & 0o111, f"{script} ist nicht ausführbar"


@pytest.mark.skipif(not SHELLCHECK, reason="shellcheck nicht installiert")
def test_install_script_passes_shellcheck():
    subprocess.run([SHELLCHECK, "-x", str(DEPLOY / "install.sh"), str(DEPLOY / "test-install.sh")], check=True)


def test_install_script_help_runs_without_root():
    result = subprocess.run(["bash", str(DEPLOY / "install.sh"), "--help"], capture_output=True, text=True, check=True)
    for option in ("--domain", "--tailscale", "--http-only", "--no-ocr", "--uninstall"):
        assert option in result.stdout
    assert "set -euo" not in result.stdout


def test_install_script_guards():
    script = (DEPLOY / "install.sh").read_text()
    assert 'die "This is a 32-bit system' in script and "64-bit" in script
    assert "Python 3.11 or newer" in script
    # Schlüssel: nur root, getrennt von den Daten; vorhandener Schlüssel wird nie überschrieben
    assert 'chmod 600 "$CONF/master.key"' in script
    assert 'if [ ! -s "$CONF/master.key" ]' in script
    # Hinter HTTPS: Ægis nur lokal erreichbar und Cookies nur verschlüsselt
    assert "HOST=127.0.0.1\nSECURE=1" in script


def test_systemd_unit_is_hardened():
    unit = (DEPLOY / "aegis.service").read_text()
    for directive in ("User=aegis", "NoNewPrivileges=yes", "ProtectSystem=strict", "ReadWritePaths=@DATA@",
                      "ProtectHome=yes", "PrivateTmp=yes", "LoadCredential=master.key:@CONF@/master.key",
                      "Restart=on-failure", "UMask=0077", "MALLOC_ARENA_MAX=2", "CapabilityBoundingSet="):
        assert directive in unit, directive
    assert "AEGIS_MASTER_KEY=" not in unit, "Schlüssel nie in die Unit schreiben"


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="systemd-analyze nicht vorhanden")
def test_systemd_unit_passes_systemd_analyze(tmp_path):
    for name in ("prefix/venv/bin", "prefix/app", "conf", "data"):
        (tmp_path / name).mkdir(parents=True)
    python = tmp_path / "prefix/venv/bin/python"
    python.symlink_to(shutil.which("python3"))
    (tmp_path / "conf/aegis.env").write_text("AEGIS_PORT=8000\n")
    (tmp_path / "conf/master.key").write_text("ab" * 32)
    unit = (DEPLOY / "aegis.service").read_text().replace("@PREFIX@", str(tmp_path / "prefix")) \
        .replace("@CONF@", str(tmp_path / "conf")).replace("@DATA@", str(tmp_path / "data")).replace("User=aegis\nGroup=aegis\n", "")
    (tmp_path / "aegis.service").write_text(unit)
    result = subprocess.run(["systemd-analyze", "verify", "--man=no", str(tmp_path / "aegis.service")],
                            capture_output=True, text=True)
    problems = [line for line in result.stderr.splitlines()
                if "aegis.service" in line and not re.search(r"Failed to (connect|create)|bus|Read-only", line)]
    assert not problems, result.stderr


def test_caddy_templates():
    lokal = (DEPLOY / "caddy" / "Caddyfile.lokal").read_text()
    assert "tls internal" in lokal and "auto_https disable_redirects" in lokal and "skip_install_trust" in lokal
    assert "path /certificate /zertifikat" in lokal and "application/x-x509-ca-cert" in lokal
    assert "redir https://{host}{uri} 308" in lokal
    for name in ("Caddyfile.lokal", "Caddyfile.domain"):
        template = (DEPLOY / "caddy" / name).read_text()
        assert "@HOSTS@ {" in template and "reverse_proxy 127.0.0.1:@PORT@" in template and "flush_interval -1" in template
        assert "Set up by Ægis" in template, "the mark by which updates and uninstalling recognise the file"


def test_install_script_offers_the_move_from_the_mac():
    result = subprocess.run(["bash", str(DEPLOY / "install.sh"), "--help"], capture_output=True, text=True, check=True)
    assert "--transfer" in result.stdout
    script = (DEPLOY / "install.sh").read_text()
    # Code nur bei Erstinstallation oder auf Wunsch, angelegt als Dienstkonto (nicht als root lesbar abgelegt)
    assert 'if [ "$FIRST_INSTALL" = 1 ] || [ "$UEBERNAHME" = 1 ]; then' in script
    assert 'runuser -u "$SERVICE_USER" -- env AEGIS_DATA_DIR="$DATA"' in script
    assert "-m aegis.migration" in script and "--ersetzen" in script


def test_tailscale_mode_is_reachable_only_from_the_tailnet():
    script = (DEPLOY / "install.sh").read_text()
    tailscale = script.split("  tailscale)\n", 1)[1].split("    ;;\n", 1)[0]
    assert "remove_caddy_config" in tailscale  # kein Zugang mehr aus dem Heimnetz
    assert 'tailscale serve --bg "$PORT"' in tailscale and "funnel" not in tailscale.replace("no Funnel", "")
    assert "tailscale up" in tailscale
