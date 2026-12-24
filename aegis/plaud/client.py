"""Plaud's official read access for other programs: https://support.plaud.ai/hc/en-us/articles/57751078986265-Plaud-MCP

The server speaks MCP over HTTP (JSON-RPC, answers as JSON or as an event stream) and signs users in with OAuth 2.1:
Ægis registers itself (dynamic client registration), the user agrees on Plaud's own page, Ægis gets a token. It never sees the
Plaud password. The access is read-only: Ægis cannot change or delete anything in Plaud.

Two kinds of accounts answer to different tools. Upgraded ones ("4.0") use ``list_recordings``/``get_recording``/
``read_content``, older ones ``list_files``/``get_file``/``get_transcript``/``get_note``. ``Reader`` finds out which one works
and hands out the same shape for both.

Tokens stay on the device that signed in (``vault_local``): Plaud replaces the refresh token on every renewal, so two devices
sharing one would lock each other out.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json
import logging
import re
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from .. import __version__, netguard
from ..tresor import vault
from . import Busy, PlaudError, SignInNeeded

if TYPE_CHECKING:
    from ..core import Core

log = logging.getLogger("aegis.plaud")

SERVER = "https://mcp.plaud.ai"
PROTOCOL = "2025-06-18"
MAX_ANSWER = 6 * 1024 * 1024
MAX_PAGES = 400
SIGN_IN_SECONDS = 900
CALLBACK = "/api/aufnahmen/plaud/zurueck"
# Plaud only sends people back to https addresses or to the own computer. Where Ægis runs under a plain http address, the
# browser ends on this address, which leads nowhere, and the user copies it into Ægis.
COPY_BACK = "http://localhost:8199/aegis"

_pending: dict[str, dict] = {}                # state → sign-in that is under way (only in memory)
_refreshing: dict[str, asyncio.Lock] = {}


def owner(user_id: int) -> str:
    return f"plaud:{user_id}"


def _http(core: "Core", timeout: float = 45) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, transport=netguard.transport(core.http_transport), follow_redirects=False,
                             headers={"User-Agent": f"Aegis/{__version__}"})


async def _send(core: "Core", method: str, url: str, **options: Any) -> httpx.Response:
    try:
        async with _http(core) as http:
            return await netguard.fetch(http, method, url, MAX_ANSWER, **options)
    except httpx.TimeoutException as exc:
        raise PlaudError("Plaud antwortet gerade nicht.", 504) from exc
    except httpx.HTTPError as exc:
        raise PlaudError("Plaud ist gerade nicht erreichbar.", 502) from exc


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _wait_of(response: httpx.Response) -> int:
    raw = response.headers.get("retry-after", "")
    return int(raw) if raw.isdigit() else 60


# --- Sign-in -----------------------------------------------------------------------------------------------------------
def _callback_for(origin: str) -> tuple[str, bool]:
    """(address Plaud sends the browser back to, does the user have to copy it?)"""
    parts = urlparse(origin)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")):
        return f"{parts.scheme}://{parts.netloc}{CALLBACK}", False
    return COPY_BACK, True


async def begin(core: "Core", user: dict, origin: str) -> dict:
    """Registers Ægis with Plaud and returns the address of Plaud's sign-in page."""
    redirect, copy = _callback_for(origin)
    response = await _send(core, "POST", f"{SERVER}/register", json={
        "client_name": "Aegis", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none"})
    if response.status_code == 429:
        raise Busy(_wait_of(response))
    client_id = _json(response).get("client_id")
    if response.status_code >= 400 or not isinstance(client_id, str) or not client_id:
        raise PlaudError("Plaud hat die Anfrage zum Verbinden abgelehnt. Bitte später noch einmal versuchen.", 502)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    for old in [s for s, p in _pending.items() if p["until"] < time.monotonic() or p["user_id"] == user["id"]]:
        _pending.pop(old, None)
    _pending[state] = {"user_id": user["id"], "verifier": verifier, "client_id": client_id, "redirect": redirect,
                       "until": time.monotonic() + SIGN_IN_SECONDS}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "state": state,
                       "code_challenge": challenge, "code_challenge_method": "S256", "resource": f"{SERVER}/mcp"})
    return {"url": f"{SERVER}/authorize?{query}", "kopieren": copy}


