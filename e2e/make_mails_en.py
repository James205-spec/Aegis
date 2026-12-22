"""English mails for the tour video and the English screenshots (Northwind Ltd, Alex Morgan).

    python e2e/make_mails_en.py <home> <inbox folder>

Writes a Thunderbird profile under ``<home>`` and one mail into the Ægis inbox folder.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import mail_fixtures as mf  # noqa: E402

ME = "Alex Morgan <alex@northwind.example>"
TODAY = dt.date.today()


def day(offset: int) -> str:
    return (TODAY + dt.timedelta(days=offset)).strftime("%-d %B %Y")


def mails() -> list[bytes]:
    msg = mf.message
    energy = mf.pdf(["Harbour Energy Ltd", "Invoice no. HE-2026-11873", f"Invoice date: {day(-2)}", "Electricity, November",
                     "Net amount GBP 70.17", "VAT 20 % GBP 14.03", "Amount due: GBP 84.20", f"Due date: {day(14)}"])
    return [
        msg("Priya Shah <priya.shah@client.example>", "Question about the contract",
            "Hello Alex,\n\ncould you send us the signed contract page by Friday? It is rather urgent, I'm afraid.\n\n"
            "Best regards\nPriya Shah", 0, to=ME, hour=8),
        msg("Sam Carter <sam.carter@northwind.example>", "Slides for Monday",
            "Hi Alex,\n\ncan you send me the slides for the client by Thursday?\nAnd please remember to confirm the new "
            "date with Mr Hughes.\n\nThanks!\nSam", 1, to=ME, hour=11),
        msg("Harbour Energy <billing@harbour-energy.example>", "Your invoice for November",
            "Dear Mr Morgan,\n\nplease find attached your invoice for November.\n\nIf you have any questions, just get in "
            "touch.\n\nHarbour Energy", 2, to=ME, attachments=[("Invoice_HE-2026-11873.pdf", energy)]),
        msg("Riverside Property <accounts@riverside-property.example>", "Payment reminder: service charge",
            "Dear Mr Morgan,\n\nwe have not yet received payment for invoice no. RP-2026-0412.\n"
            f"Amount due: £1,240.50\nDue date: {day(-5)}.\n\nKind regards\nRiverside Property", 3, to=ME),
        msg("Skyline Mobile <service@skyline-mobile.example>", "Your mobile phone invoice 11/2026",
            "Hello Alex,\n\nyour invoice is ready.\nInvoice number: SM-55102\nTotal due: £29.99\n"
            f"The amount will be collected by direct debit on {day(5)}.\n\nYour Skyline team", 4, to=ME),
        msg("Page Turner Books <news@pageturner.example>", "Today only: 30 % off everything",
            "Don't miss our sale! All books 30 % cheaper today.\nUnsubscribe: https://news.example/unsubscribe", 1,
            to=ME, bulk=True),
        msg("Tom Reed <tom.reed@client.example>", "Acceptance meeting",
            "Hello everyone,\n\ndoes 3 December work for the acceptance meeting?\n\nCheers\nTom", 2, to=ME, hour=10),
    ]


def main(home: Path, inbox: Path) -> None:
    profile = home / ".thunderbird" / "ab12cd34.default-release" / "ImapMail" / "imap.northwind.example"
    profile.mkdir(parents=True)
    every = mails()
    (profile / "INBOX").write_bytes(mf.mbox(every[1:]))
    (profile / "INBOX.msf").write_bytes(b"// msf")
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "Contract question.eml").write_bytes(every[0])


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
