"""Startet Ægis für den Oberflächentest „Verkehrskameras“ – wie ``e2e/serve_startseite.py``, alle Kamera-Quellen aus
``tests/kamera_fixtures.py``. Erfundene Hosts (*.example) gelten als öffentlich, damit Webcam-Links aus OpenStreetMap
abgeholt werden können."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

import serve_startseite  # noqa: E402
from aegis.osint import net  # noqa: E402
from tests import osint_fixtures as fx  # noqa: E402

if __name__ == "__main__":
    net.is_public_ip = fx.is_public_ip_for_tests
    net.resolve_public = lambda host: host.endswith(".example")
    serve_startseite.main()
