"""deploy/backup-disk.sh: connects a disk for the backups – never formats, never opens more than that one place."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "backup-disk.sh"
needs_root = pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() != 0 or not shutil.which("systemd-escape"),
                                reason="needs root on Linux with systemd-escape")


def run(tmp_path, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "AEGIS_USER": "nobody", "AEGIS_SYSTEMD_DIR": str(tmp_path / "systemd"),
                               "AEGIS_BACKUP_MOUNT": str(tmp_path / "mnt"), **env})


@pytest.fixture
def loop_disk(tmp_path):
    image = tmp_path / "disk.img"
    with image.open("wb") as file:
        file.truncate(32 * 1024 * 1024)
    if not shutil.which("mkfs.ext4") or subprocess.run(["mkfs.ext4", "-q", str(image)], capture_output=True).returncode:
        pytest.skip("no mkfs.ext4")
    made = subprocess.run(["losetup", "-f", "--show", str(image)], capture_output=True, text=True)
    if made.returncode:
        pytest.skip("no loop devices here")
    (tmp_path / "systemd").mkdir()
    yield made.stdout.strip()
    subprocess.run(["umount", str(tmp_path / "mnt")], capture_output=True)
    subprocess.run(["losetup", "-d", made.stdout.strip()], capture_output=True)


@needs_root
def test_a_folder_gets_exactly_one_write_permission(tmp_path):
    disk = tmp_path / "platte"
    disk.mkdir()
    done = run(tmp_path, str(disk), AEGIS_BACKUP_ANY_PLACE="1")
    assert done.returncode == 0, done.stderr
    dropin = (tmp_path / "systemd/aegis.service.d/sicherung.conf").read_text()
    assert [line for line in dropin.splitlines() if line.startswith("ReadWritePaths")] == [f'ReadWritePaths=-"{disk}"']
    assert (disk / "Aegis-Sicherung").stat().st_mode & 0o777 == 0o700
    assert run(tmp_path, "--remove").returncode == 0
    assert not (tmp_path / "systemd/aegis.service.d").exists() and (disk / "Aegis-Sicherung").is_dir()


@needs_root
@pytest.mark.parametrize("place", ["/", "/etc", "/root", "/usr", "/tmp"])
def test_system_folders_are_refused(tmp_path, place):
    done = run(tmp_path, place)
    assert done.returncode == 1 and "off limits" in done.stderr and not (tmp_path / "systemd").exists()


@needs_root
def test_a_partition_is_mounted_by_its_id(tmp_path, loop_disk):
    done = run(tmp_path, loop_disk)
    if "mount" in done.stderr and "permitted" in done.stderr:
        pytest.skip("mounting isn't allowed here")
    assert done.returncode == 0, done.stderr
    [unit] = (tmp_path / "systemd").glob("*.mount")
    text = unit.read_text()
    assert "What=/dev/disk/by-uuid/" in text and "nosuid,nodev,noexec" in text and "WantedBy=dev-disk-by" in text
    assert (tmp_path / "mnt/lost+found").is_dir(), "the content of the disk is untouched"


@needs_root
def test_an_empty_disk_is_never_formatted(tmp_path, loop_disk):
    subprocess.run(["wipefs", "-aq", loop_disk], check=True)
    before = Path(loop_disk).open("rb").read(1 << 20)
    done = run(tmp_path, loop_disk)
    assert done.returncode == 1 and "has no file system" in done.stderr
    assert Path(loop_disk).open("rb").read(1 << 20) == before


def test_the_script_contains_no_formatting_command():
    code = [line for line in SCRIPT.read_text().splitlines() if "sudo mkfs" not in line]
    assert not any(word in line for line in code for word in ("mkfs", "wipefs", "parted", "fdisk", " dd "))
