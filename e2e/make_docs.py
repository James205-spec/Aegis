"""Erzeugt Beispieldokumente einer fiktiven Firma für den Oberflächentest und die Screenshots."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

HANDBUCH = [
    ("Mitarbeiterhandbuch der Nordlicht GmbH", [
        "Dieses Handbuch regelt die Zusammenarbeit bei der Nordlicht GmbH. Es gilt für alle Mitarbeitenden an "
        "den Standorten Hamburg und Bremen.",
        "Die Kernarbeitszeit liegt zwischen 10 und 15 Uhr. Gleitzeit ist von 7 bis 20 Uhr möglich. "
        "Mobiles Arbeiten ist an bis zu drei Tagen pro Woche nach Absprache mit der Teamleitung erlaubt.",
    ]),
    ("Urlaub und Abwesenheit", [
        "Alle Mitarbeitenden haben Anspruch auf 30 Tage Urlaub pro Kalenderjahr. Urlaubsanträge müssen mindestens "
        "zwei Wochen vorher bei der Teamleitung eingereicht werden.",
        "Resturlaub verfällt am 31. März des Folgejahres. Bei Krankheit ist ab dem dritten Kalendertag eine "
        "ärztliche Bescheinigung vorzulegen.",
    ]),
    ("Probezeit und Kündigung", [
        "Die Probezeit beträgt sechs Monate. Während der Probezeit gilt eine Kündigungsfrist von zwei Wochen.",
        "Nach der Probezeit beträgt die Kündigungsfrist drei Monate zum Monatsende.",
    ]),
]
REISEKOSTEN = [
    ("Reisekostenrichtlinie", [
        "Dienstreisen müssen vor Reiseantritt von der Teamleitung genehmigt werden. Bahnfahrten erfolgen in der "
        "zweiten Klasse, Flüge innerhalb Deutschlands nur bei mehr als fünf Stunden Bahnfahrt.",
        "Die Verpflegungspauschale beträgt 28 Euro pro vollem Reisetag und 14 Euro für An- und Abreisetage.",
    ]),
    ("Abrechnung", [
        "Belege sind innerhalb von vier Wochen nach Reiseende über das Formular R-12 einzureichen. "
        "Hotelkosten werden bis 140 Euro pro Nacht übernommen.",
        "Die Kilometerpauschale für Fahrten mit dem privaten Pkw beträgt 0,30 Euro pro Kilometer.",
    ]),
]


def pdf(path: Path, sections: list[tuple[str, list[str]]]) -> None:
    styles = getSampleStyleSheet()
    flow = []
    for index, (title, paragraphs) in enumerate(sections):
        if index:
            flow.append(PageBreak())
        flow.append(Paragraph(title, styles["Title"] if index == 0 else styles["Heading1"]))
        flow.append(Spacer(1, 14))
        for text in paragraphs:
            flow.append(Paragraph(text, styles["BodyText"]))
            flow.append(Spacer(1, 10))
    SimpleDocTemplate(path if hasattr(path, "write") else str(path), pagesize=A4, title=sections[0][0]).build(flow)


def main(target: str) -> None:
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    pdf(out / "Mitarbeiterhandbuch.pdf", HANDBUCH)
    pdf(out / "Reisekostenrichtlinie.pdf", REISEKOSTEN)
    doc = Document()
    doc.add_heading("IT-Sicherheitsrichtlinie", 1)
    doc.add_paragraph("Passwörter müssen mindestens zwölf Zeichen lang sein und werden im Passwortmanager verwaltet.")
    doc.add_paragraph("Kundendaten dürfen ausschließlich auf verschlüsselten Laufwerken gespeichert werden.")
    doc.add_paragraph("Sicherheitsvorfälle sind unverzüglich an it-sicherheit@nordlicht.example zu melden.")
    doc.save(out / "IT-Sicherheitsrichtlinie.docx")
    # Ein Angebot mit verräterischen Metadaten – für die Datei-Prüfung der OSINT-Recherche
    offer = Document()
    offer.add_heading("Angebot Rahmenvertrag Kühllogistik 2027", 1)
    offer.add_paragraph("Preis je Palettenstellplatz: 14,80 Euro pro Woche. Laufzeit 24 Monate.")
    props = offer.core_properties
    props.author, props.last_modified_by = "Jonas Brandt", "M. Lindqvist (Einkauf)"
    props.comments, props.revision = "Interne Kalkulation: Marge 38 % – nicht an Kunden weitergeben", 17
    offer.save(out / "Angebot-Polarstern.docx")
    (out / "Gehaltsbaender.txt").write_text(
        "Vertraulich – nur Führungskräfte.\n\nDie Gehaltsbänder der Stufe 3 liegen zwischen 58.000 und 66.000 Euro.",
        encoding="utf-8")
    betriebsordner(out)
    media(out)


def betriebsordner(out: Path) -> None:
    """Ein ZIP-Archiv mit Ordnern, Textdateien und Dateien, die übersprungen werden – für den ZIP-Upload."""
    import io
    import zipfile

    telefon = "Bereich;Ansprechpartner;Durchwahl\nEmpfang;Svenja Kraft;100\nIT-Hotline;Tom Rieger;555\nHausmeister;Ole Peters;230\n"
    plan = io.BytesIO()
    pdf(plan, [("Notfallplan Standort Hamburg", [
        "Bei Feueralarm verlassen alle Mitarbeitenden das Gebäude über die gekennzeichneten Fluchtwege. "
        "Sammelplatz ist der Parkplatz vor Halle B.",
        "Ersthelfer im Haus: Svenja Kraft (Empfang) und Ole Peters (Haustechnik). Der Verbandskasten hängt neben "
        "der Kantine.",
    ])])
    files = {
        "Betriebsordner/Kantine.txt": "Die Kantine hat von 11:30 bis 14:00 Uhr geöffnet. Jeden Tag gibt es ein "
                                      "vegetarisches Gericht. Bezahlt wird mit dem Mitarbeiterausweis.",
        "Betriebsordner/IT/WLAN-Zugang.md": "# WLAN für Gäste\n\nDas Gäste-WLAN heißt „Nordlicht-Gast“. Das Passwort "
                                            "wechselt jeden Montag und hängt am Empfang aus.",
        "Betriebsordner/IT/Drucker.txt": "Der Etagendrucker im 2. OG druckt farbig. Druckaufträge werden mit dem "
                                         "Mitarbeiterausweis freigegeben.",
        "Betriebsordner/Telefonliste.csv": telefon,
        "Betriebsordner/Notfallplan.pdf": plan.getvalue(),
        "Betriebsordner/Installation/Setup.exe": b"MZ\x90\x00",
        "__MACOSX/Betriebsordner/._Kantine.txt": b"\x00\x05\x16\x07",
        "Betriebsordner/.DS_Store": b"\x00\x00\x00\x01Bud1",
    }
    with zipfile.ZipFile(out / "Betriebsordner.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data.encode() if isinstance(data, str) else data)


def media(out: Path) -> None:
    """Ein iPhone-Foto (HEIC mit GPS) und ein Video mit Ortsangabe – für Metadaten-Check und Akte."""
    import shutil
    import subprocess

    from PIL import Image, ImageDraw

    from aegis.media import register_heif

    register_heif()
    image = Image.new("RGB", (1600, 1200))
    draw = ImageDraw.Draw(image)
    for y in range(700):  # Himmel
        draw.line([(0, y), (1600, y)], fill=(90 + y // 10, 140 + y // 12, 210))
    draw.rectangle([0, 700, 1600, 1200], fill=(40, 70, 100))  # Wasser
    draw.rectangle([250, 560, 1350, 720], fill=(30, 40, 55))  # Schiffsrumpf
    colours = [(200, 60, 50), (40, 120, 190), (230, 170, 40), (70, 150, 90), (180, 180, 190)]
    for row in range(3):
        for col in range(10):
            x, y = 300 + col * 100, 500 - row * 60
            draw.rectangle([x, y, x + 92, y + 56], fill=colours[(row * 3 + col) % 5], outline=(20, 20, 20), width=3)
    draw.rectangle([1150, 330, 1250, 560], fill=(235, 235, 235))  # Brücke
    exif = Image.Exif()
    exif[0x010F], exif[0x0110], exif[0x0131] = "Apple", "iPhone 15 Pro", "18.1"
    exif.get_ifd(0x8769)[0x9003] = "2026:11:04 07:42:13"
    exif.get_ifd(0x8769)[0xA434] = "iPhone 15 Pro back triple camera 6.765mm f/1.78"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (53.0, 32.0, 28.7), "E", (9.0, 57.0, 59.8)
    image.save(out / "IMG_4711.HEIC", "HEIF", exif=exif, quality=80)

    video = out / "Rundgang-Kuehllager.mov"
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run([ffmpeg, "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=640x360:rate=25", "-t", "3", "-pix_fmt", "yuv420p",
                        "-movflags", "use_metadata_tags", "-metadata", "location=+53.5413+009.9666/",
                        "-metadata", "make=Apple", "-metadata", "model=iPhone 15 Pro",
                        "-metadata", "creation_time=2026-11-04T07:45:00Z", str(video)], check=True)
    else:
        shutil.copy(Path(__file__).resolve().parents[1] / "tests/fixtures/media/clip.mov", video)


if __name__ == "__main__":
    main(sys.argv[1])
