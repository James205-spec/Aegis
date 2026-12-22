"""Beispiel-Postfächer für die Tests und den Oberflächentest: Apple Mail (``.emlx``, auch ``.partial.emlx`` mit
Anhang im Ordner ``Attachments``), Thunderbird (mbox mit Papierkorb und Gesendet) und ein Eingangsordner mit ``.eml``.

Alle Firmen, Personen und Adressen sind erfunden (``.example``). Zeiten relativ zu heute, damit der Zeitraum für den
ersten Abruf (Standard 60 Tage) passt.
"""
from __future__ import annotations

import datetime as dt
import io
import os
import time
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

TODAY = dt.date.today()
IBAN = "DE89370400440532013000"  # Prüfziffer gültig (Beispiel-IBAN aus der Bundesbank-Dokumentation)


def _when(days_ago: float, hour: int = 9) -> dt.datetime:
    base = dt.datetime.combine(TODAY - dt.timedelta(days=int(days_ago)), dt.time(hour, 15))
    return base.astimezone()


def de(day: dt.date) -> str:
    return day.strftime("%d.%m.%Y")


def pdf(lines: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf_canvas = canvas.Canvas(buffer, pagesize=A4)
    y = 800
    for line in lines:
        pdf_canvas.drawString(60, y, line)
        y -= 18
    pdf_canvas.showPage()
    pdf_canvas.save()
    return buffer.getvalue()


def message(sender: str, subject: str, body: str, days_ago: float = 1, *, to: str = "Robin Falk <robin@nordlicht.example>",
            attachments: list[tuple[str, bytes]] | None = None, bulk: bool = False, html: str = "",
            message_id: str | None = None, hour: int = 9) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = format_datetime(_when(days_ago, hour))
    msg["Message-ID"] = message_id or make_msgid(domain="mail.example")
    if bulk:
        msg["List-Unsubscribe"] = "<https://news.example/abmelden>"
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for name, data in attachments or []:
        maintype, subtype = ("application", "pdf") if name.endswith(".pdf") else ("application", "octet-stream")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg.as_bytes()


# --- Die Mails -------------------------------------------------------------------------------------------------------
def stadtwerke() -> bytes:
    due = TODAY + dt.timedelta(days=14)
    invoice = pdf(["Stadtwerke Nordlicht GmbH", "Rechnung Nr. SW-2026-11873", f"Rechnungsdatum: {de(TODAY - dt.timedelta(days=2))}",
                   "Strom November", "Nettobetrag 70,76 EUR", "MwSt 19 % 13,44 EUR", "Rechnungsbetrag: 84,20 EUR",
                   f"Zahlbar bis {de(due)} auf IBAN DE89 3704 0044 0532 0130 00"])
    return message("Stadtwerke Nordlicht <rechnung@stadtwerke-nordlicht.example>", "Ihre Rechnung für November",
                   "Guten Tag Herr Falk,\n\nanbei erhalten Sie Ihre Rechnung für November.\n\nBei Fragen melden "
                   "Sie sich gern.\n\nIhre Stadtwerke Nordlicht", 2,
                   attachments=[("Rechnung_SW-2026-11873.pdf", invoice)])


def funkwerk() -> bytes:
    return message("Funkwerk Mobil <service@funkwerk-mobil.example>", "Ihre Mobilfunk-Rechnung 11/2026",
                   "Hallo Robin,\n\nIhre Rechnung ist da.\nRechnungsnummer: FM-55102\nGesamtbetrag: 29,99 €\n"
                   "Der Betrag wird am 05.12.2026 per SEPA-Lastschrift von Ihrem Konto abgebucht.\n\n"
                   "Ihr Funkwerk-Team", 4, html="<p>Ihre Rechnung ist da. Gesamtbetrag: <b>29,99 €</b></p>")


def mahnung() -> bytes:
    due = TODAY - dt.timedelta(days=5)
    return message("Hausverwaltung Kranich <buchhaltung@kranich-hv.example>", "Zahlungserinnerung Nebenkosten",
                   "Sehr geehrter Herr Falk,\n\nleider konnten wir zu unserer Rechnung Nr. HV-2026-0412 noch keinen "
                   f"Zahlungseingang feststellen.\nOffener Betrag: 1.240,50 €\nFällig am {de(due)}.\n"
                   f"Bitte überweisen Sie den Betrag auf {IBAN}.\n\nMit freundlichen Grüßen\nHausverwaltung Kranich", 3)


def lea() -> bytes:
    return message("Lea Sommer <lea.sommer@nordlicht.example>", "Präsentation für Montag",
                   "Hi Robin,\n\nkannst du mir bitte bis Freitag die Präsentation für den Kunden schicken?\n"
                   "Und denk bitte daran, Herrn Brandt den neuen Termin zu bestätigen.\n\nDanke dir!\nLea\n\n"
                   "Am 20.11.2026 schrieb Robin Falk:\n> Könntest du bitte die alte Folie raussuchen?\n", 1, hour=11)


def newsletter() -> bytes:
    return message("Bücherstube Newsletter <news@buecherstube.example>", "Nur heute: 30 % Rabatt auf alles",
                   "Bitte verpassen Sie nicht unsere Aktion! Alle Bücher heute 30 % günstiger.\n"
                   "Abmelden: https://news.example/abmelden", 1, bulk=True)


def paypal() -> bytes:
    return message("Bücherstube <shop@buecherstube.example>", "Ihre Rechnung zur Bestellung 4711",
                   "Vielen Dank für Ihren Einkauf!\nRechnungsnummer: BS-4711\nGesamtbetrag: 23,90 €\n"
                   "Bezahlt mit PayPal am " + de(TODAY - dt.timedelta(days=6)) + ".", 6)


def trash_invoice() -> bytes:
    return message("Alt-Versand <rechnung@alt.example>", "Rechnung 0815", "Rechnungsbetrag: 10,00 €", 2)


def old_mail() -> bytes:
    return message("Lea Sommer <lea.sommer@nordlicht.example>", "Uralt", "Kannst du bitte das alte Ding erledigen?", 400)


def sent_mail() -> bytes:
    return message("Robin Falk <robin@nordlicht.example>", "Re: Angebot", "Könnten Sie mir bitte das Angebot "
                   "schicken?", 1, to="Kunde <kunde@kunde.example>")


def anna() -> bytes:
    return message("Anna Berg <anna.berg@kunde.example>", "Rückfrage zum Vertrag",
                   "Hallo Herr Falk,\n\nkönnten Sie uns bis zum 15.12. die unterschriebene Vertragsseite "
                   "zurückschicken? Das ist leider dringend.\n\nViele Grüße\nAnna Berg", 0, hour=8)


def rundmail() -> bytes:
    """Mail an mehrere mit Cc und Reply-To – für „Allen antworten“."""
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "Tom Weber <tom.weber@kunde.example>"
    msg["To"] = "Robin Falk <robin@nordlicht.example>, Lea Sommer <lea.sommer@nordlicht.example>"
    msg["Cc"] = "Projektbüro <projekt@kunde.example>"
    msg["Reply-To"] = "Projektteam <team@kunde.example>"
    msg["Subject"] = "Termin Abnahme"
    msg["Date"] = format_datetime(_when(2, 10))
    msg["Message-ID"] = "<abnahme-1@kunde.example>"
    msg["References"] = "<vorher-0@kunde.example>"
    msg.set_content("Hallo zusammen,\n\npasst euch der 3.12. für die Abnahme?\n\nGruß\nTom")
    return msg.as_bytes()


# --- Apple Mail --------------------------------------------------------------------------------------------------------
def emlx(data: bytes) -> bytes:
    plist = (b'<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>flags</key>'
             b"<integer>8590195713</integer></dict></plist>\n")
    return str(len(data)).encode() + b"\n" + data + plist


def build_apple(home: Path) -> Path:
    """~/Library/Mail/V10/<Konto>/INBOX.mbox/<UUID>/Data/Messages/…"""
    root = home / "Library" / "Mail"
    account = root / "V10" / "IMAP-robin@nordlicht.example"
    inbox = account / "INBOX.mbox" / "3F2A-UUID" / "Data" / "Messages"
    trash = account / "Papierkorb.mbox" / "AA11-UUID" / "Data" / "Messages"
    inbox.mkdir(parents=True)
    trash.mkdir(parents=True)
    (root / "V10" / "MailData").mkdir(parents=True, exist_ok=True)
    stamp = time.time() - 3600
    for number, data in ((101, lea()), (102, newsletter()), (104, old_mail())):
        (inbox / f"{number}.emlx").write_bytes(emlx(data))
        os.utime(inbox / f"{number}.emlx", (stamp, stamp))
        stamp += 1
    # Stadtwerke als .partial.emlx: das PDF liegt daneben unter Attachments/103/2/
    full = stadtwerke()
    import email
    import email.policy

    msg = email.message_from_bytes(full, policy=email.policy.default)
    attachment = next(msg.iter_attachments())
    blob = attachment.get_payload(decode=True)
    stripped = EmailMessage()
    for key in ("From", "To", "Subject", "Date", "Message-ID"):
        stripped[key] = msg[key]
    stripped.set_content(msg.get_body(preferencelist=("plain",)).get_content())
    (inbox / "103.partial.emlx").write_bytes(emlx(stripped.as_bytes()))
    os.utime(inbox / "103.partial.emlx", (stamp, stamp))
    folder = inbox.parent / "Attachments" / "103" / "2"
    folder.mkdir(parents=True)
    (folder / attachment.get_filename()).write_bytes(blob)
    (trash / "201.emlx").write_bytes(emlx(trash_invoice()))
    return root


def add_apple(root: Path, number: int, data: bytes) -> Path:
    inbox = next(root.glob("V10/*/INBOX.mbox/*/Data/Messages"))
    path = inbox / f"{number}.emlx"
    path.write_bytes(emlx(data))
    return path


# --- Thunderbird -----------------------------------------------------------------------------------------------------
def mbox(messages: list[bytes]) -> bytes:
    out = b""
    for data in messages:
        body = b"\n".join((b">" + line if line.startswith(b"From ") else line) for line in data.replace(b"\r\n", b"\n").split(b"\n"))
        out += b"From - Mon Nov 23 09:00:00 2026\n" + body.rstrip(b"\n") + b"\n\n"
    return out


def build_thunderbird(home: Path) -> Path:
    profile = home / ".thunderbird" / "ab12cd34.default-release"
    account = profile / "ImapMail" / "imap.nordlicht.example"
    account.mkdir(parents=True)
    (account / "INBOX").write_bytes(mbox([mahnung(), funkwerk(), paypal()]))
    (account / "INBOX.msf").write_bytes(b"// msf")
    (account / "Trash").write_bytes(mbox([trash_invoice()]))
    (account / "Trash.msf").write_bytes(b"// msf")
    (account / "Sent").write_bytes(mbox([sent_mail()]))
    (account / "Sent.msf").write_bytes(b"// msf")
    return profile


def append_thunderbird(profile: Path, data: bytes) -> None:
    path = next(profile.glob("ImapMail/*/INBOX"))
    with path.open("ab") as handle:
        handle.write(mbox([data]))


# --- Eingangsordner --------------------------------------------------------------------------------------------------
def build_inbox(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Rückfrage Vertrag.eml").write_bytes(anna())
    return folder


# --- Outlook (Windows): Ersatz für PowerShell, schreibt die Antwort des Skripts -------------------------------------------
def outlook_runner(items: list[dict], total: int | None = None):
    import json

    calls: list[list[str]] = []

    def run(args: list[str]) -> None:
        calls.append(args)
        out = Path(args[args.index("-Out") + 1])
        att = Path(args[args.index("-AttDir") + 1])
        result = []
        for index, item in enumerate(items):
            entry = dict(item)
            files = []
            for name, data in entry.pop("files", []):
                target = att / f"{index}-{name}"
                target.write_bytes(data)
                files.append({"name": name, "size": len(data), "file": str(target)})
            entry["attachments"] = files
            result.append(entry)
        out.write_text(json.dumps({"total": total if total is not None else len(items), "items": result}), "utf-8")

    run.calls = calls  # type: ignore[attr-defined]
    return run


# --- Nachgestelltes Sprachmodell für Entwürfe (aegis/mail/entwurf.py) ------------------------------------------------
def draft_answer(messages: list[dict], local: bool = False) -> str | None:
    """Antwort eines Sprachmodells auf den Entwurfsauftrag – passend zur Mail, Anweisung und zum Ton. ``local`` zeigt
    in der Variante, dass das lokale Modell geschrieben hat."""
    import json as _json
    import re as _re

    system = next((m.get("content") or "" for m in messages if m["role"] == "system"), "")
    if not system.startswith("Du schreibst E-Mails im Namen von"):
        return None
    prompt = next((m.get("content") or "" for m in reversed(messages) if m["role"] == "user"), "")
    sender = _re.search(r"^Von: (.*?) <", prompt, _re.M)
    who = (sender.group(1) if sender else "").strip()
    instruction = _re.search(r"^Anweisung von \w+: (.*)$", prompt, _re.M)
    wish = instruction.group(1).strip() if instruction else ""
    if "Präsentation" in prompt and "Lea" in who:
        greet, body = "Hallo Lea,", ("klar, die Präsentation für den Kunden schicke ich dir bis Freitag. "
                                     "Herrn Brandt bestätige ich den neuen Termin heute noch.")
        longer = (" Falls du vorher schon einen Zwischenstand sehen willst, sag kurz Bescheid – dann schicke ich dir "
                  "morgen die ersten Folien.")
        subject = ""
    elif "Vertrag" in prompt and "Anna" in who:
        greet, body = "Guten Tag Frau Berg,", ("vielen Dank für Ihre Nachricht. Die unterschriebene Vertragsseite "
                                               "schicke ich Ihnen bis zum 15.12. zurück.")
        longer = " Sollten Sie sie früher benötigen, geben Sie mir bitte kurz Bescheid – dann kümmere ich mich sofort darum."
        subject = ""
    elif "Zahlungserinnerung" in prompt or "Hausverwaltung" in who:
        greet, body = "Sehr geehrte Damen und Herren,", ("vielen Dank für Ihre Erinnerung zur Rechnung Nr. HV-2026-0412. "
                                                         "Ich überweise den offenen Betrag bis zum [Datum einsetzen].")
        longer = " Bitte entschuldigen Sie die Verzögerung."
        subject = ""
    elif "Abnahme" in prompt and "Tom" in who:
        greet, body = "Hallo Tom,", "danke für die Nachricht – der 3.12. passt mir für die Abnahme."
        longer = " Wollen wir um 10 Uhr bei euch vor Ort starten? Ich bringe das Abnahmeprotokoll mit."
        subject = ""
        wish = ""
    elif "Schreibe eine neue Mail" in prompt:
        greet, body = "Hallo Herr Brandt,", (f"{wish.rstrip('.')}." if wish else "[Ihr Anliegen]")
        longer = " Ich freue mich auf Ihre Rückmeldung."
        subject = "Neuer Termin" if "Termin" in wish else "Kurze Nachricht"
    else:
        greet, body = f"Guten Tag {who or ''},".replace(" ,", ","), "vielen Dank für Ihre Mail. [Ihre Antwort]"
        longer = ""
        subject = ""
    if wish and "Schreibe eine neue Mail" not in prompt:
        body += f" {wish.rstrip('.')}."
    variants = [{"ton": "kurz", "text": f"{greet}\n\n{body}\n\nViele Grüße"},
                {"ton": "ausführlich", "text": f"{greet}\n\n{body}{longer}\n\nViele Grüße"}]
    out = {"betreff": subject, "entwuerfe": variants}
    if local:
        return "```json\n" + _json.dumps(out, ensure_ascii=False) + "\n```"
    return _json.dumps(out, ensure_ascii=False)
