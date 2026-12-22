"""Laufzeit-Konfiguration aus Umgebungsvariablen."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "ja", "on"}


@dataclass
class Config:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = 8000
    secure_cookies: bool = False
    max_upload_mb: int = 50
    max_unzip_mb: int = 500
    max_media_mb: int = 2048  # Videos/Audio für den Metadaten-Check (werden gestreamt, nicht in den Speicher geladen)
    session_days: int = 7
    # Hintergrunddienste (Telegram-Polling, Erinnerungen) – in Tests abschaltbar
    background: bool = True
    # Verzögerung des Demo-Anbieters pro Wort (nur für die Optik beim Streamen)
    demo_delay: float = 0.015
    # Mac-App: Zugangsschlüssel, den jede Anfrage tragen muss (siehe aegis/desktop.py)
    desktop_token: str | None = None
    # Ablage auf dem Rechner (siehe aegis/drops.py): fester Ordner oder JSON-Datei der Mac-App mit {"folder": …}
    drop_dir: str | None = None
    drop_config: str | None = None
    # Needed for creating the first account (deploy/docker.sh sets it); empty = not needed, e.g. in the Mac app
    setup_code: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            data_dir=Path(os.environ.get("AEGIS_DATA_DIR", "./data")).resolve(),
            host=os.environ.get("AEGIS_HOST", "127.0.0.1"),
            port=int(os.environ.get("AEGIS_PORT", "8000")),
            secure_cookies=_bool(os.environ.get("AEGIS_SECURE_COOKIES")),
            max_upload_mb=int(os.environ.get("AEGIS_MAX_UPLOAD_MB", "50")),
            max_unzip_mb=int(os.environ.get("AEGIS_MAX_UNZIP_MB", "500")),
            max_media_mb=int(os.environ.get("AEGIS_MAX_MEDIA_MB", "2048")),
            session_days=int(os.environ.get("AEGIS_SESSION_DAYS", "7")),
            background=_bool(os.environ.get("AEGIS_BACKGROUND"), True),
            demo_delay=float(os.environ.get("AEGIS_DEMO_DELAY", "0.015")),
            desktop_token=os.environ.get("AEGIS_DESKTOP_TOKEN") or None,
            drop_dir=os.environ.get("AEGIS_DROP_DIR") or None,
            drop_config=os.environ.get("AEGIS_DROP_CONFIG") or None,
            setup_code=(os.environ.get("AEGIS_SETUP_CODE") or "").strip(),
        )
