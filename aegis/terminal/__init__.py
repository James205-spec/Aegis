"""Terminal in der Oberfläche (2026-12-09): „ein Terminal auf der Hauptseite oben rechts, in einer geilen
Ægis-Optik […] bis auf die run-Befehle soll das ein Terminal werden, das alle Funktionen eines Terminals hat“ und „IPs
speichern, die man benennen kann, um per SSH auf Server zuzugreifen“.

Aufbau
------
* ``sessions``: echte Shell in einem Pseudo-Terminal auf dem Gerät, auf dem Ægis läuft (Pi, Mac, PC). Linux/macOS über
  ``pty``, Windows über ``pywinpty`` (ConPTY); fehlt das, eine einfache Zeilen-Shell (``cmd.exe`` über Pipes). Die
  Ausgabe liegt in einem Ringpuffer – schließt man das Fenster, läuft die Sitzung weiter und steht beim Wiederkommen
  samt Verlauf da. Nur für Administratoren und erst nach Eingabe des Anmeldepassworts (``entsperren``).
* ``befehle``: ``run <werkzeug> …`` – OSINT, Personenprüfung, Adresse in 3D, Systemstatus und jedes Chat-Werkzeug.
  In der Shell ist ``run`` ein kleines Programm im ``PATH`` (``bin/run``), das über ``curl`` mit einem Schlüssel je
  Sitzung bei Ægis anfragt; die Ausgabe kommt farbig als Text zurück und steht deshalb auch im Verlauf. Ohne Shell
  (Nutzer ohne Admin-Rolle) ist das Terminal eine Ægis-Konsole nur mit ``run``.
* ``hosts``: benannte Server (Tabelle ``terminal_hosts``, gleicht sich zwischen den Geräten ab). Ægis schreibt daraus
  eine eigene SSH-Konfiguration, sodass ``ssh <name>`` in der Shell funktioniert; ein eigener Ægis-Schlüssel (ed25519)
  lässt sich erzeugen und auf den Server übertragen.
"""
