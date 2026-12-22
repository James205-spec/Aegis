"""Wo liegen E-Mails auf diesem Rechner – und wie liest Ægis sie, ohne etwas zu verändern?

* ``apple`` – **Apple Mail** (Mac) legt jede Nachricht als ``.emlx`` unter ``~/Library/Mail/V…/`` ab. Große Anhänge
  liegen bei ``.partial.emlx`` daneben im Ordner ``Attachments``. macOS schützt den Ordner: Ægis braucht
  „Festplattenvollzugriff“ (wie beim WhatsApp-Abgleich).
* ``thunderbird`` – **Thunderbird** (Mac, Windows, Linux) speichert jeden Ordner als mbox-Datei (oder Maildir) im
  Profil. Ægis merkt sich je Datei, bis wohin es gelesen hat, und liest beim nächsten Mal nur das Neue.
* ``outlook`` – **Outlook für Windows** (das klassische Outlook): Ægis fragt Outlook über die offizielle
  Windows-Schnittstelle (COM) per PowerShell nach neuen Mails. Das neue Outlook hat diese Schnittstelle nicht – dann
  hilft der Eingangsordner (Mails als ``.eml`` hineinziehen) oder Thunderbird.
* ``ordner`` – ein **Eingangsordner** (Standard ``Ægis/E-Mail-Eingang``) für ``.eml``, ``.emlx`` und ``.mbox``:
  Mails aus jedem Programm hineinziehen, Ægis liest sie selbst.

Papierkorb, Spam, Entwürfe, Postausgang und (wenn nicht anders gewählt) Gesendet überspringt Ægis.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import parse

KINDS = {"apple": "Apple Mail", "thunderbird": "Thunderbird", "outlook": "Outlook (Windows)", "ordner": "Eingangsordner"}
DEFAULT_INTERVAL = {"apple": 10, "thunderbird": 10, "outlook": 15, "ordner": 10}
INBOX_NAME = "E-Mail-Eingang"
SKIP = re.compile(r"(trash|papierkorb|deleted|gel(ö|oe)scht|junk|spam|werbung|drafts|entw(ü|ue)rfe|outbox|"
                  r"postausgang|ausgang|templates|vorlagen|unsent)", re.I)
SENT = re.compile(r"(sent|gesendet|versendet|gesendete)", re.I)
FILE_SUFFIXES = (".eml", ".emlx", ".mbox", ".mbx")


class QuellenError(Exception):
    """Fehler mit verständlicher Meldung."""


def permission_hint(what: str = "Apple Mail") -> str:
    return (f"macOS hat den Zugriff auf die Mails von {what} verweigert. Öffnen Sie Systemeinstellungen → Datenschutz & "
            "Sicherheit → Festplattenvollzugriff und schalten Sie Ægis ein. Danach Ægis neu starten.")


def skipped(folder: str, include_sent: bool = False) -> bool:
    return bool(SKIP.search(folder)) or (not include_sent and bool(SENT.search(folder)))


# --- Fundorte -------------------------------------------------------------------------------------------------------
def apple_root() -> Path:
    return Path.home() / "Library" / "Mail"


def thunderbird_roots() -> list[Path]:
    roots = [Path.home() / "Library" / "Thunderbird" / "Profiles", Path.home() / ".thunderbird"]
    if os.environ.get("APPDATA"):
        roots.insert(0, Path(os.environ["APPDATA"]) / "Thunderbird" / "Profiles")
    roots.append(Path.home() / "AppData" / "Roaming" / "Thunderbird" / "Profiles")
    return roots


def thunderbird_profiles() -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for root in thunderbird_roots():
        with contextlib.suppress(OSError):
            if not root.is_dir():
                continue
            for profile in sorted(root.iterdir()):
                if str(profile) in seen or not profile.is_dir():
                    continue
                if (profile / "Mail").is_dir() or (profile / "ImapMail").is_dir():
                    seen.add(str(profile))
                    out.append(profile)
    return out


def outlook_available() -> bool:
    """Klassisches Outlook für Windows installiert? (COM-Klasse Outlook.Application registriert)"""
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Outlook.Application\CLSID"):
            return True
    except OSError:
        return False


def discover() -> list[dict]:
    """Fundorte auf diesem Rechner, ohne Mails zu lesen."""
    found: list[dict] = []
    root = apple_root()
    with contextlib.suppress(OSError):
        if root.is_dir():
            try:
                versions = [p for p in root.iterdir() if re.fullmatch(r"V\d+", p.name)]
                hint = "" if versions else "Kein Postfach von Apple Mail gefunden."
            except PermissionError:
                hint = "Ægis braucht dafür „Festplattenvollzugriff“ (Systemeinstellungen → Datenschutz & Sicherheit)."
            found.append({"kind": "apple", "path": str(root), "label": "Apple Mail", "hint": hint})
    for profile in thunderbird_profiles():
        name = profile.name.split(".", 1)[-1] if "." in profile.name else profile.name
        found.append({"kind": "thunderbird", "path": str(profile), "label": f"Thunderbird ({name})", "hint": ""})
    if outlook_available():
        found.append({"kind": "outlook", "path": "outlook", "label": "Outlook (Windows)",
                      "hint": "Klassisches Outlook. Ægis fragt Outlook selbst – Outlook muss dafür nicht offen sein."})
    return found


def resolve(kind: str, path: str = "") -> tuple[str, str]:
    """(Pfad, Bezeichnung) einer neuen Quelle prüfen."""
    path = os.path.expanduser((path or "").strip())
    if kind == "apple":
        root = Path(path) if path else apple_root()
        if not root.is_dir():
            raise QuellenError("Apple Mail wurde auf diesem Rechner nicht gefunden (~/Library/Mail fehlt).")
        try:
            list(root.iterdir())
        except PermissionError as exc:
            raise QuellenError(permission_hint()) from exc
        return str(root), "Apple Mail"
    if kind == "thunderbird":
        if path:
            profile = Path(path)
            if not ((profile / "Mail").is_dir() or (profile / "ImapMail").is_dir()):
                raise QuellenError(f"„{profile}“ ist kein Thunderbird-Profil (Ordner Mail oder ImapMail fehlt).")
        else:
            profiles = thunderbird_profiles()
            if not profiles:
                raise QuellenError("Kein Thunderbird-Profil auf diesem Rechner gefunden.")
            profile = profiles[0]
        name = profile.name.split(".", 1)[-1] if "." in profile.name else profile.name
        return str(profile), f"Thunderbird ({name})"
    if kind == "outlook":
        if sys.platform != "win32":
            raise QuellenError("Outlook lässt sich nur auf einem Windows-PC abrufen. Auf dem Mac: Apple Mail, "
                               "Thunderbird oder den Eingangsordner nutzen.")
        return "outlook", "Outlook (Windows)"
    raise QuellenError("Unbekannte Quelle.")


# --- Gemeinsam: eine gelesene Mail mit Herkunft -------------------------------------------------------------------
@dataclass
class Found:
    mail: parse.ParsedMail
    folder: str = ""
    account: str = ""
    origin: dict = field(default_factory=dict)  # wo die Mail liegt (Datei, Position) – für „Anhang öffnen“


@dataclass
class Batch:
    mails: list[Found] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)  # Dateien, die sich nicht lesen ließen
    more: bool = False  # Grenze je Durchlauf erreicht – beim nächsten Mal geht es weiter
    state: dict = field(default_factory=dict)  # neuer Lesestand der Quelle
    scanned: int = 0


def _too_old(ts: float | None, since: float) -> bool:
    return bool(ts) and ts < since


# --- Apple Mail -------------------------------------------------------------------------------------------------------
def _apple_folder(path: Path, root: Path) -> tuple[str, str]:
    """(Ordner, Konto) aus dem Pfad …/V10/<Konto>/INBOX.mbox/<…>/Messages/123.emlx."""
    parts = path.relative_to(root).parts
    boxes = [p[:-5] for p in parts if p.endswith(".mbox")]
    account = parts[1] if len(parts) > 2 else ""
    account = account if "@" in account else ""
    if account.startswith(("IMAP-", "POP-", "EWS-")):
        account = account.split("-", 1)[1]
    return "/".join(boxes) or "Postfach", account


def apple_files(root: Path, include_sent: bool = False) -> list[tuple[float, Path]]:
    out: list[tuple[float, Path]] = []
    try:
        versions = [p for p in root.iterdir() if re.fullmatch(r"V\d+", p.name)]
    except PermissionError as exc:
        raise QuellenError(permission_hint()) from exc
    for version in versions:
        for current, dirs, files in os.walk(version, onerror=None):
            name = os.path.basename(current)
            if name.endswith(".mbox") and skipped(name[:-5], include_sent):
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if d not in ("Attachments", "MailData") and not d.startswith(".")]
            if name != "Messages":
                continue
            for file in files:
                if file.endswith(".emlx"):
                    path = Path(current) / file
                    with contextlib.suppress(OSError):
                        out.append((path.stat().st_mtime, path))
    out.sort(key=lambda item: (item[0], str(item[1])))
    return out


def apple_extra(path: Path) -> list[tuple[str, bytes]]:
    """Anhänge einer ``.partial.emlx``: liegen unter ``../Attachments/<Nummer>/<Teil>/<Datei>``."""
    if not path.name.endswith(".partial.emlx"):
        return []
    number = path.name.split(".", 1)[0]
    folder = path.parent.parent / "Attachments" / number
    out: list[tuple[str, bytes]] = []
    with contextlib.suppress(OSError):
        for part in sorted(folder.iterdir()) if folder.is_dir() else []:
            for file in sorted(part.iterdir()) if part.is_dir() else []:
                if file.is_file() and parse.readable(file.name) and file.stat().st_size <= parse.MAX_READ_ATTACHMENT:
                    out.append((file.name, file.read_bytes()))
                if len(out) >= parse.MAX_READ_PER_MAIL:
                    return out
    return out


def _file_batch(files: list[tuple[float, Path]], state: dict, since: float, limit: int, root: Path,
                folder_of, kind: str) -> Batch:
    """Dateien mit einer Mail je Datei (Apple Mail, Maildir): nach Änderungszeit, ab dem letzten Merker."""
    seen = float(state.get("seen_mtime") or 0)
    edge = set(state.get("edge") or [])
    batch = Batch()
    last_mtime, last_edge = seen, set(edge)
    for mtime, path in files:
        if mtime < seen or (mtime == seen and str(path) in edge):
            continue
        if mtime < since - 86400:  # Datei älter als der Zeitraum (ein Tag Spielraum für spät geladene Mails)
            last_mtime, last_edge = (mtime, {str(path)}) if mtime > last_mtime else (mtime, last_edge | {str(path)})
            continue
        if len(batch.mails) + len(batch.skipped) >= limit:
            batch.more = True
            break
        batch.scanned += 1
        try:
            data = parse.read_file(path)
            info = parse.header_info(data)
            if not _too_old(info["ts"], since):
                extra = apple_extra(path) if kind == "apple" else []
                mail = parse.parse_bytes(data, fallback_ts=mtime, extra=extra)
                folder, account = folder_of(path)
                batch.mails.append(Found(mail, folder, account, {"kind": kind, "file": str(path)}))
        except PermissionError as exc:
            raise QuellenError(permission_hint() if kind == "apple" else f"Kein Zugriff auf {path}.") from exc
        except (parse.MailParseError, OSError) as exc:
            batch.skipped.append({"file": path.name, "error": str(exc)[:160]})
        if mtime > last_mtime:
            last_mtime, last_edge = mtime, {str(path)}
        else:
            last_edge.add(str(path))
    batch.state = {"seen_mtime": last_mtime, "edge": sorted(last_edge)[-200:]}
    return batch


def read_apple(path: str, state: dict, since: float, limit: int, include_sent: bool = False) -> Batch:
    root = Path(path)
    if not root.is_dir():
        raise QuellenError("Der Ordner von Apple Mail fehlt.")
    files = apple_files(root, include_sent)
    return _file_batch(files, state, since, limit, root, lambda p: _apple_folder(p, root), "apple")


# --- mbox-Dateien (Thunderbird, Eingangsordner) ----------------------------------------------------------------------
def _mbox_part(path: Path, state_entry: dict, since: float, budget: int, folder: str, account: str,
               batch: Batch, kind: str) -> dict:
    """Liest neue Nachrichten einer mbox-Datei ab dem gemerkten Byte. Liefert den neuen Merker."""
    try:
        stat = path.stat()
    except OSError:
        return state_entry
    pos = int(state_entry.get("pos") or 0)
    if stat.st_size < pos:  # Datei verkleinert (Thunderbird hat komprimiert) – von vorn, Doppeltes erkennt Ægis
        pos = 0
    if stat.st_size == pos and state_entry.get("mtime") == int(stat.st_mtime):
        return state_entry
    end = pos
    count = 0
    try:
        for begin, stop, data in parse.iter_mbox(path, pos):
            if count >= budget:
                batch.more = True
                break
            end = stop
            info = parse.header_info(data)
            if info["deleted"] or _too_old(info["ts"], since):
                continue
            count += 1
            batch.scanned += 1
            try:
                mail = parse.parse_bytes(data, fallback_ts=stat.st_mtime)
            except parse.MailParseError as exc:
                batch.skipped.append({"file": f"{path.name} @{begin}", "error": str(exc)[:160]})
                continue
            batch.mails.append(Found(mail, folder, account, {"kind": kind, "file": str(path), "pos": begin,
                                                             "end": stop}))
    except PermissionError as exc:
        raise QuellenError(f"Kein Zugriff auf {path}.") from exc
    return {"pos": end, "mtime": int(stat.st_mtime) if not batch.more else 0, "size": stat.st_size}


def thunderbird_boxes(profile: Path, include_sent: bool = False) -> list[tuple[Path, str, str]]:
    """(Datei, Ordner, Konto) aller mbox-Dateien eines Profils."""
    out: list[tuple[Path, str, str]] = []
    for base in ("Mail", "ImapMail"):
        top = profile / base
        if not top.is_dir():
            continue
        for account_dir in sorted(top.iterdir()):
            if not account_dir.is_dir():
                continue
            account = "Lokale Ordner" if account_dir.name == "Local Folders" else account_dir.name
            for current, dirs, files in os.walk(account_dir):
                dirs[:] = [d for d in dirs if d.endswith(".sbd")]
                rel = Path(current).relative_to(account_dir)
                prefix = "/".join(p[:-4] if p.endswith(".sbd") else p for p in rel.parts)
                for file in sorted(files):
                    if "." in file and not file.endswith((".mbox", ".mbx")) or file.startswith("."):
                        continue
                    folder = f"{prefix}/{file}" if prefix else file
                    if skipped(file, include_sent):
                        continue
                    path = Path(current) / file
                    if (path.parent / f"{file}.msf").exists() or parse.is_mbox(path):
                        out.append((path, folder, account))
    return out


def thunderbird_maildir(profile: Path, include_sent: bool = False) -> list[tuple[float, Path]]:
    files: list[tuple[float, Path]] = []
    for base in ("Mail", "ImapMail"):
        for current, dirs, names in os.walk(profile / base):
            if os.path.basename(current) not in ("cur", "new"):
                continue
            if skipped(os.path.basename(os.path.dirname(current)), include_sent):
                continue
            for name in names:
                path = Path(current) / name
                with contextlib.suppress(OSError):
                    files.append((path.stat().st_mtime, path))
    files.sort(key=lambda item: (item[0], str(item[1])))
    return files


def read_thunderbird(path: str, state: dict, since: float, limit: int, include_sent: bool = False) -> Batch:
    profile = Path(path)
    if not profile.is_dir():
        raise QuellenError(f"Das Thunderbird-Profil „{profile}“ fehlt.")
    batch = Batch()
    files_state = dict(state.get("files") or {})
    for file, folder, account in thunderbird_boxes(profile, include_sent):
        budget = limit - len(batch.mails) - len(batch.skipped)
        if budget <= 0:
            batch.more = True
            break
        key = str(file.relative_to(profile))
        files_state[key] = _mbox_part(file, files_state.get(key) or {}, since, budget, folder, account, batch,
                                      "thunderbird")
    maildir = thunderbird_maildir(profile, include_sent)
    md_state = {}
    if maildir and not batch.more:
        def folder_of(p: Path) -> tuple[str, str]:
            rel = p.relative_to(profile).parts
            return (rel[-3] if len(rel) >= 3 else "Postfach"), (rel[1] if len(rel) > 3 else "")

        extra = _file_batch(maildir, state.get("maildir") or {}, since, limit - len(batch.mails), profile, folder_of,
                            "thunderbird")
        batch.mails += extra.mails
        batch.skipped += extra.skipped
        batch.more = batch.more or extra.more
        batch.scanned += extra.scanned
        md_state = extra.state
    batch.state = {"files": files_state, "maildir": md_state or state.get("maildir") or {}}
    return batch


def folder_files(folder: Path) -> list[Path]:
    out: list[Path] = []
    for current, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "Verarbeitet"]
        for name in sorted(files):
            if name.startswith("."):
                continue
            path = Path(current) / name
            if name.lower().endswith(FILE_SUFFIXES) or ("." not in name and parse.is_mbox(path)):
                out.append(path)
        if len(out) >= 2000:
            break
    return out


def read_folder(path: str, state: dict, since: float, limit: int) -> Batch:
    folder = Path(path)
    if not folder.is_dir():
        raise QuellenError(f"Der Eingangsordner „{folder}“ fehlt.")
    batch = Batch()
    files_state = dict(state.get("files") or {})
    try:
        files = folder_files(folder)
    except PermissionError as exc:
        raise QuellenError(f"Kein Zugriff auf den Eingangsordner „{folder}“.") from exc
    for file in files:
        if len(batch.mails) + len(batch.skipped) >= limit:
            batch.more = True
            break
        key = str(file.relative_to(folder))
        rel_folder = str(file.parent.relative_to(folder)) if file.parent != folder else "Eingangsordner"
        if file.name.lower().endswith((".mbox", ".mbx")) or "." not in file.name:
            files_state[key] = _mbox_part(file, files_state.get(key) or {}, 0, limit - len(batch.mails), rel_folder,
                                          "", batch, "ordner")
            continue
        try:
            stat = file.stat()
        except OSError:
            continue
        fingerprint = f"{stat.st_size}:{int(stat.st_mtime)}"
        if (files_state.get(key) or {}).get("fp") == fingerprint:
            continue
        batch.scanned += 1
        try:
            mail = parse.parse_bytes(parse.read_file(file), fallback_ts=stat.st_mtime)
            batch.mails.append(Found(mail, rel_folder, "", {"kind": "ordner", "file": str(file)}))
            files_state[key] = {"fp": fingerprint}
        except (parse.MailParseError, OSError) as exc:
            batch.skipped.append({"file": file.name, "error": str(exc)[:160]})
            files_state[key] = {"fp": fingerprint, "error": str(exc)[:160]}
    batch.state = {"files": files_state}
    return batch


# --- Outlook für Windows (COM über PowerShell) -------------------------------------------------------------------------
OUTLOOK_SCRIPT = r"""
param([string]$Since, [int]$Max, [string]$Out, [string]$AttDir, [int]$IncludeSent)
$ErrorActionPreference = 'Stop'
try { $ol = [Runtime.InteropServices.Marshal]::GetActiveObject('Outlook.Application') }
catch { $ol = New-Object -ComObject Outlook.Application }
$ns = $ol.GetNamespace('MAPI')
$since = [datetime]::Parse($Since, [Globalization.CultureInfo]::InvariantCulture).ToLocalTime()
$filter = "[ReceivedTime] >= '" + $since.ToString('g') + "'"
$skipIds = @{}
foreach ($store in $ns.Stores) {
  foreach ($kind in @(3, 4, 16, 23) + $(if ($IncludeSent -eq 1) { @() } else { @(5) })) {
    try { $skipIds[$store.GetDefaultFolder($kind).EntryID] = 1 } catch { }
  }
}
$found = New-Object System.Collections.ArrayList
function Walk($folder) {
  if ($skipIds.ContainsKey($folder.EntryID)) { return }
  if ($folder.DefaultItemType -eq 0) {
    try {
      $items = $folder.Items.Restrict($filter)
      foreach ($it in $items) {
        if ($it.Class -eq 43) { [void]$found.Add(@{ id = $it.EntryID; store = $folder.StoreID; t = $it.ReceivedTime; f = $folder.FolderPath }) }
      }
    } catch { }
  }
  foreach ($sub in $folder.Folders) { Walk $sub }
}
foreach ($store in $ns.Stores) { try { Walk $store.GetRootFolder() } catch { } }
$sorted = $found | Sort-Object { $_.t }
$total = $sorted.Count
$out = New-Object System.Collections.ArrayList
$n = 0
foreach ($ref in $sorted) {
  if ($n -ge $Max) { break }
  $n++
  try {
    $it = $ns.GetItemFromID($ref.id, $ref.store)
    $addr = $it.SenderEmailAddress
    if ($it.SenderEmailType -eq 'EX') { try { $addr = $it.Sender.GetExchangeUser().PrimarySmtpAddress } catch { } }
    $pa = $it.PropertyAccessor
    $mid = ''; $head = ''
    try { $mid = $pa.GetProperty('http://schemas.microsoft.com/mapi/proptag/0x1035001F') } catch { }
    try { $head = $pa.GetProperty('http://schemas.microsoft.com/mapi/proptag/0x007D001F') } catch { }
    $atts = New-Object System.Collections.ArrayList
    $saved = 0
    foreach ($a in $it.Attachments) {
      $entry = @{ name = $a.FileName; size = $a.Size; file = '' }
      $low = ('' + $a.FileName).ToLower()
      if ($saved -lt 3 -and $a.Size -le 8388608 -and ($low.EndsWith('.pdf') -or $low.EndsWith('.txt') -or $low.EndsWith('.xml'))) {
        $target = Join-Path $AttDir ("$n-$saved-" + [IO.Path]::GetFileName($a.FileName))
        try { $a.SaveAsFile($target); $entry.file = $target; $saved++ } catch { }
      }
      [void]$atts.Add($entry)
    }
    $body = '' + $it.Body
    if ($body.Length -gt 40000) { $body = $body.Substring(0, 40000) }
    [void]$out.Add(@{ entry_id = $ref.id; store_id = $ref.store; message_id = $mid; subject = $it.Subject;
      from_name = $it.SenderName; from_addr = $addr; to = $it.To; cc = $it.CC;
      received = $it.ReceivedTime.ToUniversalTime().ToString('o'); folder = $ref.f; body = $body;
      bulk = ($head -match '(?im)^(List-Unsubscribe|List-Id|Precedence:\s*(bulk|list))'); attachments = $atts })
  } catch { }
}
$json = @{ total = $total; items = $out } | ConvertTo-Json -Depth 5 -Compress
[IO.File]::WriteAllText($Out, $json, (New-Object Text.UTF8Encoding($false)))
"""

_runner = None  # Tests setzen hier einen Ersatz für PowerShell ein: fn(args: list[str]) -> None (schreibt $Out)


def _iso_ts(value: str) -> float | None:
    import datetime as dt

    try:
        when = dt.datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return when.timestamp()


def _run_powershell(args: list[str]) -> None:
    exe = shutil.which("powershell.exe") or shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        raise QuellenError("PowerShell wurde nicht gefunden – Outlook lässt sich so nicht abrufen.")
    result = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", *args],
                            capture_output=True, text=True, timeout=900,
                            creationflags=0x08000000 if os.name == "nt" else 0)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or [""]
        if "80040154" in (result.stderr or "") or "ComObject" in (result.stderr or ""):
            raise QuellenError("Outlook antwortet nicht über die Windows-Schnittstelle. Das neue Outlook kann das nicht – "
                               "nutzen Sie das klassische Outlook, Thunderbird oder ziehen Sie Mails als .eml in den "
                               "Eingangsordner.")
        raise QuellenError(f"Outlook ließ sich nicht abrufen: {detail[0][:200]}")


def read_outlook(state: dict, since: float, limit: int, include_sent: bool = False) -> Batch:
    import datetime as dt

    start = max(float(state.get("since") or 0), since)
    work = Path(tempfile.mkdtemp(prefix="aegis-outlook-"))
    try:
        script = work / "abruf.ps1"
        script.write_text(OUTLOOK_SCRIPT, encoding="utf-8-sig")
        out_file = work / "mails.json"
        att_dir = work / "anhaenge"
        att_dir.mkdir()
        args = [str(script), "-Since", dt.datetime.fromtimestamp(start, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "-Max", str(limit), "-Out", str(out_file), "-AttDir", str(att_dir), "-IncludeSent",
                "1" if include_sent else "0"]
        (_runner or _run_powershell)(args)
        try:
            data = json.loads(out_file.read_text("utf-8-sig") or "{}")
        except (OSError, ValueError) as exc:
            raise QuellenError("Outlook hat keine lesbare Antwort geliefert.") from exc
        items = data.get("items") or []
        if isinstance(items, dict):  # PowerShell macht aus einer Liste mit einem Eintrag ein Objekt
            items = [items]
        batch = Batch(more=int(data.get("total") or 0) > len(items))
        last = start
        for item in items:
            ts = _iso_ts(str(item.get("received") or ""))
            atts = item.get("attachments") or []
            if isinstance(atts, dict):
                atts = [atts]
            attachments = []
            for entry in atts:
                text = ""
                file = str(entry.get("file") or "")
                if file:
                    with contextlib.suppress(OSError):
                        text = parse.read_attachment(str(entry.get("name") or "anhang.pdf"), Path(file).read_bytes())
                name = str(entry.get("name") or "Anhang")[:160]
                attachments.append(parse.Attachment(name, "application/pdf" if name.lower().endswith(".pdf")
                                                    else "application/octet-stream", int(entry.get("size") or 0), text))
            split = lambda v: [p.strip() for p in str(v or "").split(";") if p.strip()][:30]  # noqa: E731
            mail = parse.ParsedMail(
                message_id=str(item.get("message_id") or "").strip("<> ")[:300], subject=str(item.get("subject") or "")[:300],
                from_name=str(item.get("from_name") or "")[:160], from_addr=str(item.get("from_addr") or "").lower()[:200],
                to=split(item.get("to")), cc=split(item.get("cc")), ts=ts,
                body=parse._clean(str(item.get("body") or ""))[:parse.MAX_BODY], attachments=attachments,
                bulk=bool(item.get("bulk")),
                automatic=bool(re.search(r"no-?reply|do-?not-?reply|mailer-daemon", str(item.get("from_addr") or ""), re.I)))
            folder = str(item.get("folder") or "").strip("\\").split("\\", 1)
            batch.mails.append(Found(mail, folder[-1] if folder else "Posteingang",
                                     folder[0] if len(folder) > 1 else "",
                                     {"kind": "outlook", "entry_id": item.get("entry_id"), "store_id": item.get("store_id")}))
            batch.scanned += 1
            if ts and ts > last:
                last = ts
        batch.state = {"since": last}
        return batch
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- Anhang aus dem Original holen --------------------------------------------------------------------------------------
def original_bytes(origin: dict) -> bytes:
    """Die Original-Nachricht (nur auf dem Rechner, auf dem sie liegt)."""
    file = Path(str(origin.get("file") or ""))
    if not file.is_file():
        raise QuellenError("Die Original-Mail liegt nicht (mehr) auf diesem Rechner.")
    if "pos" in origin:
        with file.open("rb") as handle:
            handle.seek(int(origin["pos"]))
            for _begin, _end, data in parse.iter_mbox(file, int(origin["pos"]), 1):
                return data
        raise QuellenError("Die Mail steht nicht mehr an dieser Stelle (Ordner komprimiert?).")
    return parse.read_file(file)


def original_attachment(origin: dict, name: str) -> bytes:
    import email
    import email.policy

    file = Path(str(origin.get("file") or ""))
    if origin.get("kind") == "apple":
        for extra_name, blob in apple_extra(file):
            if extra_name == name:
                return blob
    msg = email.message_from_bytes(original_bytes(origin), policy=email.policy.default)
    for part in msg.iter_attachments():
        if (part.get_filename() or "") == name:
            return part.get_payload(decode=True) or b""
    raise QuellenError("Den Anhang gibt es in der Original-Mail nicht.")


def now_ts() -> float:
    return time.time()
