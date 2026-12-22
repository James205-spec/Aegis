"""Nachgebaute Datenbank von „WhatsApp für Mac“ (ChatStorage.sqlite, Core Data, Tabellen ZWA…).

Gleiches Schema wie die echte App (nur die Spalten, die Ægis liest, plus ein paar unbeteiligte). Die Chats
liegen relativ zu „heute“ und benutzen dieselben Sätze wie ``social_fixtures`` – Mama ist dieselbe Person wie im
Export, damit sich prüfen lässt, dass nichts doppelt ankommt.
"""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
import time
from pathlib import Path

from tests import social_fixtures as fx

APPLE_EPOCH = 978307200
GROUP = "group.net.whatsapp.WhatsApp.shared"

SCHEMA = """
CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, ZCONTACTJID VARCHAR, ZPARTNERNAME VARCHAR,
    ZSESSIONTYPE INTEGER, ZREMOVED INTEGER, ZARCHIVED INTEGER, ZLASTMESSAGEDATE TIMESTAMP, ZMESSAGECOUNTER INTEGER,
    ZUNREADCOUNT INTEGER, ZGROUPINFO INTEGER);
CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, ZCHATSESSION INTEGER, ZISFROMME INTEGER,
    ZMESSAGEDATE TIMESTAMP, ZSENTDATE TIMESTAMP, ZMESSAGETYPE INTEGER, ZTEXT VARCHAR, ZFROMJID VARCHAR, ZTOJID VARCHAR,
    ZGROUPMEMBER INTEGER, ZMEDIAITEM INTEGER, ZSTANZAID VARCHAR, ZMESSAGESTATUS INTEGER, ZPUSHNAME VARCHAR);
CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZMEMBERJID VARCHAR, ZCONTACTNAME VARCHAR,
    ZFIRSTNAME VARCHAR, ZISADMIN INTEGER);
CREATE TABLE ZWAMEDIAITEM (Z_PK INTEGER PRIMARY KEY, ZMESSAGE INTEGER, ZMEDIALOCALPATH VARCHAR, ZTITLE VARCHAR,
    ZFILESIZE INTEGER, ZLATITUDE FLOAT, ZLONGITUDE FLOAT, ZMEDIAURL VARCHAR);
CREATE TABLE ZWAPROFILEPUSHNAME (Z_PK INTEGER PRIMARY KEY, ZJID VARCHAR, ZPUSHNAME VARCHAR);
CREATE TABLE Z_PRIMARYKEY (Z_ENT INTEGER PRIMARY KEY, Z_NAME VARCHAR, Z_SUPER INTEGER, Z_MAX INTEGER);
"""

MAMA = "4917612345678@s.whatsapp.net"
LEA = "4915112345678@s.whatsapp.net"
BAECKER = "4930999999@s.whatsapp.net"
FAMILY = "120363012345678901@g.us"
PAPA = "4917698765432@s.whatsapp.net"
CHANNEL = "120363999999999999@newsletter"


def apple(moment: dt.datetime) -> float:
    return time.mktime(moment.timetuple()) - APPLE_EPOCH


