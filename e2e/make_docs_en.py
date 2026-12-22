"""English sample documents of a fictional company (Northwind Ltd) for the English demo world and README screenshots.

    python e2e/make_docs_en.py <folder>   → Employee Handbook.pdf, Travel Expense Policy.pdf, IT Security Policy.docx
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from docx import Document  # noqa: E402
from make_docs import pdf  # noqa: E402

HANDBOOK = [
    ("Northwind Ltd – Employee Handbook", [
        "This handbook sets out how we work together at Northwind Ltd. It applies to everyone at our offices in "
        "Bristol and Leeds.",
        "Core hours are from 10 am to 3 pm. Flexible hours are possible from 7 am to 8 pm. Working from home is "
        "allowed on up to three days a week after agreeing it with your team lead.",
    ]),
    ("Vacation and absence", [
        "All employees are entitled to 30 days of vacation per calendar year. Vacation requests must be sent to "
        "your team lead at least two weeks in advance.",
        "Unused vacation expires on March 31 of the following year. If you are sick for more than two days, please "
        "send a doctor's note from the third day.",
    ]),
    ("Probation and notice", [
        "The probation period is six months. During probation, the notice period is two weeks.",
        "After probation, the notice period is three months to the end of a month.",
    ]),
]
TRAVEL = [
    ("Travel Expense Policy", [
        "Business trips must be approved by your team lead before you travel. Trains are booked in standard class; "
        "domestic flights only when the train takes more than five hours.",
        "The meal allowance is £28 per full travel day and £14 for the days you arrive and leave.",
    ]),
    ("Claims", [
        "Send your receipts within four weeks after the trip using form R-12. Hotels are covered up to £140 a night.",
        "Mileage for your own car is reimbursed at 45p per mile.",
    ]),
]


def main(target: str) -> None:
    out = Path(target)
    out.mkdir(parents=True, exist_ok=True)
    pdf(out / "Employee Handbook.pdf", HANDBOOK)
    pdf(out / "Travel Expense Policy.pdf", TRAVEL)
    doc = Document()
    doc.add_heading("IT Security Policy", 1)
    doc.add_paragraph("Passwords must be at least twelve characters long and are kept in the password manager.")
    doc.add_paragraph("Customer data may only be stored on encrypted drives.")
    doc.add_paragraph("Report security incidents right away to security@northwind.example.")
    doc.save(out / "IT Security Policy.docx")


if __name__ == "__main__":
    main(sys.argv[1])