def waiting(state: str) -> int | None:
    """The user a sign-in belongs to – ``None`` if the state is unknown or too old."""
    entry = _pending.get(state or "")
    return entry["user_id"] if entry and entry["until"] > time.monotonic() else None


def from_address(address: str) -> dict:
    """code/state/error from an address the user copied out of the browser."""
    values = parse_qs(urlparse((address or "").strip()).query)
    return {key: (values.get(key) or [""])[0] for key in ("code", "state", "error")}


async def finish(core: "Core", state: str, code: str, error: str = "") -> int:
    """Swaps the code from Plaud's sign-in page for a token. Returns the user the connection belongs to."""
    user_id = waiting(state)
    entry = _pending.pop(state or "", None)
    if user_id is None or entry is None:
        raise PlaudError("Dieser Anmeldelink ist abgelaufen. Bitte in Ægis noch einmal auf „Mit Plaud verbinden“ tippen.", 410)
    if error or not code:
        raise PlaudError("Die Verbindung wurde auf der Plaud-Seite abgebrochen.")
    response = await _send(core, "POST", f"{SERVER}/token", data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": entry["redirect"], "client_id": entry["client_id"],
        "code_verifier": entry["verifier"], "resource": f"{SERVER}/mcp"})
    if response.status_code == 429:
        raise Busy(_wait_of(response))
    if response.status_code >= 400 or not _keep(core, user_id, entry["client_id"], _json(response)):
        raise PlaudError("Plaud hat die Anmeldung nicht bestätigt. Bitte noch einmal verbinden.", 502)
    return user_id


def _keep(core: "Core", user_id: int, client_id: str, data: dict, before: str = "") -> bool:
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        return False
    lifetime = data.get("expires_in")
    lifetime = float(lifetime) if isinstance(lifetime, (int, float)) and lifetime > 0 else 3600.0
    vault.local_put(core, owner(user_id), {"client_id": client_id, "access": token, "refresh": data.get("refresh_token") or before,
                                           "until": time.time() + lifetime})
    return True


def signed_in(core: "Core", user_id: int) -> bool:
    return bool(vault.local_get(core, owner(user_id)).get("access"))


async def _token(core: "Core", user_id: int, refused: str = "") -> str:
    """A valid access token; renews it shortly before it ends or when Plaud has refused it (``refused``)."""
    lock = _refreshing.setdefault(f"{id(core)}:{user_id}", asyncio.Lock())
    async with lock:
        kept = vault.local_get(core, owner(user_id))
        if not kept.get("access"):
            raise SignInNeeded()
        if kept["access"] != refused and kept["until"] - 90 > time.time():
            return kept["access"]
        if not kept.get("refresh"):
            raise SignInNeeded()
        response = await _send(core, "POST", f"{SERVER}/token", data={
            "grant_type": "refresh_token", "refresh_token": kept["refresh"], "client_id": kept["client_id"]})
        if response.status_code == 429:
            raise Busy(_wait_of(response))
        if response.status_code >= 500:
            raise PlaudError("Plaud ist gerade nicht erreichbar.", 502)
        if response.status_code >= 400 or not _keep(core, user_id, kept["client_id"], _json(response), kept["refresh"]):
            raise SignInNeeded()
        return vault.local_get(core, owner(user_id))["access"]


async def sign_out(core: "Core", user_id: int) -> None:
    """Forgets the sign-in here and tells Plaud, if it can be reached."""
    kept = vault.local_get(core, owner(user_id))
    core.db.x("DELETE FROM vault_local WHERE owner = ?", (owner(user_id),))
    if not kept.get("client_id"):
        return
    try:
        await _send(core, "POST", f"{SERVER}/revoke", data={"token": kept.get("refresh") or kept.get("access") or "",
                                                            "client_id": kept["client_id"]})
    except PlaudError as exc:
        log.info("Plaud sign-out: %s", exc)


