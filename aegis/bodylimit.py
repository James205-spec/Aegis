"""Limits how much somebody can send who is not logged in.

FastAPI reads the whole body of a request before it looks at who sent it, JSON into memory and uploads into temporary
files. Without a limit, anyone who can reach the server could fill both. So everything above ``SMALL`` needs a valid
login, a paired device or a running transfer – checked at the moment the limit is passed, not for every small request.
The size counts as it arrives; a missing or wrong ``Content-Length`` does not help.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import servertext

if TYPE_CHECKING:
    from .core import Core

SMALL = 1024 * 1024
SHARED = 2 * 1024 * 1024         # „Teilen“ from other apps: only the text is used
ENVELOPE = 8 * 1024 * 1024       # start of a transfer (aegis/migration.py)
JSON = 100 * 1024 * 1024         # even with a login: JSON is held in memory
PROJECT_APP = 64 * 1024 * 1024   # requests to the test server of a project
DEVICES = ("/api/sync/", "/api/lokal/knoten/")
NO_LOGIN = ("/api/auth/", "/api/lokal/scanner/", "/api/sync/pair", "/befinden/ort/")


def limit(core: "Core", request: Request) -> int | None:
    """How many bytes may this request send? None: the endpoint itself decides. Runs in a thread (database)."""
    from .deps import optional_user
    from .sync import SyncError

    path = request.url.path
    if path == "/teilen":
        return SHARED
    if path.startswith("/api/migration/import"):  # protected by the transfer code; files go straight to disk, piece by piece
        return None if "/files/" in path else ENVELOPE
    if path.startswith(NO_LOGIN):
        return SMALL
    if path.startswith("/api/team/live/"):
        from .team import live

        project, expires, signature = (path.split("/") + ["", "", ""])[4:7]
        return PROJECT_APP if expires.isdigit() and live.check(core, project, int(expires), signature) else SMALL
    if path.startswith(DEVICES) and request.headers.get("authorization"):
        try:
            core.sync.device_for(request.headers["authorization"], request.client.host if request.client else "")
        except SyncError:
            return SMALL
        return None
    if optional_user(request, core) is None:
        return SMALL
    return JSON if "json" in request.headers.get("content-type", "") else None


class BodyLimit:
    """ASGI middleware."""

    def __init__(self, app, core: "Core"):
        self.app, self.core = app, core

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        seen, allowed, asked = 0, SMALL, False

        async def fits(size: int) -> bool:
            nonlocal allowed, asked
            if size > SMALL and not asked:
                asked, allowed = True, await run_in_threadpool(limit, self.core, request)
            return allowed is None or size <= allowed

        declared = request.headers.get("content-length", "")
        if declared.isdigit() and not await fits(int(declared)):
            with servertext.using(servertext.language_of(request.headers)):
                response = JSONResponse({"detail": servertext.translate(self._message(allowed))}, status_code=413,
                                        headers={"Connection": "close"})
            await response(scope, receive, send)
            return

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body") or b"")
                if not await fits(seen):
                    raise HTTPException(413, self._message(allowed))
            return message

        await self.app(scope, counted, send)

    @staticmethod
    def _message(allowed: int | None) -> str:
        return "Zu groß – so viel nimmt Ægis nur nach der Anmeldung an." if allowed == SMALL else "Die Anfrage ist zu groß."
