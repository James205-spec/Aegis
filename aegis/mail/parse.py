"""E-Mails lesen: einzelne Nachrichten (RFC 822 / ``.eml``), Apple-Mail-Dateien (``.emlx``) und Postfächer im
mbox-Format (Thunderbird, Exporte). Nur lesen – Ægis schreibt nie in eine dieser Dateien."""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import hashlib
import logging
import re
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Iterator

log = logging.getLogger("aegis.mail")

MAX_BODY = 40_000            # Zeichen Text je Mail, die Ægis aufhebt
MAX_ATTACHMENT_TEXT = 6_000  # Zeichen gelesener Text je Anhang (PDF-Rechnung, Textdatei)
MAX_READ_ATTACHMENT = 8 * 1024 * 1024
MAX_READ_PER_MAIL = 3        # so viele Anhänge liest Ægis je Mail höchstens
MAX_MESSAGE = 60 * 1024 * 1024  # größere Nachrichten (riesige Anhänge) überspringt Ægis


class MailParseError(Exception):
    pass


@dataclass
class Attachment:
    name: str
    mime: str
    size: int
    text: str = ""

    def out(self) -> dict:
        return {"name": self.name, "mime": self.mime, "size": self.size, "gelesen": bool(self.text)}


@dataclass
class ParsedMail:
    message_id: str
    subject: str
    from_name: str
    from_addr: str
    to: list[str]
    cc: list[str]
    ts: float | None
    body: str
    attachments: list[Attachment] = field(default_factory=list)
    bulk: bool = False       # Newsletter/Massenmail (List-Unsubscribe, Precedence: bulk)
    automatic: bool = False  # automatisch erzeugt (Auto-Submitted, noreply)
    reply_to: str = ""       # Antwortadresse (Reply-To), sonst gilt der Absender
    references: str = ""     # Message-IDs des Verlaufs (References) – für Antworten im selben Verlauf

    @property
    def key(self) -> str:
        """Eindeutig je Mail: die Message-ID, sonst ein Fingerabdruck aus Zeit, Absender, Betreff und Text."""
        if self.message_id:
            return "id:" + hashlib.sha256(self.message_id.lower().encode()).hexdigest()[:40]
        raw = f"{int(self.ts or 0)}|{self.from_addr}|{self.subject}|{self.body[:500]}"
        return "fp:" + hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:40]

    def attachment_text(self) -> str:
        return "\n\n".join(f"[Anhang {a.name}]\n{a.text}" for a in self.attachments if a.text)


