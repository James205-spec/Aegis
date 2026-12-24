"""A stand-in for Plaud's MCP server (tests/test_plaud.py, e2e/serve_plaud.py): sign-in, both kinds of accounts, sound files.

Shapes and error codes follow Plaud's own published server (npm: @plaud-ai/mcp) and its documentation.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import httpx

SOUND = b"ID3" + bytes(range(256)) * 40


def recording(rec_id: str, title: str, start_ms: int, minutes: float, lines: list[tuple[int, str, str]] = (), summary: str = "",
              marks: list[tuple[int, str]] = (), version: int = 1, polished: list[tuple[int, str, str]] = ()) -> dict:
    return {"id": rec_id, "title": title, "start_ms": start_ms, "duration_ms": int(minutes * 60000), "lines": list(lines),
            "summary": summary, "marks": list(marks), "version": version, "polished": list(polished)}


def _utterances(lines) -> list[dict]:
    return [{"content": text, "start_time": at, "end_time": at + 4000, "speaker": who} for at, who, text in lines]


class PlaudServer:
    def __init__(self, recordings: list[dict] = (), upgraded: bool = True, stream: bool = True, page: int = 100):
        self.recordings, self.upgraded, self.stream, self.page_size = list(recordings), upgraded, stream, page
        self.clients: dict[str, str] = {}
        self.codes: dict[str, dict] = {}
        self.access: set[str] = set()
        self.refresh: set[str] = set()
        self.calls: list[str] = []
        self.busy = 0        # so many tool calls are answered with "too many requests"
        self.down = False
        self.broken: set[str] = set()
        self.sound, self.sound_type = SOUND, "audio/mpeg"

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # --- HTTP ---
    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "files.plaud.example":
            return self._sound(request)
        assert request.url.host == "mcp.plaud.ai", request.url
        if self.down:
            raise httpx.ConnectError("down")
        path = request.url.path
        if path == "/register":
            uri = json.loads(request.content)["redirect_uris"][0]
            parts = urlparse(uri)
            if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
                return httpx.Response(400, json={"error": "invalid_redirect_uri"})
            client = secrets.token_hex(8)
            self.clients[client] = uri
            return httpx.Response(201, json={"client_id": client, "redirect_uris": [uri]})
        if path == "/token":
            return self._token({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        if path == "/revoke":
            self.refresh.discard(parse_qs(request.content.decode())["token"][0])
            self.calls.append("revoke")
            return httpx.Response(200, json={})
        if path == "/mcp":
            return self._mcp(request)
        return httpx.Response(404)

    def agree(self, url: str) -> str:
        """The user agrees on Plaud's page: returns the address the browser is sent to."""
        query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        assert query["redirect_uri"] == self.clients[query["client_id"]] and query["code_challenge_method"] == "S256"
        code = secrets.token_hex(8)
        self.codes[code] = query
        return f"{query['redirect_uri']}?code={code}&state={query['state']}"

    def _token(self, form: dict) -> httpx.Response:
        refused = httpx.Response(400, json={"error": "invalid_grant"})
        if form["grant_type"] == "authorization_code":
            query = self.codes.pop(form["code"], None)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if not query or query["code_challenge"] != challenge or query["redirect_uri"] != form["redirect_uri"]:
                return refused
        elif form["refresh_token"] not in self.refresh:
            return refused
        else:
            self.refresh.discard(form["refresh_token"])  # each one works once
        access, refresh = secrets.token_hex(8), secrets.token_hex(8)
        self.access = {access}
        self.refresh.add(refresh)
        return httpx.Response(200, json={"access_token": access, "refresh_token": refresh, "expires_in": 3600, "token_type": "bearer"})

    def _sound(self, request: httpx.Request) -> httpx.Response:
        wanted, sound = request.headers.get("range"), self.sound
        headers = {"Content-Type": self.sound_type}
        if not wanted:
            return httpx.Response(200, headers=headers, content=sound)
        first, _, last = wanted.removeprefix("bytes=").partition("-")
        first, last = int(first), min(int(last or len(sound) - 1), len(sound) - 1)
        return httpx.Response(206, headers=headers | {"Content-Range": f"bytes {first}-{last}/{len(sound)}"}, content=sound[first:last + 1])

    def _mcp(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization", "").removeprefix("Bearer ") not in self.access:
            return httpx.Response(401, json={"error": "invalid_token"})
        assert "text/event-stream" in request.headers["accept"] and "application/json" in request.headers["accept"]
        body = json.loads(request.content)
        name, arguments = body["params"]["name"], body["params"]["arguments"]
        self.calls.append(name)
        if self.busy:
            self.busy -= 1
            return httpx.Response(429, headers={"Retry-After": "40"})
        try:
            content, failed = getattr(self, f"tool_{name}")(**arguments), False
        except LookupError as exc:
            content, failed = {"error": {"code": str(exc.args[0]), "message": "no"}}, True
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": json.dumps(content)}],
                                                                 "structuredContent": content, "isError": failed}}
        if self.stream:
            text = f": hello\n\nevent: message\ndata: {json.dumps(answer)}\n\n"
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=text)
        return httpx.Response(200, json=answer)

    # --- Tools ---
    def _sorted(self) -> list[dict]:
        return sorted(self.recordings, key=lambda r: -r["start_ms"])

    def _one(self, file_id: str) -> dict:
        if file_id in self.broken:
            raise LookupError("NOT_FOUND")
        return next(r for r in self.recordings if r["id"] == file_id)

    def _need(self, upgraded: bool) -> None:
        if self.upgraded != upgraded:
            raise LookupError("UNSUPPORTED")

    def tool_get_current_user(self) -> dict:
        return {"id": "u1", "workspace_id": "w1", "region": "eu"} if self.upgraded else {"id": "u1", "nickname": "Robin", "email": "robin@nordlicht.example"}

    def tool_list_recordings(self, limit: int = 20, cursor: str = "") -> dict:
        self._need(True)
        start, rows = int(cursor or 0), self._sorted()
        size = min(limit, self.page_size)
        return {"recordings": [{"file_id": r["id"], "name": r["title"], "version_ms": r["version"], "created_at_ms": r["start_ms"],
                                "duration_ms": r["duration_ms"]} for r in rows[start:start + size]],
                "next_cursor": str(start + size) if start + size < len(rows) else None}

    def tool_get_recording(self, file_id: str, include_downloads: bool = False) -> dict:
        self._need(True)
        rec = self._one(file_id)
        kinds = [("TRANSCRIPT", rec["lines"]), ("POLISHED_TRANSCRIPT", rec["polished"]), ("SUMMARY", rec["summary"]), ("MARK_MEMO", rec["marks"])]
        contents = [{"content_id": f"{file_id}|{kind}", "content_type": kind, "availability": "available" if there else "not_ready"} for kind, there in kinds]
        if include_downloads:
            contents.append({"content_id": "a", "content_type": "AUDIO", "availability": "available", "download_available": True,
                             "download_url": f"https://files.plaud.example/{file_id}.mp3?sig=1"})
        return {"metadata": {"file_id": file_id, "name": rec["title"], "created_at_ms": rec["start_ms"], "duration_ms": rec["duration_ms"]},
                "contents": contents}

    def tool_read_content(self, file_id: str, content_id: str, cursor: str = "", limit: int = 0) -> dict:
        self._need(True)
        rec, kind, start = self._one(file_id), content_id.split("|")[1], int(cursor or 0)
        if kind == "SUMMARY":
            size = limit or 4000
            return {"text": rec["summary"][start:start + size], "next_cursor": str(start + size) if start + size < len(rec["summary"]) else None}
        rows = [{"mark_time": at, "content": text} for at, text in rec["marks"]] if kind == "MARK_MEMO" else \
            _utterances(rec["polished"] if kind == "POLISHED_TRANSCRIPT" else rec["lines"])
        size = limit or 50
        return {"items": rows[start:start + size], "next_cursor": str(start + size) if start + size < len(rows) else None}

    def tool_list_files(self, page: int = 1, page_size: int = 20) -> dict:
        self._need(False)
        rows = self._sorted()[(page - 1) * page_size:page * page_size]
        iso = [datetime.fromtimestamp(r["start_ms"] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") for r in rows]
        return {"data": [{"id": r["id"], "name": r["title"], "created_at": at, "start_at": at, "duration": r["duration_ms"], "serial_number": "x"}
                         for r, at in zip(rows, iso)]}

    def tool_get_file(self, file_id: str) -> dict:
        self._need(False)
        rec = self._one(file_id)
        sources = [{"data_type": kind} for kind, there in (("transaction", rec["lines"]), ("transaction_polish", rec["polished"]), ("mark_memo", rec["marks"])) if there]
        return {"id": file_id, "name": rec["title"], "duration": rec["duration_ms"], "source_list": sources,
                "note_list": [{"data_type": "auto_sum_note"}] if rec["summary"] else [], "presigned_url": f"https://files.plaud.example/{file_id}.mp3"}

    def tool_get_transcript(self, file_id: str, block: str, cursor: str = "", limit: int = 0) -> dict:
        self._need(False)
        data = self._read_block(file_id, {"transaction": "TRANSCRIPT", "transaction_polish": "POLISHED_TRANSCRIPT", "mark_memo": "MARK_MEMO"}[block], cursor, limit)
        return {("marks" if block == "mark_memo" else "segments"): data["items"], "next_cursor": data["next_cursor"]}

    def tool_get_note(self, file_id: str, note_index: int, cursor: str = "", limit: int = 0) -> dict:
        self._need(False)
        return self._read_block(file_id, "SUMMARY", cursor, limit)

    def _read_block(self, file_id: str, kind: str, cursor: str, limit: int) -> dict:
        self.upgraded = True
        try:
            return self.tool_read_content(file_id, f"{file_id}|{kind}", cursor, limit)
        finally:
            self.upgraded = False
