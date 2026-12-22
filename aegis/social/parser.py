"""WhatsApp-Export lesen: „Chat exportieren“ (mit oder ohne Medien) vom iPhone oder von Android.

Unterstützt:

* iPhone: ``[12.11.25, 08:05:30] Mama: Text`` – Anhänge als ``<Anhang: 00000012-AUDIO-….opus>``
* Android: ``12.11.25, 08:05 - Mama: Text`` – Anhänge als ``PTT-20251112-WA0001.opus (Datei angehängt)``
* englische Exporte (``<attached: …>``, ``(file attached)``, ``image omitted``, ``<Media omitted>``) und
  US-Datumsformat mit AM/PM (``11/12/25, 8:05 PM``)
* mehrzeilige Nachrichten, gelöschte und bearbeitete Nachrichten, Anrufe, Standorte, Systemhinweise

Zeiten bleiben Ortszeit des Telefons. Ægis speichert sie als „Wanduhr-Sekunden“ (die Ortszeit so, als wäre sie
UTC) – so stimmen Uhrzeit und Wochentag in allen Auswertungen, unabhängig von der Zeitzone des Servers.

Das ZIP wird nur gelesen, nie entpackt auf die Platte geschrieben. Obergrenzen schützen vor präparierten Archiven.
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

MAX_TEXT_BYTES = 80 * 1024 * 1024       # _chat.txt
MAX_ENTRIES = 50_000
MAX_RATIO = 400
MAX_MEDIA_FILE = 40 * 1024 * 1024       # einzelne Sprachnachricht, Foto oder Video
INVISIBLE = dict.fromkeys(map(ord, "‎‏‪‫‬‭‮⁦⁧⁨⁩﻿"), None)

_DATE = r"(\d{1,4}[./-]\d{1,2}[./-]\d{1,4})"
_TIME = r"(\d{1,2}[:.]\d{2}(?:[:.]\d{2})?)(?:\s?([AaPp])\.?\s?[Mm]\.?)?"
IOS_LINE = re.compile(rf"^\[{_DATE},?\s{_TIME}\]\s(.*)$")
ANDROID_LINE = re.compile(rf"^{_DATE},?\s{_TIME}\s[-–]\s(.*)$")
SENDER = re.compile(r"^([^:\n]{1,80}?):\s(.*)$", re.S)

ATTACH_IOS = re.compile(r"^<(?:Anhang|attached|Adjunto|Pièce jointe|Allegato):\s*(.+?)>\s*(.*)$", re.S | re.I)
ATTACH_ANDROID = re.compile(r"^(.+?\.[A-Za-z0-9]{2,5})\s\((?:Datei angehängt|file attached|archivo adjunto|"
                            r"fichier joint|file allegato)\)\s*(.*)$", re.S | re.I)
OMITTED = {
    "audio": re.compile(r"^(?:Audio weggelassen|audio omitted|Sprachnachricht weggelassen)$", re.I),
    "bild": re.compile(r"^(?:Bild weggelassen|image omitted|Foto weggelassen)$", re.I),
    "video": re.compile(r"^(?:Video weggelassen|video omitted)$", re.I),
    "sticker": re.compile(r"^(?:Sticker weggelassen|sticker omitted)$", re.I),
    "gif": re.compile(r"^(?:GIF weggelassen|GIF omitted)$", re.I),
    "dokument": re.compile(r"^(?:Dokument weggelassen|document omitted|.+\s•\s.+weggelassen)$", re.I),
    "kontakt": re.compile(r"^(?:Kontaktkarte weggelassen|Contact card omitted)$", re.I),
    "medien": re.compile(r"^<(?:Medien ausgeschlossen|Media omitted|Medien weggelassen)>$", re.I),
}
DELETED = re.compile(r"^(?:Diese Nachricht wurde gelöscht\.?|Du hast diese Nachricht gelöscht\.?|This message was "
                     r"deleted\.?|You deleted this message\.?)$", re.I)
EDITED = re.compile(r"\s*<(?:Diese Nachricht wurde bearbeitet\.?|This message was edited)>\s*$", re.I)
CALL = re.compile(r"^(?:(?:Verpasster |Missed )?(?:Sprach|Video|voice |video )?(?:anruf|call)(?: verpasst)?|"
                  r"(?:Sprach|Video)anruf(?:,.*)?|(?:Voice|Video) call(?:,.*)?)$", re.I)
LOCATION = re.compile(r"^(?:Standort|location|Live-Standort[^:]*):\s*https?://\S+", re.I)
SYSTEM_HINTS = re.compile(
    r"(Ende-zu-Ende-verschlüsselt|end-to-end encrypted|hat die Gruppe .*erstellt|created group|hat .* hinzugefügt|"
    r"added|hat die Gruppe verlassen|\bleft\b|wurde entfernt|removed|Sicherheitsnummer|security code|"
    r"hat den Betreff|changed the subject|changed this group|hat das Gruppenbild|Gruppenbeschreibung|"
    r"selbstlöschende Nachrichten|disappearing messages|ist jetzt ein Admin|now an admin|ist beigetreten|joined|"
    r"Nachrichten an diese Gruppe|hat die Nummer gewechselt|changed their phone number|Diese Nachricht wartet|"
    r"Waiting for this message|Du hast diesen Kontakt blockiert|You blocked this contact|Kontakt freigegeben)", re.I)
TITLE_PATTERNS = (
    re.compile(r"^WhatsApp[ -]Chat\s+(?:mit|with|con|avec)\s+(.+)$", re.I),
    re.compile(r"^WhatsApp[ -]Chat\s*[-–]\s*(.+)$", re.I),
    re.compile(r"^Chat de WhatsApp con (.+)$", re.I),
)

AUDIO_EXT = {".opus", ".ogg", ".oga", ".m4a", ".mp3", ".aac", ".amr", ".wav", ".caf", ".3gp"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif"}
VIDEO_EXT = {".mp4", ".mov", ".3gp2", ".m4v", ".avi", ".mkv"}
STICKER_EXT = {".webp", ".was", ".tgs"}

KIND_LABEL = {"text": "Text", "audio": "Sprachnachricht", "bild": "Bild", "video": "Video", "sticker": "Sticker",
              "gif": "GIF", "dokument": "Dokument", "kontakt": "Kontaktkarte", "standort": "Standort",
              "anruf": "Anruf", "geloescht": "Gelöscht", "medien": "Medien (nicht exportiert)", "umfrage": "Umfrage"}


class ExportError(Exception):
    """Fehler mit verständlicher Meldung."""


@dataclass
class Message:
    ts: float                      # Wanduhr-Sekunden (Ortszeit als UTC)
    sender: str                    # leer = Systemhinweis
    text: str
    kind: str = "text"
    media: str = ""                # Dateiname im Export
    edited: bool = False

    @property
    def system(self) -> bool:
        return not self.sender

    def digest(self) -> str:
        raw = f"{int(self.ts)}\x00{self.sender}\x00{self.kind}\x00{self.media}\x00{self.text}"
        return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:20]


@dataclass
class ParsedChat:
    title: str
    platform: str                  # ios | android
    messages: list[Message] = field(default_factory=list)
    media: dict[str, bytes] = field(default_factory=dict)       # Dateiname → Inhalt (nur, was gebraucht wird)
    media_names: set[str] = field(default_factory=set)          # alle Medien im Archiv
    skipped_media: int = 0
    source_name: str = ""

    @property
    def participants(self) -> list[str]:
        counts: dict[str, int] = {}
        for message in self.messages:
            if message.sender:
                counts[message.sender] = counts.get(message.sender, 0) + 1
        return sorted(counts, key=lambda name: -counts[name])

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for message in self.messages:
            if message.sender:
                out[message.sender] = out.get(message.sender, 0) + 1
        return out

    @property
    def is_group(self) -> bool:
        return len(self.participants) > 2 or any(
            m.system and re.search(r"Gruppe|group", m.text, re.I) for m in self.messages[:30])


# --- Zeilen ----------------------------------------------------------------------
def _clean(line: str) -> str:
    return line.translate(INVISIBLE).replace(" ", " ").replace("\xa0", " ").rstrip("\r")


def _date_order(samples: list[tuple[str, bool]]) -> str:
    """Tag/Monat-Reihenfolge aus allen Datumsangaben schließen: dmy, mdy oder ymd."""
    first_big = second_big = False
    year_first = False
    for text, _ampm in samples:
        parts = re.split(r"[./-]", text)
        if len(parts) != 3:
            continue
        if len(parts[0]) == 4:
            year_first = True
            continue
        a, b = int(parts[0]), int(parts[1])
        first_big |= a > 12
        second_big |= b > 12
    if year_first:
        return "ymd"
    if second_big and not first_big:
        return "mdy"
    if first_big:
        return "dmy"
    # Nicht eindeutig: AM/PM und Schrägstrich sprechen fürs US-Format, sonst Tag zuerst (Deutschland)
    if any(ampm for _t, ampm in samples) and any("/" in t for t, _a in samples):
        return "mdy"
    return "dmy"


def _to_ts(date_text: str, time_text: str, ampm: str | None, order: str) -> float | None:
    parts = [int(p) for p in re.split(r"[./-]", date_text)]
    if len(parts) != 3:
        return None
    if order == "ymd":
        year, month, day = parts
    elif order == "mdy":
        month, day, year = parts
    else:
        day, month, year = parts
    if year < 100:
        year += 2000
    clock = [int(p) for p in re.split(r"[:.]", time_text)]
    hour, minute = clock[0], clock[1]
    second = clock[2] if len(clock) > 2 else 0
    if ampm:
        hour = hour % 12 + (12 if ampm.lower() == "p" else 0)
    try:
        moment = dt.datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None
    return float(calendar.timegm(moment.timetuple()))


def _classify(body: str, sender: str) -> tuple[str, str, str, bool]:
    """(Art, Text, Mediendatei, bearbeitet) aus dem Nachrichtentext."""
    edited = bool(EDITED.search(body))
    if edited:
        body = EDITED.sub("", body)
    text = body.strip()
    attach = ATTACH_IOS.match(text) or ATTACH_ANDROID.match(text)
    if attach:
        name = PurePosixPath(attach.group(1).strip()).name
        caption = attach.group(2).strip()
        return media_kind(name), caption, name, edited
    for kind, pattern in OMITTED.items():
        if pattern.match(text):
            return kind, "", "", edited
    if DELETED.match(text):
        return "geloescht", "", "", edited
    if CALL.match(text):
        return "anruf", text, "", edited
    if LOCATION.match(text):
        return "standort", "", "", edited
    if re.match(r"^(?:UMFRAGE|POLL):", text):
        return "umfrage", text.split("\n", 1)[-1][:300], "", edited
    if re.match(r"^(?:KONTAKTKARTE|Kontakt):", text) or text.endswith(".vcf (Datei angehängt)"):
        return "kontakt", "", "", edited
    return "text", text, "", edited


def media_kind(name: str) -> str:
    upper = name.upper()
    ext = PurePosixPath(name.lower()).suffix
    if "-STICKER-" in upper or upper.startswith("STK-") or ext in STICKER_EXT:
        return "sticker"
    if "-GIF-" in upper:
        return "gif"
    if "-AUDIO-" in upper or upper.startswith(("PTT-", "AUD-")) or ext in AUDIO_EXT:
        return "audio"
    if "-PHOTO-" in upper or upper.startswith("IMG-") or ext in IMAGE_EXT:
        return "bild"
    if "-VIDEO-" in upper or upper.startswith("VID-") or ext in VIDEO_EXT:
        return "video"
    if ext == ".vcf":
        return "kontakt"
    return "dokument"


def parse_text(raw: bytes | str, title: str = "", source_name: str = "") -> ParsedChat:
    """Liest den Text eines Exports (``_chat.txt`` bzw. „WhatsApp Chat mit … .txt“)."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_TEXT_BYTES:
            raise ExportError("Die Chat-Datei ist zu groß.")
        for encoding in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                text = raw.decode(encoding)
                if encoding == "utf-16" and "\x00" in text[:200]:
                    continue
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ExportError("Die Chat-Datei ist nicht lesbar.")
    else:
        text = raw
    lines = [_clean(line) for line in text.split("\n")]
    heads: list[tuple[int, re.Match, str]] = []
    ios = android = 0
    for index, line in enumerate(lines[:4000]):
        if IOS_LINE.match(line):
            ios += 1
        elif ANDROID_LINE.match(line):
            android += 1
    platform = "ios" if ios >= android else "android"
    pattern = IOS_LINE if platform == "ios" else ANDROID_LINE
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if match:
            heads.append((index, match, line))
    if not heads:
        raise ExportError("Das sieht nicht nach einem WhatsApp-Export aus. Bitte in WhatsApp im Chat „Chat "
                          "exportieren“ wählen und die ZIP- oder TXT-Datei hochladen.")
    order = _date_order([(m.group(1), bool(m.group(3))) for _i, m, _l in heads[:3000]])
    chat = ParsedChat(title=title, platform=platform, source_name=source_name)
    for position, (index, match, _line) in enumerate(heads):
        end = heads[position + 1][0] if position + 1 < len(heads) else len(lines)
        body = "\n".join([match.group(4), *lines[index + 1:end]]).strip("\n")
        ts = _to_ts(match.group(1), match.group(2), match.group(3), order)
        if ts is None:
            continue
        sender_match = SENDER.match(body)
        sender, content = (sender_match.group(1).strip(), sender_match.group(2)) if sender_match else ("", body)
        if sender and (SYSTEM_HINTS.search(content) and len(content) < 220 and position < 3
                       and content.startswith(("Nachrichten und Anrufe", "Messages and calls"))):
            sender = ""  # iPhone schreibt den Verschlüsselungshinweis unter dem Chatnamen
        if not sender:
            chat.messages.append(Message(ts=ts, sender="", text=content.strip()[:500], kind="system"))
            continue
        kind, text_value, media, edited = _classify(content, sender)
        chat.messages.append(Message(ts=ts, sender=sender, text=text_value, kind=kind, media=media, edited=edited))
    # iPhone schreibt Gruppenhinweise unter dem Gruppennamen („Familie: Papa hat die Gruppe erstellt“)
    by_sender: dict[str, list[Message]] = {}
    for message in chat.messages:
        if message.sender:
            by_sender.setdefault(message.sender, []).append(message)
    for sender, items in by_sender.items():
        if all(m.kind == "text" and SYSTEM_HINTS.search(m.text) and len(m.text) < 300 for m in items) \
                or (title and sender == title and len(by_sender) > 2):
            for m in items:
                if sender != title and not SYSTEM_HINTS.search(m.text):
                    continue
                m.sender, m.kind = "", "system"
    if not chat.title:
        others = chat.participants
        chat.title = others[0] if others else "WhatsApp-Chat"
    return chat