# --- MCP ---------------------------------------------------------------------------------------------------------------
class ToolFailed(PlaudError):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"Plaud konnte die Anfrage nicht beantworten. ({code})" if code else "Plaud konnte die Anfrage nicht beantworten.", 502)
        self.code, self.said = code, message


def _rpc_answer(response: httpx.Response, number: int) -> dict:
    """The JSON-RPC answer from a JSON body or from an event stream."""
    if "text/event-stream" not in response.headers.get("content-type", ""):
        return _json(response)
    for block in re.split(r"\r?\n\r?\n", response.text):
        data = "\n".join(line[5:].removeprefix(" ") for line in block.splitlines() if line.startswith("data:"))
        try:
            message = json.loads(data) if data else {}
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("id") == number:
            return message
    return {}


class Reader:
    """Reads one user's recordings. ``style``: "neu" (4.0 accounts), "alt" (older accounts), "" = not known yet."""

    def __init__(self, core: "Core", user_id: int, style: str = ""):
        self.core, self.user_id, self.style = core, user_id, style
        self._number = 0

    async def call(self, tool: str, **arguments: Any) -> dict:
        self._number += 1
        body = {"jsonrpc": "2.0", "id": self._number, "method": "tools/call",
                "params": {"name": tool, "arguments": {k: v for k, v in arguments.items() if v is not None}}}
        refused = ""
        for _ in range(2):
            token = await _token(self.core, self.user_id, refused)
            response = await _send(self.core, "POST", f"{SERVER}/mcp", json=body, headers={
                "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": PROTOCOL})
            if response.status_code != 401:
                break
            refused = token
        else:
            raise SignInNeeded()
        if response.status_code == 429:
            raise Busy(_wait_of(response))
        answer = _rpc_answer(response, self._number)
        if response.status_code >= 400 or "result" not in answer:
            raise ToolFailed(str((answer.get("error") or {}).get("code") or response.status_code) if isinstance(answer.get("error"), dict)
                             else str(response.status_code))
        result = answer["result"] if isinstance(answer["result"], dict) else {}
        content = result.get("structuredContent") if isinstance(result.get("structuredContent"), dict) else {}
        if result.get("isError"):
            error = content.get("error") if isinstance(content.get("error"), dict) else {}
            code = str(error.get("code") or "")
            if code == "AUTH_REQUIRED":
                raise SignInNeeded()
            if code == "RATE_LIMITED":
                raise Busy(int(error.get("retry_after_seconds") or 60))
            text = " ".join(str(part.get("text") or "") for part in result.get("content") or [] if isinstance(part, dict))
            raise ToolFailed(code, str(error.get("message") or text)[:300])
        return content

    async def account(self) -> str:
        """Name or address of the Plaud account, to show which one is connected."""
        data = await self.call("get_current_user")
        inner = data.get("data") if isinstance(data.get("data"), dict) else data
        for key in ("email", "nickname", "name", "user_name"):
            if isinstance(inner.get(key), str) and inner[key].strip():
                return inner[key].strip()[:120]
        return ""

    # --- the list, newest first ---
    async def page(self, cursor: str = "") -> tuple[list[dict], str]:
        """One page of recordings and the cursor of the next one ("" = that was the last)."""
        if self.style != "alt":
            try:
                data = await self.call("list_recordings", limit=100, cursor=cursor or None)
            except ToolFailed as exc:
                # Accounts that are not upgraded are refused with the name of the tool to use instead
                if self.style or cursor or exc.code not in ("PERMISSION_DENIED", "UNSUPPORTED", "CONFIGURATION_REQUIRED", "-32602"):
                    raise
                self.style = "alt"
            else:
                self.style = "neu"
                rows = [_listed(r) for r in _dicts(data.get("recordings"))]
                return [r for r in rows if r["plaud_id"]], str(data.get("next_cursor") or "")
        number = int(cursor or 1)
        data = await self.call("list_files", page=number, page_size=100)
        raw = _dicts(data.get("data") if isinstance(data.get("data"), list) else data.get("files"))
        rows = [_listed(r) for r in raw]
        return [r for r in rows if r["plaud_id"]], str(number + 1) if len(raw) >= 100 else ""

    # --- one recording ---
    async def read(self, plaud_id: str) -> dict:
        """transcript (segments), summary (Markdown), marks (milliseconds with note) and meta data."""
        return await (self._read_old(plaud_id) if self.style == "alt" else self._read_new(plaud_id))

    async def _content(self, tool: str, **which: Any) -> tuple[list, str]:
        """All pages of one text: items (transcript) or characters (summary)."""
        items, text, cursor, limit = [], [], None, None
        for _ in range(MAX_PAGES):
            data = await self.call(tool, **which, cursor=cursor, limit=limit)
            found = next((data[key] for key in ("items", "segments", "marks") if isinstance(data.get(key), list)), None)
            if found is not None:
                items += found
            elif isinstance(data.get("text"), str):
                text.append(data["text"])
            cursor = data.get("next_cursor")
            if not cursor:
                return items, "".join(text)
            limit = 500 if found is not None else 16000
        raise PlaudError("Die Mitschrift ist zu lang.")

    async def _read_new(self, plaud_id: str) -> dict:
        data = await self.call("get_recording", file_id=plaud_id)
        out = _listed(data.get("metadata") if isinstance(data.get("metadata"), dict) else {})
        kinds: dict[str, list[dict]] = {}
        for content in _dicts(data.get("contents")):
            if content.get("availability") == "available":
                kinds.setdefault(str(content.get("content_type") or ""), []).append(content)

        async def body(content: dict) -> tuple[list, str]:
            return await self._content("read_content", file_id=plaud_id, content_id=content.get("content_id") or content.get("object_id"))

        out |= {"segments": [], "summary": "", "marks": []}
        for kind in ("POLISHED_TRANSCRIPT", "TRANSCRIPT"):
            if not out["segments"] and kinds.get(kind):
                out["segments"] = _segments(*await body(kinds[kind][0]))
        texts = [_markdown((await body(content))[1]) for content in (kinds.get("SUMMARY") or [])[:5]]
        out["summary"] = "\n\n---\n\n".join(text for text in texts if text)
        if kinds.get("MARK_MEMO"):
            out["marks"] = _marks((await body(kinds["MARK_MEMO"][0]))[0])
        return out

    async def _read_old(self, plaud_id: str) -> dict:
        data = await self.call("get_file", file_id=plaud_id)
        out = _listed(data) | {"segments": [], "summary": "", "marks": []}
        blocks = {str(block.get("data_type") or "") for block in _dicts(data.get("source_list"))}
        for kind in ("transaction_polish", "transaction"):
            if not out["segments"] and kind in blocks:
                out["segments"] = _segments(*await self._content("get_transcript", file_id=plaud_id, block=kind))
        if "mark_memo" in blocks:
            out["marks"] = _marks((await self._content("get_transcript", file_id=plaud_id, block="mark_memo"))[0])
        notes = [i for i, note in enumerate(_dicts(data.get("note_list"))) if note.get("data_type") != "high_light"]
        texts = [_markdown((await self._content("get_note", file_id=plaud_id, note_index=i))[1]) for i in notes[:5]]
        out["summary"] = "\n\n---\n\n".join(text for text in texts if text)
        return out

    async def audio_url(self, plaud_id: str) -> str:
        """A link to the sound file that Plaud makes for a short time."""
        if self.style == "alt":
            link = (await self.call("get_file", file_id=plaud_id)).get("presigned_url")
        else:
            contents = _dicts((await self.call("get_recording", file_id=plaud_id, include_downloads=True)).get("contents"))
            link = next((c["download_url"] for kind in ("AUDIO_TRANSCODED", "AUDIO") for c in contents
                         if c.get("content_type") == kind and c.get("download_available") and c.get("download_url")), "")
        if not isinstance(link, str) or urlparse(link).scheme != "https":
            raise PlaudError("Plaud gibt für diese Aufnahme gerade keinen Ton heraus.", 404)
        return link


