"""E-Mails lokal abrufen und verarbeiten (2026-11-27).

Ægis liest E-Mails dort, wo sie auf dem Mac oder PC ohnehin schon liegen – aus den Postfächern von Apple Mail,
Thunderbird und Outlook (Windows) oder aus einem Eingangsordner mit ``.eml``-/``.mbox``-Dateien. Ægis meldet sich
dabei bei keinem Mailserver an, braucht kein Passwort und ändert nichts an den Postfächern (nur lesen).

Danach verarbeitet Ægis jede Mail: Rechnungen (Aussteller, Betrag, Fälligkeit, Rechnungsnummer) und Aufgaben (wer
will bis wann was von mir) landen getrennt auf der Seite „E-Mails“. Aufgaben lassen sich mit einem Klick ins
Aufgaben-Board übernehmen.

Module: ``parse`` (eml, emlx, mbox), ``quellen`` (Fundorte und Leser je Programm), ``einordnen`` (Regeln + KI),
``store`` (Datenbank, Ausgabe, Suche), ``abruf`` (Quellen einrichten, Takt, Fortschritt, Telegram-Text).
"""
