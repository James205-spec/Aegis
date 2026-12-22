"""Desktop-Zugriff: Ægis bedient bei Bedarf den Mac oder Windows-PC – aber nur nach ausdrücklicher Erlaubnis.

Jeder Zugriff ist eine Anfrage mit genau aufgeführten Schritten (Bildschirmfoto, Programm öffnen, Text eintippen …).
Ausgeführt wird erst, wenn der Besitzer des Rechners im Chat oder in Telegram auf „Erlauben“ tippt. Ein „Ja“ im
Text, ein Sprachmodell oder ein anderer Rechner kann eine Anfrage nie selbst freigeben.

* ``aktionen``  – welche Schritte es gibt, Prüfung und Beschreibung für die Bestätigungskarte
* ``plattform`` – die Umsetzung auf macOS und Windows (und eine nachgebaute für Tests)
* ``service``   – Anfragen, Entscheidung, Ausführung auf dem Zielrechner, Telegram-Knöpfe, Protokoll
"""
