"""KI-Radar: Ægis beobachtet laufend, was es in der KI-Welt Neues gibt.

* ``catalog``  – die mitgelieferten Quellen (Modell-Listen, Hugging Face, GitHub, Blogs, Changelogs, Profile)
* ``net``      – ausgehende Anfragen: nur öffentliche Adressen, bedingte Abrufe (ETag), robots.txt
* ``adapters`` – je Quellenart ein Leser, der Einträge liefert
* ``classify`` – Art, Wichtigkeit und Thema eines Eintrags
* ``service``  – Speichern, Takt, Mitteilungen, Verwaltung der Quellen

Grundsätze: Ægis liest nur, was Anbieter dafür vorsehen – offizielle APIs, RSS-Feeds und öffentliche Webseiten
(mit Rücksicht auf robots.txt). X und Instagram ausschließlich über die offiziellen APIs der Plattformen; es gibt
keinen Abruf an deren Nutzungsbedingungen vorbei (keine Anmeldung, kein Auslesen der Web-Oberfläche, keine
mitgelieferten RSS-Brücken).
"""
