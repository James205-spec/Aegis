"""Ægis KI-Rechner: macht einen PC (Windows, auch Linux oder Mac) zum Rechenknoten für Ægis (seit 0.32.0).

Auf dem PC läuft Ollama wie gewohnt nur auf 127.0.0.1. Davor sitzt der KI-Rechner (``agent.py``, Port 11435): Er
koppelt Ægis-Installationen mit einem Einmal-Code, reicht nur angemeldete Anfragen an Ollama weiter und zeigt am PC
eine Statusseite. Ægis (Mac-App, Pi) spricht ihn wie ein Ollama an – mit Zugangsschlüssel (aegis/localai/service.py).

Nur Standardbibliothek (plus ``aegis.localai.hardware``, ebenfalls nur Standardbibliothek): Der Windows-Installer
(desktop/windows) packt genau diese Dateien mit PyInstaller.
"""
