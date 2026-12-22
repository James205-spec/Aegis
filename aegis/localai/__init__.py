"""Lokale KI: eigene Sprachmodelle auf dem Mac, dem Pi oder einem anderen Rechner im eigenen Netz (seit 0.25.0).

Bausteine
- ``hardware``: Hardware-Scanner (nur Standardbibliothek – dieselbe Datei läuft als Scanner auf fremden Rechnern).
- ``catalog``: Modellkatalog mit Speicherbedarf und Tempo-Schätzung je Hardware.
- ``ollama``: Client für die Laufzeit Ollama (Modelle laden, löschen, anlegen, Status).
- ``models``: Register der installierten Modelle (auch feingetunte, siehe Thread „Lokale Modelle feintunen“).
- ``service``: Modus Standard/Lokal, Rechner, Downloads, welcher Rechner ein Modell ausführt.
- ``relay``: Der Pi reicht Anfragen an den gekoppelten Mac weiter – das iPhone nutzt das lokale Modell, solange der
  Mac an und Ægis geöffnet ist. Der Mac baut die Verbindung selbst auf; auf dem Mac wird kein Port geöffnet.

Grundsatz: Im Lokal-Modus verlässt kein Text das eigene Netz. Jeder Aufruf eines Cloud-Anbieters wird auf das lokale
Modell umgeleitet oder abgelehnt (``aegis.llm.get_provider``) – nie stillschweigend in die Cloud geschickt.
"""