async def download(core: "Core", link: str, limit: int) -> bytes:
    try:
        async with _http(core, 300) as http:
            response = await netguard.fetch(http, "GET", link, limit)
    except httpx.HTTPError as exc:
        raise PlaudError("Der Ton ließ sich nicht von Plaud laden.", 502) from exc
    if response.status_code != 200:
        raise PlaudError("Der Ton ließ sich nicht von Plaud laden.", 502)
    return response.content


def sound_name(link: str) -> str:
    """A file name with the right ending for the speech recognition."""
    ending = urlparse(link).path.rpartition(".")[2].lower()
    return f"aufnahme.{ending}" if ending in ("mp3", "wav", "ogg", "opus", "m4a", "aac", "flac", "webm") else "aufnahme.mp3"


def from_text(text: str) -> list[dict]:
    """A transcript without times → paragraphs of a few sentences."""
    sentences, out = re.split(r"(?<=[.!?])\s+", " ".join(text.split())), [""]
    for sentence in sentences:
        if len(out[-1]) + len(sentence) > 400 and out[-1]:
            out.append("")
        out[-1] = f"{out[-1]} {sentence}".strip()
    return [{"s": 0, "e": 0, "w": "", "t": part} for part in out if part]


# --- Plaud's shapes → ours ----------------------------------------------------------------------------------------------
def _dicts(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _time(value: Any) -> float | None:
    """Epoch milliseconds or ISO text (UTC unless it says otherwise) → seconds."""
    number = _num(value)
    if number is not None:
        return number / 1000 if number > 0 else None
    try:
        when = dt.datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).timestamp()


