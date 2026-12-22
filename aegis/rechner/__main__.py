"""``python -m aegis.rechner`` – startet den Ægis KI-Rechner (siehe agent.py).

Die Windows-App startet ihn mit ``pythonw.exe`` (ohne Konsole): Dort fehlen stdout und stderr – ohne Ersatz bräche
schon die erste Fehlermeldung eines Server-Threads den KI-Rechner ab."""
import os
import sys

for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115

from .agent import main  # noqa: E402

sys.exit(main())
