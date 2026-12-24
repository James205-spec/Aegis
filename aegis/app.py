"""FastAPI-Anwendung: Zusammenbau, Sicherheits-Header, Hintergrunddienste."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from . import schedules
from . import servertext
from .agent.skills import seed_skills
from .bodylimit import BodyLimit
from .config import Config
from .team.service import team
from .core import Core
from .db import now
from .rag.store import KnowledgeStore
from .social import wellbeing as social_wellbeing
from .social import autosync as social_autosync
from .mail import abruf as mail_abruf
from .zugriff import service as zugriff_service
from .osint import sanctions as osint_sanctions
from .osint import service as osint_service
from .radar.service import RadarService
from .finetune import FinetuneService
from .jsonsafe import SafeJSONResponse
from .localai import ordner
from .localai.research import research
from .localai.service import local_ai
from .routers import (admin, assistant, auth, chat, drops, finetune, keys, knowledge, localai, mail, migration, osint,
                      push, radar, social, team as team_router, projects as projects_router,
                      navigation as navigation_router, overview as overview_router,
                      server_update, sync, todos, users, voice)
from .routers import suchqualitaet as suchqualitaet_router
from .routers import zugriff as zugriff_router
from .routers import ueberschreibung as ueberschreibung_router
from .routers import terminal as terminal_router
from .routers import tresor as tresor_router
from .routers import trading as trading_router
from .routers import verkehrskameras as verkehrskameras_router
from .routers import widget as widget_router
from .routers import evaluation as evaluation_router
from .routers import sicherung as sicherung_router
from .routers import zustand as zustand_router
from .routers import einrichtung as einrichtung_router
from .routers import netz as netz_router
from .netz import merken as netz_merken
from .routers import weihnachten as weihnachten_router
from .routers import plaud as plaud_router
from .weihnachten import gruesse as weihnachten_gruesse
from .plaud import abruf as plaud_abruf
from .plaud import client as plaud_client
from .terminal import sessions as terminal_sessions
from .security import hash_password, validate_email, validate_password
from . import geraete_update, selfupdate, sicherung
from .telegram import TelegramBot
from .stimme_lokal import local_voice

log = logging.getLogger("aegis")
WEB_DIR = Path(__file__).parent / "web"
# Nicht in den Offline-Speicher: Seite und Manifest (eigene Einträge), die Service-Worker-Vorlage
# sowie App-Symbole und Bildschirmfotos für den Installationsdialog (braucht nur das System beim Installieren).
_NOT_PRECACHED = {"index.html", "sw.js", "manifest.webmanifest"}
_SHARE_LIMIT = 2 * 1024 * 1024
LOOPBACK = {"127.0.0.1", "::1"}
DESKTOP_COOKIE = "aegis_desktop"
DESKTOP_HEADER = "x-aegis-desktop"
DESKTOP_HOSTS = {"127.0.0.1", "localhost"}

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'self'"
)


def _bootstrap_admin(core: Core) -> None:
    """Optional: Administrator-Konto aus Umgebungsvariablen anlegen (z. B. für Docker)."""
    email = os.environ.get("AEGIS_ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("AEGIS_ADMIN_PASSWORD", "")
    if not email or not password or core.db.val("SELECT count(*) FROM users") != 0:
        return
    if not validate_email(email) or validate_password(password):
        log.warning("AEGIS_ADMIN_EMAIL/AEGIS_ADMIN_PASSWORD sind ungültig – bitte Ersteinrichtung im Browser nutzen.")
        return
    core.db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
              (email, os.environ.get("AEGIS_ADMIN_NAME", "Administrator"), hash_password(password), "admin", now()))
    log.info("Administrator-Konto %s angelegt.", email)


_assets_cache: dict = {}


def web_assets() -> tuple[str, list[str]]:
    """Version der Oberfläche (Hash über alle Dateien) und die Adressen für den Offline-Speicher der App.

    Ändert sich auch nur eine Datei, ändert sich die Version – der Service Worker lädt dann alles neu
    und die App bietet „Neue Version verfügbar“ an.
    """
    files = sorted(p for p in WEB_DIR.rglob("*") if p.is_file())
    signature = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files)
    if _assets_cache.get("signature") != signature:
        digest = hashlib.sha256()
        precache = ["/", "/manifest.webmanifest"]
        for path in files:
            rel = path.relative_to(WEB_DIR).as_posix()
            digest.update(rel.encode() + b"\0" + path.read_bytes())
            if rel not in _NOT_PRECACHED and not rel.startswith(("img/icons/", "img/screens/")):
                precache.append(f"/static/{rel}")
        _assets_cache.update(signature=signature, result=(digest.hexdigest()[:12], precache))
    return _assets_cache["result"]


def _add_compression(app: FastAPI) -> None:
    """Antworten komprimieren (2026-12-01, App-Gefühl): Listen und Seiten-Daten vom Pi kommen über WLAN/Tailscale
    deutlich schneller an. Gestreamte Antworten (Chat live, Modell-Download) bleiben unkomprimiert, sonst kämen sie
    gebündelt statt Stück für Stück. Ältere Starlette-Fassungen können Streams nicht ausnehmen – dort ohne Kompression."""
    try:
        from starlette.middleware import gzip
    except ImportError:  # pragma: no cover
        return
    excluded = getattr(gzip, "DEFAULT_EXCLUDED_CONTENT_TYPES", None)
    if excluded is None:
        return
    app.add_middleware(gzip.GZipMiddleware, minimum_size=1400, compresslevel=5,
                       exclude_content_types=tuple(excluded) + ("application/x-ndjson", "application/pdf", "application/octet-stream"))


def service_worker_source() -> str:
    version, precache = web_assets()
    source = (WEB_DIR / "sw.js").read_text(encoding="utf-8")
    return source.replace("'__AEGIS_VERSION__'", json.dumps(version)).replace("__AEGIS_PRECACHE__", json.dumps(precache))


def desktop_request_allowed(request: Request, token: str) -> bool:
    """Mac-App: Nur die App selbst darf Ægis ansprechen.

    Sie setzt bei jedem Start einen neuen Zugangsschlüssel als Cookie in ihrem Fenster. Anfragen ohne
    diesen Schlüssel (andere Programme, Webseiten im Browser) und Anfragen mit fremdem Hostnamen
    (DNS-Rebinding) werden abgewiesen.
    """
    host = (request.headers.get("host") or "").rsplit(":", 1)[0]
    if host not in DESKTOP_HOSTS:
        return False
    given = request.cookies.get(DESKTOP_COOKIE) or request.headers.get(DESKTOP_HEADER) or ""
    return hmac.compare_digest(given.encode(), token.encode())


def same_origin(request: Request, origin: str) -> bool:
    """Stammt eine schreibende Anfrage von Ægis selbst? Hinter einem Proxy auf demselben Rechner
    (Caddy, Tailscale) zählt auch der weitergereichte Host – nur dort, wo ihn niemand von außen setzen kann."""
    netloc = urlparse(origin).netloc
    if netloc == request.headers.get("host"):
        return True
    forwarded = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    return bool(forwarded) and netloc == forwarded and request.client is not None and request.client.host in LOOPBACK


async def _ueberschreibung_loop(core: Core) -> None:
    from . import ueberschreibung

    while True:
        try:
            await asyncio.to_thread(ueberschreibung.tick, core)
        except Exception:  # noqa: BLE001
            log.exception("Sicherheits-Überschreibung")
        await asyncio.sleep(5)


async def _reminder_loop(core: Core) -> None:
    last_osint = 0.0
    while True:
        if now() - last_osint > 3600:  # stündlich: abgelaufene Recherchen löschen, Sanktionslisten aktuell halten
            last_osint = now()
            try:
                osint_service.purge_expired(core)
                if core.get_bool("osint_enabled"):
                    await osint_sanctions.refresh_if_stale(core)
            except Exception:  # noqa: BLE001
                log.exception("OSINT-Wartung")
        try:
            if core.sync.is_client():
                # Mit dem Pi gekoppelt: Erinnerungen und geplante Aufträge führt nur der Pi aus, sonst kämen sie doppelt
                await asyncio.sleep(20)
                continue
            due = core.db.q("SELECT * FROM reminders WHERE sent = 0 AND due_at <= ?", (now(),))
            for reminder in due:
                core.db.x("UPDATE reminders SET sent = 1 WHERE id = ?", (reminder["id"],))
                core.notify(reminder["user_id"], f"⏰ Erinnerung: {reminder['text']}")
            schedules.run_due(core)
            social_wellbeing.run_due(core)
        except Exception:  # noqa: BLE001
            log.exception("Erinnerungs- und Auftragsdienst")
        try:
            # Automatisches Update (Pi): Das Update meldet „aktualisiert“ erst, wenn der neue Dienst stabil läuft –
            # dann einmal den Administratoren Bescheid geben
            selfupdate.announce(core)
        except Exception:  # noqa: BLE001
            log.exception("Meldung zum automatischen Update")
        await asyncio.sleep(20)


class InFlightMiddleware:
    """Merkt sich, seit wann HTTP-Anfragen laufen (inklusive gestreamter Antworten), damit ein automatisches Update
    keine Antwort oder Übertragung durch einen Neustart abbricht (aegis/selfupdate.py)."""

    # Long-Polls der Geräte (Mac und PC warten dort bis zu 25 s auf Aufträge) sind keine Übertragung – sonst gälte der
    # Pi immer als beschäftigt, solange ein Gerät läuft, und das Update wartete jedes Mal sechs Stunden (0.49.1)
    _IGNORE = ("/api/health", "/api/server-update/beschaeftigt", "/api/lokal/knoten/poll")
    # Ein offenes Terminal-Fenster liest seine Ausgabe dauerhaft mit – das ist keine Übertragung, die ein Update aufhält
    _IGNORE_SUFFIX = ("/ausgabe",)

    def __init__(self, app, registry: dict):
        self.app = app
        self.registry = registry

    async def __call__(self, scope, receive, send):
        path = scope.get("path") or ""
        if scope["type"] != "http" or path in self._IGNORE or (path.startswith("/api/terminal/")
                                                               and path.endswith(self._IGNORE_SUFFIX)):
            await self.app(scope, receive, send)
            return
        key = object()
        self.registry[key] = time.monotonic()
        try:
            await self.app(scope, receive, send)
        finally:
            self.registry.pop(key, None)


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()
    core = Core(config)
    core.kb = KnowledgeStore(core)
    core.telegram = TelegramBot(core)
    core.radar = RadarService(core)
    core.radar.seed()
    core.finetune = FinetuneService(core)
    if core.sync.enabled():
        core.sync.enable()  # Trigger auch für Tabellen neuerer Versionen anlegen
    seed_skills(core)
    _bootstrap_admin(core)
    team(core).seed()  # KI-Team: Rechercheagentin Vera (einmal)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.getLogger().addHandler(core.errors)  # the last errors for the health page (aegis/zustand.py)
        if config.background:
            if not core.sync.is_client():  # gekoppelter Mac: Der Bot läuft auf dem Pi
                await core.telegram.start()
            core.loops.start("erinnerungen", lambda: _reminder_loop(core), idle=300)
            core.loops.start("abgleich", lambda: core.sync.loop(), idle=1800)
            core.loops.start("radar", lambda: core.radar.loop(), idle=900)  # KI-Radar: Quellen im Takt prüfen
            core.loops.start("abendbericht", lambda: core.radar.evening_loop(), idle=1800)  # AI radar: the PDF in the evening
            core.loops.start("feintuning", lambda: core.finetune.loop(), idle=7200)  # Feintuning: Aufträge übernehmen
            # WhatsApp: neue Nachrichten aus „WhatsApp für Mac“, iPhone-Backup oder Eingangsordner – nur auf dem
            # Rechner, auf dem die Quelle eingerichtet wurde (auch auf einem mit dem Pi gekoppelten Mac)
            core.loops.start("whatsapp", lambda: social_autosync.loop(core), idle=7200)
            # E-Mails: Apple Mail, Thunderbird, Outlook oder Eingangsordner – nur auf dem Rechner der Quelle
            core.loops.start("mails", lambda: mail_abruf.loop(core), idle=7200)
            # Desktop-Zugriff: erlaubte Anfragen auf diesem Mac/PC ausführen; auf dem Pi Telegram-Knöpfe und Ablauf
            core.loops.start("zugriff", lambda: zugriff_service.loop(core), idle=900)
            # Sicherheits-Überschreibung: abgelaufen → beenden und melden, auch wenn gerade niemand etwas fragt
            core.loops.start("ueberschreibung", lambda: _ueberschreibung_loop(core), idle=600)
            # Lokale KI: Ein mit dem Pi gekoppelter Mac rechnet für iPhone und Telegram mit (aegis/localai/relay.py)
            core.loops.start("mitrechnen", lambda: local_ai(core).worker.loop(), idle=7200)
            # Lokale KI: gewähltes Modell nach dem Start vorladen – die erste Frage kommt ohne Ladezeit
            core.loops.start("vorladen", lambda: local_ai(core).warm_loop(), idle=1800)
            core.loops.start("modelle", lambda: local_ai(core).angleich.loop(), idle=14400)  # Modelle auf allen Geräten gleich
            # Modellordner: neue .gguf-Dateien im Eingang werden zu Ollama-Modellen (aegis/localai/ordner.py)
            core.loops.start("modellordner", lambda: ordner.folder(local_ai(core)).loop(), idle=7200)
            # Tiefenrecherche mit dem lokalen Modell: Warteschlange abarbeiten, unterbrochene fortsetzen
            core.loops.start("tiefenrecherche", lambda: research(core).loop(), idle=14400)
            # KI-Team: Aufträge, Beobachtungen und Tagesroutinen – sobald der Rechner an ist
            core.loops.start("team", lambda: team(core).loop(), idle=14400)
            # Mac und PC: freigegebene Versionen beim Pi abholen und sich selbst bauen (aegis/geraete_update.py)
            core.loops.start("updates", lambda: geraete_update.loop(core, app.state), idle=14400)
            # Encrypted backups to an external disk, with a weekly restore test (aegis/sicherung.py)
            core.loops.start("sicherung", lambda: sicherung.backups(core).loop(), idle=21600)
            # Knowledge graph: read finished conversations and remember people, places, topics (aegis/netz/merken.py)
            core.loops.start("wissensnetz", lambda: netz_merken.loop(core), idle=3600)
            # Christmas: greetings for the Telegram bot, now or at their time (aegis/weihnachten/gruesse.py)
            core.loops.start("gruesse", lambda: weihnachten_gruesse.loop(core), idle=600)
            # Plaud: new recordings, on the device that holds the sign-in (aegis/plaud/abruf.py)
            core.loops.start("aufnahmen", lambda: plaud_abruf.loop(core), idle=7200)
            # Trading-Sniper (aegis/trading): nur auf dem Server, nur wenn auf der Trading-Seite gestartet
            from .trading.engine import service as trading_service

            core.loops.start("trading", lambda: trading_service(core).loop(), idle=1800)
            # Nach einem Neustart unterbrochene Indexierungen fortsetzen
            for kb in core.db.q("SELECT id FROM knowledge_bases"):
                for doc in core.kb.documents(kb["id"]):
                    if doc["status"] in ("wartet", "verarbeitet"):
                        core.kb.schedule(kb["id"], doc["id"])
        yield
        core.loops.cancel()
        logging.getLogger().removeHandler(core.errors)
        await core.telegram.stop()
        await local_voice(core).close()
        terminal_sessions.close_all(core)
        core.close()

    app = FastAPI(title="Ægis", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None, default_response_class=SafeJSONResponse)
    app.state.core = core
    app.state.attachments = {}
    app.state.busy_conversations = set()
    app.state.running = {}
    app.state.live_runs = {}  # laufende Chat-Antworten zum Wiederanschließen (aegis/agent/live.py)
    # Telegram-Antworten erscheinen im Web-Chat wie laufende Chat-Antworten (aegis/telegram.py, aegis/anfragen.py)
    core.chat_live = (app.state.busy_conversations, app.state.live_runs)
    core.chat_running = app.state.running  # Telegram-Antworten lassen sich im Web-Chat mit „Stopp“ anhalten
    app.state.running_schedules = set()
    app.state.tasks = set()
    app.state.requests_in_flight = {}
    app.add_middleware(InFlightMiddleware, registry=app.state.requests_in_flight)
    app.add_middleware(BodyLimit, core=core)
    _add_compression(app)

    @app.exception_handler(StarletteHTTPException)
    async def translated_http_error(request: Request, exc: StarletteHTTPException):
        # Error messages are written in German; the user's language comes from the request (aegis/servertext.py)
        if isinstance(exc.detail, str):
            exc.detail = servertext.translate(exc.detail, servertext.language_of(request.headers))
        return await http_exception_handler(request, exc)

    @app.middleware("http")
    async def security(request: Request, call_next):
        language = servertext.LANG.set(servertext.language_of(request.headers))
        try:
            return await _secured(request, call_next)
        finally:
            servertext.LANG.reset(language)

    async def _secured(request: Request, call_next):
        # Schutz vor CSRF: Schreibende Anfragen müssen vom eigenen Ursprung stammen.
        # Ausnahme „/teilen“: ändert nichts, sondern übernimmt nur geteilten Text ins Eingabefeld.
        # Ausnahme „/api/team/live/…“: der Testserver eines Projekts (signierte Adresse, ohne Anmeldung, im abgeschotteten
        # Rahmen mit Ursprung „null“) – dort kommt nichts an Ægis heran, Formulare der getesteten App sollen gehen.
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path != "/teilen" \
                and not request.url.path.startswith("/api/team/live/"):
            origin = request.headers.get("origin")
            if origin and not same_origin(request, origin):
                detail = servertext.translate("Anfrage von fremdem Ursprung abgelehnt.")
                return JSONResponse({"detail": detail}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        if not request.url.path.endswith("/file"):
            response.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/static/"):
            # Immer kurz beim Server nachfragen (304, wenn unverändert) – so kommen Updates sofort an
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    if config.desktop_token:
        desktop_token = config.desktop_token
        start_codes: dict[str, float] = {}
        app.state.last_request = time.monotonic()

        def new_desktop_code() -> str:
            """Einmal-Code für das Fenster der Windows-App (2 Minuten gültig): tauscht ihn gegen das Cookie ein –
            so steht der Zugangsschlüssel selbst nie in einer Adresse."""
            for code, until in list(start_codes.items()):
                if until < time.monotonic():
                    start_codes.pop(code, None)
            code = secrets.token_urlsafe(24)
            start_codes[code] = time.monotonic() + 120
            return code

        app.state.new_desktop_code = new_desktop_code

        # Als letzte Middleware registriert, läuft sie zuerst – vor allem anderen
        @app.middleware("http")
        async def desktop_guard(request: Request, call_next):
            if request.url.path == "/desktop/start":
                host = (request.headers.get("host") or "").rsplit(":", 1)[0]
                until = start_codes.pop(request.query_params.get("code") or "", 0.0)  # nur einmal verwendbar
                if host in DESKTOP_HOSTS and until > time.monotonic():
                    response = RedirectResponse("/", status_code=303)
                    response.set_cookie(DESKTOP_COOKIE, desktop_token, httponly=True, samesite="strict", path="/")
                    return response
                return Response("Dieser Startlink ist abgelaufen. Bitte Ægis neu öffnen.", status_code=403,
                                media_type="text/plain; charset=utf-8")
            # „run“ aus der Shell des Terminals (curl, ohne Fenster-Cookie): weist sich mit dem Schlüssel der Sitzung aus
            terminal_run = request.url.path == "/api/terminal/run" and \
                terminal_sessions.by_token(core, request.headers.get("x-aegis-terminal") or "") is not None
            # Back from Plaud's sign-in page in the normal browser: only with the one-time state of a sign-in that is under way
            plaud_back = request.method == "GET" and request.url.path == plaud_client.CALLBACK \
                and (request.headers.get("host") or "").rsplit(":", 1)[0] in DESKTOP_HOSTS \
                and plaud_client.waiting(request.query_params.get("state") or "") is not None
            if not terminal_run and not plaud_back and not desktop_request_allowed(request, desktop_token):
                return Response("Ægis läuft als App auf diesem Rechner und ist nur aus der App heraus erreichbar.",
                                status_code=403, media_type="text/plain; charset=utf-8")
            app.state.last_request = time.monotonic()
            return await call_next(request)

    for module in (auth, users, admin, keys, suchqualitaet_router, knowledge, chat, todos, assistant, osint, social, mail, radar, finetune, drops, migration, sync, push,
                   team_router, projects_router, navigation_router, overview_router,
                   voice, localai, server_update, zugriff_router, ueberschreibung_router, terminal_router, tresor_router,
                   trading_router, verkehrskameras_router, widget_router, evaluation_router,
                   sicherung_router, zustand_router, einrichtung_router, netz_router, weihnachten_router, plaud_router):
        app.include_router(module.router)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(WEB_DIR / "img" / "aegis-orb.svg", media_type="image/svg+xml")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    # --- Ægis als App (PWA) ------------------------------------------------------------
    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(WEB_DIR / "manifest.webmanifest", media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        # Bei jedem Abruf neu gebaut, damit eine geänderte Oberfläche sofort eine neue Version ergibt
        return Response(service_worker_source(), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.post("/teilen", include_in_schema=False)
    async def share_target(request: Request):
        """Ziel für „Teilen“ aus anderen Apps. Normalerweise fängt der Service Worker das ab (dann auch mit
        Dateien); ohne ihn wird hier nur der Text übernommen – nichts wird gespeichert oder gesendet."""
        parts: list[str] = []
        if int(request.headers.get("content-length") or 0) <= _SHARE_LIMIT:
            try:
                form = await request.form(max_files=20, max_fields=20)
                for name in ("title", "text", "url"):
                    value = form.get(name)
                    if isinstance(value, str) and value.strip() and value.strip() not in parts:
                        parts.append(value.strip()[:4000])
                await form.close()
            except Exception:  # noqa: BLE001 – unlesbares Formular: einfach ohne Text weiter
                parts = []
        target = "/#/chat" + (f"?{urlencode({'text': chr(10).join(parts)})}" if parts else "")
        return RedirectResponse(target, status_code=303)

    return app
