"""Einstieg für das Windows-Programm „Aegis-KI-Rechner.exe“ (PyInstaller packt aegis/rechner und
aegis/localai/hardware.py – nur Standardbibliothek)."""
import sys

from aegis.rechner import page  # noqa: F401 – wird erst zur Laufzeit geladen, muss aber ins Paket
from aegis.rechner.agent import main

if __name__ == "__main__":
    sys.exit(main())
