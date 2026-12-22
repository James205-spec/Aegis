"""Startet Ægis für den Oberflächentest „Pi zieht, Mac und PC bauen sich selbst“ (e2e/geraete-update.mjs): Pi und Mac.

- Pi: eigenes Ægis auf einem freien Port, folgt main und läuft mit Stand 5e0c9a1 (Quellstand liegt bereit, wie nach
  jedem ``install.sh`` aus dem Git-Klon).
- Mac: das Ægis, das der Browser öffnet (``AEGIS_PORT``), mit dem Pi gekoppelt und als Mac-App eingestuft. Gebaut
  wird mit einem nachgestellten ``desktop/macos/build.sh`` (dauert ein paar Sekunden, legt eine App ab), der Austausch
  der laufenden App (osascript, ditto, open) wird nur vorbereitet, nicht ausgeführt.
"""
from __future__ import annotations

import io
import hashlib
import json
import socket
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aegis import geraete_update as gu  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from aegis.routers.auth import create_user  # noqa: E402

ADMIN = ("Robin Falk", "robin@nordlicht.example", "Nordlicht-Admin-2026")
VERSION = "0.49.2"
PI_COMMIT = "5e0c9a1" + "0" * 33
MAC_COMMIT = "4f9056f" + "0" * 33
FAKE_BUILD = """#!/bin/bash
echo "▸ Ægis $AEGIS_VERSION für arm64"
sleep 12
mkdir -p "$AEGIS_MAC_OUT/Ægis.app/Contents/MacOS"
echo "Fertig: $AEGIS_MAC_OUT/Ægis.app"
"""
work = Path(tempfile.mkdtemp(prefix="aegis-geraete-update-e2e-"))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def serve(app, port: int) -> None:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)


def publish_release(app_dir: Path) -> None:
    buffer = io.BytesIO()
    files = {"aegis/__init__.py": f'__version__ = "{VERSION}"\n', "aegis/STAND": f"{PI_COMMIT} {time.time() - 900:.0f}\n",
             "requirements.txt": "fastapi\n", "desktop/macos/build.sh": FAKE_BUILD, "CHANGELOG.md": "# Änderungen\n"}
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    archive = buffer.getvalue()
    (app_dir / "aegis").mkdir(parents=True)
    (app_dir / "aegis" / "__init__.py").write_text(f'__version__ = "{VERSION}"\n')
    (app_dir / "quellstand.tar.gz").write_bytes(archive)
    (app_dir / "quellstand.sha256").write_text(hashlib.sha256(archive).hexdigest())
    (app_dir / "COMMIT").write_text(PI_COMMIT)
    (app_dir / "STAND_ZEIT").write_text(f"{time.time() - 900:.0f}\n")


