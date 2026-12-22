"""Ægis for the UI test "Backups" (e2e/sicherung.mjs): the external disk is a folder, everything else is real.

AEGIS_E2E_DISK is the "disk". If it doesn't exist, the disk is unplugged. AEGIS_E2E_HOST is the name of the device.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import sicherung  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402

DISK = Path(os.environ["AEGIS_E2E_DISK"])
real_disk = sicherung._disk

sicherung.mount_points = lambda: [DISK] if DISK.is_dir() else []
sicherung.device_label = lambda: os.environ.get("AEGIS_E2E_HOST", "aegis-pi")
sicherung._disk = lambda core, path: {**real_disk(core, path), "gleiche_platte": False, "frei": 812 * 1024**3, "gesamt": 931 * 1024**3}

if __name__ == "__main__":
    uvicorn.run(create_app(Config.from_env()), host="127.0.0.1", port=int(os.environ["AEGIS_PORT"]), log_level="warning")
