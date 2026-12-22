"""OSINT-Recherche: Erkenntnisse aus öffentlich zugänglichen Quellen – passiv, belegt und protokolliert.

Grundsätze, die der Code durchsetzt (nicht nur die Oberfläche):

* **Nur öffentliche Quellen über dokumentierte Schnittstellen.** DNS, RDAP, Zertifikatstransparenz-Logs,
  GLEIF, VIES, GDELT, Internet Archive und die amtlich veröffentlichten Sanktionslisten. Keine Anmeldung,
  keine Umgehung von Zugangssperren, kein Scraping von Diensten, die das untersagen.
* **Passiv.** Keine Port-Scans, keine Schwachstellentests, kein Erraten von Subdomains. Die Website eines
  Ziels wird höchstens wie bei einem normalen Besuch abgerufen (Startseite und ``security.txt``).
* **Zweckbindung (Art. 5 Abs. 1 lit. b DSGVO).** Jede Recherche braucht einen Zweck, der mit protokolliert
  wird. Über Privatpersonen wird nicht recherchiert; Namen werden ausschließlich lokal gegen die
  Sanktionslisten abgeglichen (gesetzliche Pflicht nach den EU-Sanktionsverordnungen).
* **Datensparsamkeit.** Personenbezogene Angaben aus RDAP (Namen, E-Mail, Telefon) werden verworfen.
* **Speicherbegrenzung.** Ergebnisse liegen in der AES-256-verschlüsselten Datenbank und werden nach der
  eingestellten Frist automatisch gelöscht.
* **Nachvollziehbarkeit.** Jede ausgehende Anfrage wird mit Quelle, Adresse, Status und Dauer protokolliert,
  jeder Befund trägt eine Quellenangabe mit Abrufzeitpunkt.
"""