def _clean(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _header(msg: EmailMessage, name: str) -> str:
    try:
        value = msg.get(name)
    except Exception:  # noqa: BLE001 – kaputte Kopfzeilen: lieber leer als abbrechen
        value = None
        for key, raw in msg.raw_items() if hasattr(msg, "raw_items") else []:
            if key.lower() == name.lower():
                value = raw
                break
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _addresses(msg: EmailMessage, name: str) -> list[tuple[str, str]]:
    raw = _header(msg, name)
    if not raw:
        return []
    try:
        return [(n.strip().strip('"'), a.strip().lower()) for n, a in getaddresses([raw]) if a or n]
    except Exception:  # noqa: BLE001
        return []


def _fmt(pairs: list[tuple[str, str]]) -> list[str]:
    return [f"{n} <{a}>" if n and a and n.lower() != a else (a or n) for n, a in pairs][:30]


def parse_date(value: str) -> float | None:
    if not value:
        return None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return when.timestamp()


def _part_text(part) -> str:
    try:
        return part.get_content()
    except Exception:  # noqa: BLE001 – unbekannte Zeichensätze: so gut es geht
        payload = part.get_payload(decode=True) or b""
        return payload.decode(part.get_content_charset() or "utf-8", "replace")


def _body(msg: EmailMessage) -> str:
    from ..rag.extract import html_to_text

    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:  # noqa: BLE001
        part = None
    if part is None:
        if msg.get_content_maintype() == "text":
            part = msg
        else:
            return ""
    text = _part_text(part)
    if part.get_content_subtype() == "html":
        # Manche Mails haben nur HTML – oder einen leeren Text-Teil neben dem HTML
        text = html_to_text(text)
    elif len(text.strip()) < 20:
        try:
            html = msg.get_body(preferencelist=("html",))
        except Exception:  # noqa: BLE001
            html = None
        if html is not None:
            text = html_to_text(_part_text(html)) or text
    return _clean(text)[:MAX_BODY]


def read_attachment(name: str, data: bytes) -> str:
    """Text eines Anhangs (PDF, Text) – leer, wenn er sich nicht lesen lässt."""
    from ..rag.extract import extract

    if not data or len(data) > MAX_READ_ATTACHMENT:
        return ""
    try:
        pages = extract(name if "." in name else name + ".pdf", data).pages
    except Exception:  # noqa: BLE001 – ein kaputter Anhang hält die Mail nicht auf
        return ""
    return _clean("\n".join(pages))[:MAX_ATTACHMENT_TEXT]


def readable(name: str, mime: str = "") -> bool:
    return mime == "application/pdf" or name.lower().endswith((".pdf", ".txt", ".csv", ".xml"))


def _attachments(msg: EmailMessage, read: bool) -> list[Attachment]:
    out: list[Attachment] = []
    read_count = 0
    try:
        parts = list(msg.iter_attachments())
    except Exception:  # noqa: BLE001
        parts = []
    for part in parts[:40]:
        name = part.get_filename() or ""
        mime = part.get_content_type()
        if not name and mime in ("text/plain", "text/html"):
            continue
        try:
            data = part.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            data = b""
        item = Attachment(name=(name or "Anhang")[:160], mime=mime, size=len(data))
        if read and readable(item.name, mime) and read_count < MAX_READ_PER_MAIL:
            item.text = read_attachment(item.name, data)
            read_count += bool(item.text)
        out.append(item)
    return out


def parse_bytes(data: bytes, fallback_ts: float | None = None, read_attachments: bool = True,
                extra: list[tuple[str, bytes]] | None = None) -> ParsedMail:
    """Eine Nachricht lesen. ``extra``: Anhänge, die außerhalb der Nachricht liegen (Apple Mail ``.partial.emlx``)."""
    if not data or not data.strip():
        raise MailParseError("leere Nachricht")
    if len(data) > MAX_MESSAGE:
        raise MailParseError("Nachricht zu groß")
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
    except Exception as exc:  # noqa: BLE001
        raise MailParseError(f"nicht lesbar: {exc}") from exc
    sender = (_addresses(msg, "From") or [("", "")])[0]
    subject = _header(msg, "Subject")[:300]
    if not sender[1] and not subject and not _header(msg, "Date"):
        raise MailParseError("keine E-Mail")
    lower_from = sender[1].lower()
    attachments = _attachments(msg, read_attachments)
    for name, blob in extra or []:
        if any(a.name == name for a in attachments if a.size):
            continue
        attachments = [a for a in attachments if a.name != name]
        attachments.append(Attachment(name=name[:160], mime="application/pdf" if name.lower().endswith(".pdf") else
                                      "application/octet-stream", size=len(blob),
                                      text=read_attachment(name, blob) if read_attachments and readable(name) else ""))
    return ParsedMail(
        message_id=_header(msg, "Message-ID").strip("<> ")[:300],
        subject=subject,
        from_name=sender[0][:160],
        from_addr=sender[1][:200],
        to=_fmt(_addresses(msg, "To")),
        cc=_fmt(_addresses(msg, "Cc")),
        ts=parse_date(_header(msg, "Date")) or fallback_ts,
        body=_body(msg),
        attachments=attachments,
        bulk=bool(_header(msg, "List-Unsubscribe") or _header(msg, "List-Id")
                  or _header(msg, "Precedence").lower() in ("bulk", "list", "junk")),
        automatic=(_header(msg, "Auto-Submitted").lower() not in ("", "no")
                   or bool(re.search(r"(no-?reply|do-?not-?reply|mailer-daemon|notification|benachrichtigung)",
                                     lower_from))),
        reply_to=_fmt((_addresses(msg, "Reply-To") or [])[:1])[0][:200] if _addresses(msg, "Reply-To") else "",
        references=" ".join(_header(msg, "References").split())[:2000],
    )


def header_info(data: bytes) -> dict:
    """Nur die Kopfzeilen lesen – schnell, um alte, bekannte oder gelöschte Mails zu überspringen."""
    from email.parser import BytesHeaderParser

    end = data.find(b"\n\n")
    head = data[: end if end > 0 else 64 * 1024]
    try:
        msg = BytesHeaderParser(policy=email.policy.compat32).parsebytes(head)
    except Exception:  # noqa: BLE001
        return {"ts": None, "message_id": "", "deleted": False}
    status = str(msg.get("X-Mozilla-Status") or "").strip()
    try:
        deleted = bool(int(status, 16) & 0x0008)  # Thunderbird: gelöscht, aber noch nicht komprimiert
    except ValueError:
        deleted = False
    return {"ts": parse_date(str(msg.get("Date") or "")),
            "message_id": str(msg.get("Message-ID") or "").strip().strip("<> "), "deleted": deleted}


# --- Apple Mail (.emlx) -----------------------------------------------------------------------------------------
def emlx_payload(data: bytes) -> bytes:
    """``.emlx``: erste Zeile = Länge der Nachricht in Bytes, dann die Nachricht, danach eine Property-List."""
    first, _, rest = data.partition(b"\n")
    try:
        length = int(first.strip())
    except ValueError:
        return data  # schon eine reine Nachricht
    return rest[:length] if 0 < length <= len(rest) else rest


def read_file(path: Path) -> bytes:
    data = path.read_bytes()
    if path.name.endswith(".emlx"):
        return emlx_payload(data)
    return data


# --- mbox (Thunderbird, Exporte) -----------------------------------------------------------------------------------
_FROM_LINE = re.compile(rb"^From ")
_ESCAPED = re.compile(rb"^>+From ")


def iter_mbox(path: Path, start: int = 0, max_messages: int = 0) -> Iterator[tuple[int, int, bytes]]:
    """Nachrichten ab Byte ``start``: (Anfang, Ende, Bytes). Das Ende der letzten gelieferten Nachricht ist der
    Merker für den nächsten Durchlauf. Steht an ``start`` kein Nachrichtenanfang (Datei verändert), sucht Ægis den
    nächsten."""
    count = 0
    with path.open("rb") as handle:
        handle.seek(start)
        begin: int | None = None
        lines: list[bytes] = []
        previous_blank = True
        pos = start
        while True:
            line = handle.readline()
            if not line:
                break
            here = pos
            pos += len(line)
            if _FROM_LINE.match(line) and previous_blank:
                if begin is not None and lines:
                    yield begin, here, b"".join(lines)
                    count += 1
                    if max_messages and count >= max_messages:
                        return
                begin, lines = here, []
                previous_blank = False
                continue
            previous_blank = line in (b"\n", b"\r\n")
            if begin is None:
                continue  # Rest einer Nachricht vor ``start`` – bis zum nächsten Anfang überspringen
            lines.append(line[1:] if _ESCAPED.match(line) else line)
        if begin is not None and lines:
            yield begin, pos, b"".join(lines)


def is_mbox(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"From "
    except OSError:
        return False