def title_from_filename(name: str) -> str:
    stem = PurePosixPath(name.replace("\\", "/")).name
    stem = re.sub(r"\.(zip|txt)$", "", stem, flags=re.I)
    stem = re.sub(r"\s*\(\d+\)$", "", stem)  # „… (1).zip“ aus dem Download-Ordner
    for pattern in TITLE_PATTERNS:
        match = pattern.match(stem.strip())
        if match:
            return match.group(1).strip()
    return "" if stem.lower() in ("_chat", "chat", "whatsapp chat") else stem.strip()


# --- ZIP -------------------------------------------------------------------------
def _zip_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if not info.flag_bits & 0x800:
        raw = name.encode("cp437", errors="replace")
        for encoding in ("utf-8", "cp850"):
            try:
                name = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    return name


def _read_limited(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    """Liest eine Datei und zählt dabei selbst mit – der Kopf des Archivs könnte lügen."""
    if info.file_size > limit:
        raise ExportError("zu groß")
    if info.compress_size and info.file_size > 2 * 1024 * 1024 and info.file_size / info.compress_size > MAX_RATIO:
        raise ExportError("verdächtig stark komprimiert")
    out = io.BytesIO()
    with archive.open(info) as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            if out.tell() > limit:
                raise ExportError("zu groß")
    return out.getvalue()


def is_zip(name: str, head: bytes) -> bool:
    return name.lower().endswith(".zip") or head[:4] == b"PK\x03\x04"


def parse_export(name: str, source, wanted_media: dict[str, int] | None = None,
                 total_media_bytes: int = 600 * 1024 * 1024) -> ParsedChat:
    """Liest einen Export (ZIP oder TXT). ``source`` ist ``bytes`` oder ein lesbares Dateiobjekt.

    ``wanted_media`` begrenzt je Art, wie viele Mediendateien ins Ergebnis übernommen werden
    (z. B. ``{"audio": 300, "bild": 120, "video": 10}``); die neuesten zuerst. Alles andere bleibt im Archiv.
    """
    title = title_from_filename(name)
    if isinstance(source, (bytes, bytearray)):
        head = bytes(source[:4])
        handle = io.BytesIO(source)
    else:
        handle = source
        head = handle.read(4)
        handle.seek(0)
    if not is_zip(name, head):
        data = handle.read(MAX_TEXT_BYTES + 1)
        return parse_text(data, title, name)
    try:
        archive = zipfile.ZipFile(handle)
    except zipfile.BadZipFile as exc:
        raise ExportError("Das ZIP-Archiv ist beschädigt.") from exc
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > MAX_ENTRIES:
            raise ExportError("Das Archiv enthält zu viele Dateien.")
        files: dict[str, zipfile.ZipInfo] = {}
        texts: list[tuple[str, zipfile.ZipInfo]] = []
        for info in infos:
            path = _zip_name(info).replace("\\", "/")
            parts = PurePosixPath(path).parts
            if "__MACOSX" in parts or posixpath.basename(path).startswith("._"):
                continue
            base = posixpath.basename(path)
            if base.lower().endswith(".txt") and (base == "_chat.txt" or base.lower().startswith(("whatsapp", "_chat"))
                                                  or len(infos) <= 1 or "chat" in base.lower()):
                texts.append((base, info))
            files.setdefault(base, info)
        if not texts:
            raise ExportError("Im Archiv fehlt die Chat-Datei (_chat.txt bzw. „WhatsApp Chat mit … .txt“).")
        text_name, text_info = sorted(texts, key=lambda t: (t[0] != "_chat.txt", -t[1].file_size))[0]
        try:
            raw = _read_limited(archive, text_info, MAX_TEXT_BYTES)
        except ExportError as exc:
            raise ExportError(f"Die Chat-Datei ist {exc}.") from exc
        chat = parse_text(raw, title or title_from_filename(text_name), name)
        chat.media_names = {n for n in files if n != text_name}
        wanted = wanted_media or {}
        budget = total_media_bytes
        taken: dict[str, int] = {}
        for message in reversed(chat.messages):  # neueste zuerst
            if not message.media or message.media not in files or message.media in chat.media:
                continue
            limit = wanted.get(message.kind, 0)
            if taken.get(message.kind, 0) >= limit:
                if limit or message.kind in ("audio", "bild", "video"):
                    chat.skipped_media += 1
                continue
            info = files[message.media]
            try:
                data = _read_limited(archive, info, min(MAX_MEDIA_FILE, budget))
            except ExportError:
                chat.skipped_media += 1
                continue
            budget -= len(data)
            chat.media[message.media] = data
            taken[message.kind] = taken.get(message.kind, 0) + 1
    return chat