def main() -> None:
    publish_release(work / "pi-app")
    gu.APP_DIR = work / "pi-app"

    # Pi
    pi_port = free_port()
    pi_app = create_app(Config(data_dir=work / "pi", background=False, demo_delay=0.0))
    pi = pi_app.state.core
    create_user(pi, *ADMIN, "admin")
    pi.set("company_name", "Nordlicht GmbH")
    now = time.time()
    folder = pi.config.data_dir / "selbst-update"
    folder.mkdir()
    (folder / "status.json").write_text(json.dumps({
        "aktiv": True, "zustand": "aktualisiert", "meldung": "Ægis wurde auf Stand 5e0c9a1 aktualisiert.",
        "geprueft_am": now - 120, "zweig": "main", "quelle": "zweig",
        "installiert": {"commit": "5e0c9a1", "version": VERSION}, "verfuegbar": {"commit": "5e0c9a1", "version": VERSION},
        "letztes_update": {"am": now - 600, "von": "4f9056f", "auf": "5e0c9a1", "commit": "5e0c9a1"},
        "fehlgeschlagen": None, "intervall_min": 15, "naechste_pruefung": now + 780,
        "verlauf": [{"am": now - 600, "art": "aktualisiert", "text": "4f9056f → 5e0c9a1"},
                    {"am": now - 86400, "art": "aktualisiert", "text": "fd55330 → 4f9056f"}],
    }), encoding="utf-8")
    serve(pi_app, pi_port)
    pi_url = f"http://127.0.0.1:{pi_port}"
    device = pi.sync.create_device("Robins MacBook Pro")

    # Mac: das Ægis im Browser
    app = create_app(Config.from_env())
    core = app.state.core
    create_user(core, *ADMIN, "admin")
    core.sync.enable()
    core.sync.save_client(pi_url, {"device_id": device["device_id"], "secret": device["secret"], "seqs": {},
                                   "server_name": "Nordlicht GmbH"})
    bundle = work / "Applications" / "Ægis.app"
    (bundle / "Contents" / "Resources" / "python" / "bin").mkdir(parents=True)
    swaps: list = []

    def spawn(args, cwd, env=None):
        if args[-1].endswith("tauschen.sh"):
            swaps.append(args)  # die laufende App wird hier nicht beendet
            return 0
        return gu._spawn_detached(args, cwd, env)

    gu._updaters[id(core)] = gu.DeviceUpdater(core, kind="mac", spawn=spawn,
                                               busy=lambda: ["eine Antwort wird geschrieben"],
                                               executable=str(bundle / "Contents/Resources/python/bin/python3"),
                                               stand=lambda: (MAC_COMMIT, time.time() - 86400))
    gu._updaters[id(core)].set_mode("von_hand")
    import os

    if os.environ.get("AEGIS_E2E_SZENARIO") == "windows-selbstheilung":
        # PC (e2e/selbstheilung.mjs): Der Bau des Stands vom Pi scheiterte zweimal, der dritte Versuch kommt von selbst.
        # Updates ohne Nachfrage sind eingerichtet, die Aufgabe für geschlossene App noch nicht.
        pc = gu.DeviceUpdater(core, kind="windows", spawn=spawn, stand=lambda: (MAC_COMMIT, time.time() - 86400),
                              tasks=lambda name: name == gu.INSTALL_TASK)
        gu._updaters[id(core)] = pc
        pc.set_mode("automatisch")
        now = time.time()
        reason = "Bau endete mit Fehler (FEHLER: pip install fehlgeschlagen (Exit-Code 1))."
        failed = {"commit": PI_COMMIT, "stand": PI_COMMIT[:7], "version": VERSION, "fehler": reason,
                  "am": now - 300, "versuche": 2}
        pc._write(gu.STATUS_FILE, {
            "zustand": "fehler", "fehlgeschlagen": failed, "geprueft_am": now - 60,
            "meldung": f"Update auf Stand {PI_COMMIT[:7]} gescheitert: {reason} Ægis läuft unverändert weiter. "
                       f"Neuer Versuch um {time.strftime('%H:%M', time.localtime(now - 300 + gu.RETRY_STEPS[1]))}.",
            "verlauf": [{"am": now - 300, "art": "fehler", "text": f"Stand {PI_COMMIT[:7]}: {reason} (Versuch 2)"},
                        {"am": now - 1200, "art": "fehler", "text": f"Stand {PI_COMMIT[:7]}: {reason}"},
                        {"am": now - 86400, "art": "aktualisiert", "text": "auf Stand 4f9056f aktualisiert"}]})
    if os.environ.get("AEGIS_E2E_SZENARIO") == "ohne-server":
        # A Mac that was never paired (e2e/update-ohne-server.mjs): GitHub is simulated, the build is the same as above
        core.sync.disconnect()
        source = (work / "pi-app" / "quellstand.tar.gz").read_bytes()
        gu.github_stand.latest = lambda: {"commit": PI_COMMIT, "stand": PI_COMMIT[:7], "zeit": time.time() - 900,
                                          "version": gu.__version__, "tag": ""}
        gu.github_stand.download = lambda commit, target, limit, deadline: target.write_bytes(source)
        gu.github_stand.unpack = lambda archive, target, release, extract: extract(archive, target) or VERSION
    print(json.dumps({"pi": pi_url}), flush=True)

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["AEGIS_PORT"]), log_level="warning")


if __name__ == "__main__":
    main()