def _listed(row: dict) -> dict:
    started = next((t for key in ("start_at_ms", "start_at", "created_at_ms", "created_at") if (t := _time(row.get(key)))), None)
    length = _num(row.get("duration_ms")) or _num(row.get("duration")) or 0
    return {"plaud_id": str(row.get("file_id") or row.get("id") or "").strip()[:200], "title": str(row.get("name") or "").strip()[:200],
            "started_at": started, "seconds": round(length / 1000), "version": str(row.get("version_ms") or "")}


def _segments(items: list, text: str = "") -> list[dict]:
    """{"s": start in ms, "e": end in ms, "w": who, "t": text} – neighbouring lines of the same speaker stay apart."""
    out = []
    for item in _dicts(items):
        said = str(item.get("content") or item.get("text") or "").strip()
        if said:
            out.append({"s": int(_num(item.get("start_time")) or _num(item.get("start_ms")) or 0),
                        "e": int(_num(item.get("end_time")) or _num(item.get("end_ms")) or 0),
                        "w": str(item.get("speaker") or item.get("original_speaker") or "").strip()[:80], "t": said})
    return out or [{"s": 0, "e": 0, "w": "", "t": line.strip()} for line in text.splitlines() if line.strip()]


def _marks(items: list) -> list[dict]:
    out = []
    for item in _dicts(items):
        at = next((n for key in ("mark_time", "time", "start_time", "timestamp", "start_ms") if (n := _num(item.get(key))) is not None), None)
        note = str(item.get("content") or item.get("text") or item.get("note") or "").strip()[:500]
        if at is not None or note:
            out.append({"s": int(at or 0), "t": note})
    return out[:200]


def _markdown(text: str) -> str:
    """A summary comes as Markdown, sometimes wrapped in JSON. Pictures would load from outside, so they are left out."""
    text = (text or "").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = {}
        inner = next((data[key] for key in ("ai_content", "content", "markdown", "summary", "text") if isinstance(data.get(key), str)), "")
        text = inner.strip() or text
    return re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text).strip()