class Builder:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "ChatStorage.sqlite"
        self.conn = sqlite3.connect(self.path)
        self.conn.executescript(SCHEMA)
        self.sessions: dict[str, int] = {}
        self.members: dict[tuple[str, str], int] = {}

    def chat(self, jid: str, name: str, session_type: int = 0) -> int:
        cur = self.conn.execute("INSERT INTO ZWACHATSESSION(Z_ENT, ZCONTACTJID, ZPARTNERNAME, ZSESSIONTYPE, ZREMOVED) "
                                "VALUES(5,?,?,?,0)", (jid, name, session_type))
        self.sessions[jid] = cur.lastrowid
        return cur.lastrowid

    def member(self, group: str, jid: str, name: str | None) -> int:
        cur = self.conn.execute("INSERT INTO ZWAGROUPMEMBER(ZCHATSESSION, ZMEMBERJID, ZCONTACTNAME) VALUES(?,?,?)",
                                (self.sessions[group], jid, name))
        self.members[(group, jid)] = cur.lastrowid
        return cur.lastrowid

    def message(self, jid: str, moment: dt.datetime, me: bool, text: str | None, msg_type: int = 0,
                member: str | None = None, media: str | None = None, title: str | None = None,
                media_bytes: bytes | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO ZWAMESSAGE(Z_ENT, ZCHATSESSION, ZISFROMME, ZMESSAGEDATE, ZMESSAGETYPE, ZTEXT, ZFROMJID, "
            "ZGROUPMEMBER, ZMESSAGESTATUS) VALUES(9,?,?,?,?,?,?,?,?)",
            (self.sessions[jid], int(me), apple(moment), msg_type, text, None if me else jid,
             self.members.get((jid, member)) if member else None, 3))
        pk = cur.lastrowid
        if media or title:
            item = self.conn.execute("INSERT INTO ZWAMEDIAITEM(ZMESSAGE, ZMEDIALOCALPATH, ZTITLE) VALUES(?,?,?)",
                                     (pk, media, title)).lastrowid
            self.conn.execute("UPDATE ZWAMESSAGE SET ZMEDIAITEM = ? WHERE Z_PK = ?", (item, pk))
            if media and media_bytes is not None:
                target = self.folder / "Message" / media
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(media_bytes)
        return pk

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()


def _lines(name: str, lines: list[tuple[dt.datetime, str, str]]) -> list[tuple[dt.datetime, bool, str]]:
    return [(moment, sender == fx.ME, text) for moment, sender, text in lines]


def build(folder: Path, with_mama_history: bool = True) -> Path:
    """Group Container mit Mama (wie im Export, plus zwei neue Nachrichten von heute), Lea (neu), Bäckerei,
    Familiengruppe und einem Kanal (wird ignoriert)."""
    b = Builder(folder)
    b.chat(MAMA, "Mama")
    b.chat(LEA, "Lea")
    b.chat(BAECKER, "Bäckerei Krume")
    b.chat(FAMILY, "Familie ❤️", 1)
    b.chat(CHANNEL, "Tagesschau", 0)
    b.member(FAMILY, MAMA, "Mama")
    b.member(FAMILY, PAPA, "Papa")
    b.conn.execute("INSERT INTO ZWAPROFILEPUSHNAME(ZJID, ZPUSHNAME) VALUES(?,?)", (PAPA, "Thomas"))

    today = fx.TODAY
    if with_mama_history:
        # Dieselben Nachrichten wie im iPhone-Export (ohne die Medien-Sonderfälle) …
        _, data = fx.mama_export()
        from aegis.social import parser

        chat = parser.parse_export("WhatsApp Chat - Mama.zip", data)
        for m in chat.messages:
            if m.system or m.kind != "text":
                continue
            moment = dt.datetime.fromtimestamp(m.ts, dt.timezone.utc).replace(tzinfo=None)  # Wanduhr → Ortszeit
            b.message(MAMA, moment, m.sender == fx.ME, m.text)
    # … und Neues von heute, das noch in keinem Export steht
    morning = today.replace(hour=7, minute=40) if today.hour >= 8 else today - dt.timedelta(minutes=30)
    b.message(MAMA, morning, False, "Guten Morgen! Denkst du an den Kuchen für Sonntag?")
    b.message(MAMA, morning + dt.timedelta(minutes=3), False, None, 3, media="Media/4917612345678@s.whatsapp.net/a/1/AUDIO-1-morgen.opus",
              media_bytes=b"OggS-fake-voice-1" * 20)
    b.message(MAMA, morning + dt.timedelta(minutes=6), True, "ja klar hab ich auf dem schirm 😂")
    b.message(MAMA, morning + dt.timedelta(minutes=8), False, None, 1,
              media="Media/4917612345678@s.whatsapp.net/b/2/garten.jpg", title="Unser Garten heute",
              media_bytes=fx._jpeg((80, 150, 90)))
    b.message(MAMA, morning + dt.timedelta(minutes=9), False, None, 6)  # Systemhinweis

    rng = random.Random(7)
    for days_back in range(40, 0, -3):
        start = (today - dt.timedelta(days=days_back)).replace(hour=20, minute=rng.randint(0, 40))
        for i in range(rng.randint(2, 5)):
            me = i % 2 == 0
            b.message(LEA, start + dt.timedelta(minutes=4 * i), me,
                      rng.choice(fx.ME_LINES if me else ["hast du zeit am freitag?", "haha ja", "bin dabei 🙌",
                                                             "wie war die klausur?", "lass mal kaffee trinken"]))
    b.message(BAECKER, today - dt.timedelta(days=12), False, "Ihre Torte ist abholbereit.")
    b.message(BAECKER, today - dt.timedelta(days=12, minutes=-30), True, "danke komme gleich")
    b.message(BAECKER, today - dt.timedelta(days=11), False, None, 5, title="Bäckerei Krume")
    for days_back in range(20, 1, -5):
        start = (today - dt.timedelta(days=days_back)).replace(hour=19, minute=0)
        b.message(FAMILY, start, False, "Wer kommt Sonntag zum Grillen?", member=PAPA)
        b.message(FAMILY, start + dt.timedelta(minutes=5), False, "Ich bringe Salat mit.", member=MAMA)
        b.message(FAMILY, start + dt.timedelta(minutes=9), True, "bin dabei 👍")
    b.message(CHANNEL, today - dt.timedelta(days=1), False, "Nachrichten des Tages")
    b.close()
    return folder


def add_message(folder: Path, jid: str, moment: dt.datetime, me: bool, text: str) -> None:
    """Eine neue Nachricht, wie sie WhatsApp für Mac später schreibt."""
    conn = sqlite3.connect(folder / "ChatStorage.sqlite")
    session = conn.execute("SELECT Z_PK FROM ZWACHATSESSION WHERE ZCONTACTJID = ?", (jid,)).fetchone()[0]
    conn.execute("INSERT INTO ZWAMESSAGE(Z_ENT, ZCHATSESSION, ZISFROMME, ZMESSAGEDATE, ZMESSAGETYPE, ZTEXT, ZFROMJID) "
                 "VALUES(9,?,?,?,0,?,?)", (session, int(me), apple(moment), text, None if me else jid))
    conn.commit()
    conn.close()


def build_backup(folder: Path, container: Path, encrypted: bool = False) -> Path:
    """Unverschlüsseltes iPhone-Backup im Finder-Format mit der WhatsApp-Datenbank aus ``container``."""
    import hashlib
    import plistlib
    import shutil

    folder.mkdir(parents=True, exist_ok=True)
    domain = f"AppDomainGroup-{GROUP}"
    manifest = sqlite3.connect(folder / "Manifest.db")
    manifest.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    for source in [container / "ChatStorage.sqlite", *sorted((container / "Message").rglob("*"))]:
        if not source.is_file():
            continue
        relative = source.relative_to(container).as_posix()
        file_id = hashlib.sha1(f"{domain}-{relative}".encode()).hexdigest()
        (folder / file_id[:2]).mkdir(exist_ok=True)
        shutil.copyfile(source, folder / file_id[:2] / file_id)
        manifest.execute("INSERT INTO Files VALUES(?,?,?,1,NULL)", (file_id, domain, relative))
    manifest.commit()
    manifest.close()
    with (folder / "Manifest.plist").open("wb") as handle:
        plistlib.dump({"IsEncrypted": encrypted}, handle)
    with (folder / "Info.plist").open("wb") as handle:
        plistlib.dump({"Device Name": "iPhone von Robin", "Last Backup Date": dt.datetime.now()}, handle)
    return folder


STORE_PACKAGE = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm"


def build_windows(local: Path, mode: str = "verschluesselt", package: str = STORE_PACKAGE) -> Path:
    """Nachgebauter Ordner von WhatsApp für Windows unter ``%LOCALAPPDATA%\\Packages``.

    ``verschluesselt``: Datenbanken ohne SQLite-Kopf (wie die WinUI-App 2022–2025), ``webview``: Chats im Speicher
    von WhatsApp Web (WebView2, ab 2025), ``lesbar``: eine Datenbank im bekannten Format, ``leer``: nicht verknüpft."""
    import os as _os

    root = local / "Packages" / package
    state = root / "LocalState"
    (root / "AC" / "INetCache").mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    settings = state / "settings.db"   # unverschlüsselte Einstellungen gibt es immer – ohne Nachrichten
    with sqlite3.connect(settings) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS prefs (k TEXT PRIMARY KEY, v TEXT)")
        conn.executemany("INSERT OR REPLACE INTO prefs VALUES(?, ?)", [(f"k{i}", "x" * 40) for i in range(40)])
    conn.close()
    if mode == "verschluesselt":
        session = state / "sessions" / "8D3F2A6C41B0E7F1"
        session.mkdir(parents=True, exist_ok=True)
        for name in ("session.db", "messages.db", "contacts.db"):
            (session / name).write_bytes(_os.urandom(8192))
        (state / "nondb_settings16.dat").write_bytes(_os.urandom(256))
    elif mode == "webview":
        leveldb = state / "EBWebView" / "Default" / "IndexedDB" / "https_web.whatsapp.com_0.indexeddb.leveldb"
        leveldb.mkdir(parents=True, exist_ok=True)
        (leveldb / "000003.log").write_bytes(_os.urandom(4096))
        (leveldb / "CURRENT").write_text("MANIFEST-000001\n")
    elif mode == "lesbar":
        build(state / "shared")
    return root
