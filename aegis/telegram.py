"""Telegram-Anbindung über die Bot-API (Long Polling, kein öffentlicher Webhook nötig).

Jede Telegram-Nachricht läuft durch denselben Agenten wie der Web-Chat – mit den
Rechten des verknüpften Ægis-Kontos. Dadurch kann Ægis in Telegram dasselbe wie
in der Oberfläche: Wissenssuche mit Quellenlinks, Aufgaben, Dateien, Skills.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time

import httpx

from . import schedules as schedule_service
from . import servertext, sprache
from . import todos as todo_service
from . import voice
from .agent.control import keep_upload
from .agent.runner import create_conversation, run_agent, sources_block
from .osint import dossier as osint_dossier
from .core import Core
from .llm import local_mode as llm_local_mode
from .db import now
from .rag import belege
from .rag.archive import is_zip
from .osint import metadata as osint_metadata
from .osint import service as osint_service
from .social import service as social_service
from .social import store as social_store
from .rag.extract import SUPPORTED_EXT, ExtractionError, extension, mime_for

log = logging.getLogger("aegis.telegram")

API = "https://api.telegram.org"
MAX_MESSAGE = 4000
MAX_FILE_BYTES = 20 * 1024 * 1024
VOICE_REPLY_CHARS = 1500  # längere Antworten liest Ægis gekürzt vor, der volle Text steht darüber

# Sicherheitscode zum Verknüpfen (Profil → Telegram verbinden): 8 Zeichen, 15 Minuten gültig, 5 Fehlversuche je 15 Minuten
LINK_CODE = re.compile(r"[A-Z0-9]{8}")
LINK_ATTEMPTS = 5
LINK_WINDOW = 15 * 60

STOP_COMMANDS = ("/stopp", "/stop", "/abbrechen", "/abbruch", "/halt")
STOP_WORDS = re.compile(r"^\s*(?:stopp?|halt|abbrechen|abbruch|hör auf|hoer auf|aufhören|aufhoeren|cancel)\s*[.!]*\s*$",
                        re.I)

HELP = (
    "Ich bin Ægis, Ihr KI-Agent. Schreiben Sie mir einfach, was Sie brauchen – ich kann hier dasselbe wie in "
    "der Weboberfläche: Firmenwissen mit Quellen durchsuchen, im Web recherchieren, Aufgaben verwalten, Texte, "
    "Dateien und Diagramme erstellen und Aufträge für später einplanen.\n\n"
    "Befehle:\n"
    "/neu – neues Gespräch beginnen\n"
    "/todos – meine offenen Aufgaben\n"
    "/auftraege – meine geplanten Aufträge\n"
    "/gedaechtnis – was ich mir über Sie gemerkt habe\n"
    "/wissen – Wissensdatenbanken anzeigen (/wissen Name: Personen und von Ægis erstellte Dokumente)\n"
    "/suche Begriff – Firmenwissen durchsuchen und Fundstellen mit Link anzeigen; „/suche \"genauer Wortlaut\"“ "
    "sucht genau diese Wortfolge\n"
    "/recherche Ziel – OSINT-Recherche zu Domain, IP, Firma oder Sanktionsprüfung (ohne Ziel: letzte Recherchen)\n"
    "/akten – meine Recherche-Akten\n"
    "/akte Titel – Akte öffnen (oder anlegen): Fragen und neue Recherchen beziehen sich dann auf sie; Fotos, Videos "
    "und Dateien, die Sie danach senden, legt Ægis in der Akte ab\n"
    "/whatsapp – Kontakt-Bilanz: bei wem Sie sich mal wieder melden sollten; mit einem WhatsApp-Export (ZIP oder TXT) "
    "als Datei und „/whatsapp“ als Bildunterschrift importiert Ægis den Chat (optional „/whatsapp familie“)\n"
    "/whatsapp ich – Ihr Kommunikationsprofil und Schreibstil\n"
    "/whatsapp abgleich – neue Nachrichten aus „WhatsApp für Mac“, iPhone-Backup oder Eingangsordner holen und den Stand zeigen\n"
    "/kontakt Name – Gespräch über eine Person aus Ihren WhatsApp-Chats; Entwürfe in Ihrem Stil auf Zuruf "
    "(„Schreib Mama, dass ich Sonntag komme“) – gesendet wird nur, was Sie selbst in WhatsApp abschicken\n"
    "/aufnahmen – Gespräche vom Plaud-Rekorder\n"
    "/mails – E-Mails vom Mac oder PC: offene Rechnungen und Aufgaben; „/mails abrufen“ holt neue Mails, "
    "„/mails rechnungen“, „/mails aufgaben“, „/mails suche Begriff“, „/mails entwurf Begriff – was rein soll“, "
    "„/mails entwuerfe“\n"
    "/radar – KI-Radar: neue Modelle und wichtige Ankündigungen; „/radar alle“, „/radar quellen“, „/radar folgen Adresse“, „/radar benachrichtigung aus|dauernd|abend|beides“, „/radar bericht“ (Abend-PDF sofort), „/radar uhrzeit 21:00“, „/radar vergleich Modell“\n"
    "/team – dein KI-Team: wer gerade woran arbeitet, was im Blick ist, neueste Akten\n"
    "/ueberschreibung – ob die Sicherheitsregeln gerade aufgehoben sind; „/ueberschreibung beenden“ stellt sie sofort "
    "wieder her\n"
    "/zugriff – Desktop-Zugriff; „/ablauf Name“ wiederholt einen Ablauf, „/live“ zeigt die Live-Sitzung\n"
    "/gut, /schlecht bessere Antwort – meine letzte Antwort bewerten (wird Trainingsbeispiel)\n"
    "/status – alles, was gerade läuft: Training in Prozent, Recherchen, Aufträge, Downloads (/status training)\n"
    "/ueberall Begriff – Überall-Suche: Chats, Akten, Projekte, Aufgaben, Kontakte und Firmenwissen auf einmal\n"
    "/startseite – deine Startseite in Ægis (Widgets); „/startseite vorlage kommandozentrale“ setzt eine Vorlage\n"
    "/widget – dein iPhone-Widget als Bild\n"
    "/kosten – Verbrauch & Kosten der KI in diesem Monat (nur Admins); „/budget 25“ setzt ein Monatsbudget, "
    "„/budget 25 lokal“ wechselt bei 100 % in den Lokal-Modus\n"
    "Aufträge an KI-Mitarbeiter einfach schreiben oder sprechen, z. B. „Vera, finde Person Max Muster wegen "
    "Pachtvertrag, du hast vier Stunden“ oder „Prüf die Firma Nordwind AG und behalte sie im Blick“. Mit dem "
    "Namen am Anfang („Vera, …“) sprichst du direkt mit einem Mitarbeiter.\n"
    "/stopp – alles anhalten, was ich gerade für dich tue: die laufende Antwort, Aufträge des KI-Teams (samt "
    "Teilaufträgen), Tiefenrecherchen, Live-Sitzungen; „/stopp Vera“ nur ihre Aufträge. Ein einfaches „Stopp“ "
    "während einer Antwort hält diese an.\n"
    "/trennen – Telegram-Verknüpfung lösen\n"
    "/hilfe – diese Übersicht\n\n"
    "Sprachnachrichten verstehe ich auch – und antworte dann zusätzlich per Sprache. Audiodateien, Videos und "
    "Videonachrichten höre ich ab und kann sie zusammenfassen.\n\n"
    "Dateien (PDF, Word, Bilder …) können Sie mir mit einer Frage als Bildunterschrift schicken. "
    "Administratoren laden mit der Bildunterschrift „/wissen Name der Datenbank“ Dokumente direkt ins Firmenwissen – "
    "auch .txt und ZIP-Archive."
)


def markdown_to_html(text: str) -> str:
    """Wandelt das Markdown der Antworten in das von Telegram unterstützte HTML um."""
    blocks: list[str] = []

    def stash(match: re.Match) -> str:
        blocks.append(f"<pre>{html.escape(match.group(2))}</pre>")
        return f"\x00{len(blocks) - 1}\x00"

    text = re.sub(r"```(\w*)\n?(.*?)```", stash, text, flags=re.DOTALL)
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"(?m)^#{1,6}\s+(.+)$", r"<b>\1</b>", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![*\w])\*([^*\n]+)\*(?![*\w])", r"<i>\1</i>", text)
    text = re.sub(r"(?m)^(\s*)[-*]\s+", r"\1• ", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: blocks[int(m.group(1))], text)


def split_message(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text.strip():
        parts.append(text)
    return parts


class TelegramError(Exception):
    pass


class TelegramBot:
    def __init__(self, core: Core):
        self.core = core
        self.running = False
        self.username = ""
        self.error = ""
        self._token = ""
        self._task: asyncio.Task | None = None
        self._jobs: set[asyncio.Task] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._link_failures: dict[str, list[float]] = {}
        self._answers: dict[str, set[asyncio.Task]] = {}  # laufende Antworten je Chat – für /stopp
        self._app_languages: dict[str, str] = {}  # language of the Telegram app per chat (for "automatic")

    # --- Language (nightly list L4d) ---------------------------------------
    def language(self, chat_id: str | int) -> str:
        """The account's language; with "automatic" the language of the Telegram app, else German."""
        user = self.core.db.one("SELECT id FROM users WHERE telegram_chat_id = ? AND active = 1", (str(chat_id),))
        code = sprache.get(self.core, user) if user else sprache.AUTO
        return code or self._app_languages.get(str(chat_id)) or sprache.SOURCE

    def say(self, chat_id: str | int, text: str) -> str:
        """A text the bot writes itself, in the chat's language (answers of the AI are left as they are)."""
        return servertext.translate_message(text, self.language(chat_id))

    def _remember_language(self, chat_id: str, sender: dict | None) -> None:
        code = str((sender or {}).get("language_code") or "").split("-")[0].lower()
        if chat_id and code:
            self._app_languages[chat_id] = code if code in sprache.LANGUAGES else sprache.SOURCE

    def _buttons(self, params: dict) -> None:
        """Labels of inline buttons in the chat's language (the callback data stays as it is)."""
        markup, chat = params.get("reply_markup"), params.get("chat_id")
        as_text = isinstance(markup, str)
        if as_text and markup.startswith("{"):
            markup = json.loads(markup)
        if not isinstance(markup, dict) or "inline_keyboard" not in markup or not chat:
            return
        lang = self.language(chat)
        markup = {**markup, "inline_keyboard": [
            [{**button, "text": servertext.translate(button.get("text", ""), lang)} for button in row]
            for row in markup["inline_keyboard"]]}
        params["reply_markup"] = json.dumps(markup) if as_text else markup

    # --- Lebenszyklus -----------------------------------------------------
    async def start(self, poll: bool = True) -> None:
        self._loop = asyncio.get_running_loop()
        self.error, self.username, self.running = "", "", False
        self._token = self.core.get("telegram_bot_token")
        if not self.core.get_bool("telegram_enabled") or not self._token:
            return
        try:
            me = await self.api("getMe")
        except TelegramError as exc:
            self.error = str(exc)
            return
        self.username = me.get("username", "")
        self.running = True
        if poll:
            self._task = asyncio.create_task(self._poll())

    async def stop(self) -> None:
        self.running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    async def restart(self, poll: bool = True) -> None:
        await self.stop()
        await self.start(poll)

    def status(self) -> dict:
        return {"enabled": self.core.get_bool("telegram_enabled"), "running": self.running,
                "username": self.username, "error": self.error,
                "linked_users": self.core.db.val("SELECT count(*) FROM users WHERE telegram_chat_id IS NOT NULL")}

    # --- Bot-API ----------------------------------------------------------
    async def api(self, method: str, http_timeout: float = 30.0, files: dict | None = None, **params) -> dict | list:
        url = f"{API}/bot{self._token}/{method}"
        if "reply_markup" in params:
            self._buttons(params)
        try:
            async with httpx.AsyncClient(timeout=http_timeout, transport=self.core.http_transport) as client:
                if files:
                    response = await client.post(url, data=params, files=files)
                else:
                    response = await client.post(url, json=params)
        except httpx.HTTPError as exc:
            raise TelegramError(f"Telegram ist nicht erreichbar ({exc.__class__.__name__}).") from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise TelegramError(f"Unerwartete Antwort von Telegram ({response.status_code}).") from exc
        if not body.get("ok"):
            if response.status_code == 401:
                raise TelegramError("Der Bot-Token wurde von Telegram abgelehnt.")
            raise TelegramError(body.get("description") or f"Telegram-Fehler {response.status_code}")
        return body["result"]

    async def send_text(self, chat_id: str | int, text: str, formatted: bool = True,
                        translate: bool = True) -> int | None:
        """Schickt Text (bei Bedarf in Teilen). Liefert die Kennung der letzten Nachricht (für Antworten darauf)."""
        if translate:
            text = self.say(chat_id, text)
        last = None
        for part in split_message(text):
            result = None
            if formatted:
                try:
                    result = await self.api("sendMessage", chat_id=chat_id, text=markdown_to_html(part),
                                            parse_mode="HTML", disable_web_page_preview=True)
                except TelegramError as exc:
                    if "parse" not in str(exc).lower():
                        raise
            if result is None:
                result = await self.api("sendMessage", chat_id=chat_id, text=part, disable_web_page_preview=True)
            last = result.get("message_id") if isinstance(result, dict) else last
        return last

    async def _kameras(self, chat_id: str | int, user: dict, wish: str) -> None:
        """„/startseite kameras Ort [5 km]“ bzw. „… ganz Ort“: öffentliche Verkehrskameras mit den nächsten Bildern."""
        from . import verkehrskameras

        if not wish:
            picks = ", ".join(p["label"] for p in verkehrskameras.quick_picks(self.core)[:8])
            await self.send_text(chat_id, "Ægis: Wo? Beispiele: /startseite kameras Marienplatz, München 2 km – oder "
                                          "/startseite kameras ganz Freising – oder /startseite kameras gemerkt"
                                          + (f"\nSchnellwahl: {picks}" if picks else ""), False)
            return
        mark = re.match(r"^merk(?:e|en)?\s+(?:nr\.?\s*|kamera\s+)?(\d{1,3})$", wish, re.I)
        if mark:  # „/startseite kameras merke 3“: Kamera 3 der letzten Suche auf die Merkliste
            try:
                cam, items = verkehrskameras.favorite_number(self.core, user, int(mark.group(1)))
            except verkehrskameras.KameraError as exc:
                await self.send_text(chat_id, f"Ægis: {exc}", False)
                return
            await self.send_text(chat_id, f"Ægis: „{cam['title']}“ ist gemerkt ({len(items)} auf der Merkliste).",
                                 False)
            return
        if wish.lower() in ("gemerkt", "merkliste", "favoriten", "lieblinge", "lieblingskameras"):
            items = verkehrskameras.favorites(self.core, user)
            sent = 0
            for cam in items:
                if sent >= 4:
                    break
                if not cam.get("has_image"):
                    continue
                try:
                    data, kind = await verkehrskameras.fav_snapshot(self.core, user, cam["fav"])
                except verkehrskameras.KameraError:
                    continue
                await self.send_document(chat_id, f"{cam['title'][:40]}.{'png' if kind == 'image/png' else 'jpg'}",
                                         data, kind)
                sent += 1
            await self.send_text(chat_id, "Ægis: " + verkehrskameras.favorites_text(items) + "\n\nKamerawand: "
                                 f"{self.core.base_url()}/#/verkehrskameras?ansicht=merkliste", False)
            return
        mode, radius = "umkreis", None
        pick = verkehrskameras.pick_for(self.core, wish)
        if pick:  # „/startseite kameras Großraum München“
            await self._kameras_run(chat_id, user, pick["ort"], pick["modus"], pick["radius_km"])
            return
        whole = re.match(r"^(?:ganz(?:e|es|er)?|stadt|dorf|ort)\s+(.+)$", wish, re.I)
        if whole:
            mode, wish = "ort", whole.group(1).strip()
        km = re.search(r"\s+(\d+(?:[.,]\d+)?)\s*km$", wish, re.I)
        if km:
            radius, wish = km.group(1), wish[:km.start()].strip()
        await self._kameras_run(chat_id, user, wish, mode, radius)

    async def _kameras_run(self, chat_id: str | int, user: dict, wish: str, mode: str, radius) -> None:
        from . import verkehrskameras

        await self.send_text(chat_id, f"Ægis sucht öffentliche Verkehrskameras {'in' if mode == 'ort' else 'um'} "
                                      f"„{wish}“ …", False)
        try:
            result = await verkehrskameras.search(self.core, user, wish, mode, radius)
        except verkehrskameras.KameraError as exc:
            await self.send_text(chat_id, f"Ægis: {exc}", False)
            return
        sent = 0
        for cam in result["cameras"]:
            if sent >= 3:
                break
            if not cam.get("has_image"):
                continue
            try:
                data, kind = await verkehrskameras.snapshot(self.core, user, result["id"], cam["id"])
            except verkehrskameras.KameraError:
                continue
            await self.send_document(chat_id, f"Kamera {cam['n']}.{'png' if kind == 'image/png' else 'jpg'}", data,
                                     kind)
            sent += 1
        await self.send_text(chat_id, "Ægis: " + verkehrskameras.as_text(result) + "\n\nAlle Kameras in 3D und zum "
                             f"Öffnen: {self.core.base_url()}/#/verkehrskameras?suche={result['id']}", False)

    async def send_document(self, chat_id: str | int, name: str, data: bytes, mime: str) -> None:
        if mime in ("image/png", "image/jpeg"):  # Bilder (z. B. Diagramme) direkt sichtbar statt als Anhang
            await self.api("sendPhoto", http_timeout=120, files={"photo": (name, data, mime)}, chat_id=str(chat_id))
            return
        await self.api("sendDocument", http_timeout=120, files={"document": (name, data, mime)}, chat_id=str(chat_id))

    async def deliver(self, user: dict, message: dict, heading: str = "") -> bool:
        """Schickt eine Antwort des Agenten samt Quellenliste und Dateien an das verknüpfte Telegram-Konto."""
        chat_id = user.get("telegram_chat_id")
        if not self.running or not chat_id:
            return False
        reply = (heading + "\n\n" if heading else "") + message["content"]
        sources = message["meta"].get("sources") or []
        if sources:
            reply += "\n\n" + self.say(chat_id, "**Quellen**") + "\n" + sources_block(sources, self.core.base_url())
        if note := belege.as_text(message["meta"].get("citations")):
            reply += "\n\n" + self.say(chat_id, note)
        await self.send_text(chat_id, reply, translate=False)
        for info in message["meta"].get("files") or []:
            row = self.core.db.one("SELECT name, mime, content FROM files WHERE id = ?", (info["id"],))
            if row:
                await self.send_document(chat_id, row["name"], bytes(row["content"]), row["mime"])
        return True

    async def download(self, file_id: str) -> bytes:
        info = await self.api("getFile", file_id=file_id)
        if info.get("file_size", 0) > MAX_FILE_BYTES:
            raise TelegramError("Die Datei ist zu groß (maximal 20 MB über Telegram).")
        url = f"{API}/file/bot{self._token}/{info['file_path']}"
        async with httpx.AsyncClient(timeout=120, transport=self.core.http_transport) as client:
            response = await client.get(url)
        if response.status_code != 200:
            raise TelegramError("Die Datei konnte nicht von Telegram geladen werden.")
        return response.content

    def push(self, user_id: int, text: str) -> None:
        """Benachrichtigung an einen verknüpften Nutzer (ohne auf das Ergebnis zu warten)."""
        if not self.running or self._loop is None:
            return
        user = self.core.user_by_id(user_id)
        if not user or not user.get("telegram_chat_id"):
            return

        async def job() -> None:
            try:
                await self.send_text(user["telegram_chat_id"], "🔔 " + text, formatted=False)
            except TelegramError as exc:
                log.warning("Telegram-Benachrichtigung fehlgeschlagen: %s", exc)

        def spawn() -> None:
            task = self._loop.create_task(job())
            self._jobs.add(task)
            task.add_done_callback(self._jobs.discard)

        self._loop.call_soon_threadsafe(spawn)

    # --- Empfang ----------------------------------------------------------
    async def _poll(self) -> None:
        offset = 0
        while True:
            try:
                updates = await self.api("getUpdates", http_timeout=40, offset=offset, timeout=25,
                                         allowed_updates=["message", "callback_query"])
                self.error = ""
            except asyncio.CancelledError:
                raise
            except TelegramError as exc:
                self.error = str(exc)
                await asyncio.sleep(5)
                continue
            for update in updates:
                offset = max(offset, update["update_id"] + 1)
                task = asyncio.create_task(self._safe_handle(update))
                self._jobs.add(task)
                task.add_done_callback(self._jobs.discard)

    async def _safe_handle(self, update: dict) -> None:
        token = servertext.LANG.set(servertext.SOURCE)  # handle_update sets the chat's language for this update only
        try:
            await self.handle_update(update)
        except Exception:  # noqa: BLE001
            log.exception("Telegram-Update konnte nicht verarbeitet werden")
        finally:
            servertext.LANG.reset(token)

    async def handle_update(self, update: dict) -> None:
        query = update.get("callback_query")
        if query:  # Knöpfe unter einer Nachricht – bisher nur „Erlauben“/„Ablehnen“ beim Desktop-Zugriff
            from .zugriff import service as zugriff

            chat_id = str(((query.get("message") or {}).get("chat") or {}).get("id") or "")
            self._remember_language(chat_id, query.get("from"))
            lock = self._locks.setdefault(chat_id or "callback", asyncio.Lock())
            async with lock:
                await zugriff.telegram_callback(self.core, self, query)
            return
        message = update.get("message")
        if not message or "chat" not in message:
            return
        chat = message["chat"]
        chat_id = str(chat["id"])
        self._remember_language(chat_id, message.get("from"))
        if chat.get("type") != "private":
            await self.send_text(chat_id, "Ægis antwortet aus Datenschutzgründen nur im privaten Chat.", False)
            return
        # /stopp und „Stopp“ während einer Antwort: sofort, nicht hinter der laufenden Antwort anstellen
        stop = self._stop_request(chat_id, message)
        if stop is not None:
            user = self.core.db.one("SELECT * FROM users WHERE telegram_chat_id = ? AND active = 1", (chat_id,))
            if user:
                await self._stop_command(chat_id, user, *stop)
                return
        lock = self._locks.setdefault(chat_id, asyncio.Lock())
        # everything made while handling this message (PDF reports, team jobs) is in the chat's language
        servertext.LANG.set(self.language(chat_id))
        # „Läuft gerade“ in der Oberfläche (aegis/anfragen.py): nur für verknüpfte Konten, nie mit Passwörtern
        from . import anfragen

        sender = self.core.db.one("SELECT id, email FROM users WHERE telegram_chat_id = ? AND active = 1", (chat_id,))
        entry = None
        if sender:
            file = self._file_of(message)
            entry = anfragen.start(self.core, sender, "telegram",
                                   anfragen.summary(message.get("text") or message.get("caption") or "",
                                                    (file or {}).get("kind") or ("datei" if file else "")),
                                   waiting=lock.locked())
        try:
            async with lock:
                if entry is not None:
                    entry["phase"] = "liest die Nachricht"
                await self._handle_message(chat_id, message)
        finally:
            anfragen.end(self.core, entry)

    def _stop_request(self, chat_id: str, message: dict) -> tuple[str, bool] | None:
        """(Argument, alles) für /stopp, für ein schlichtes „Stopp“ nur, solange hier gerade eine Antwort läuft (sonst
        ist es vielleicht die Antwort auf eine Rückfrage)."""
        text = (message.get("text") or "").strip()
        command, _, argument = text.partition(" ")
        if command.startswith("/") and command.split("@")[0].lower() in STOP_COMMANDS:
            return argument.strip(), True
        if STOP_WORDS.match(text) and any(not job.done() for job in self._answers.get(chat_id, ())):
            return "", False
        return None

    async def _stop_command(self, chat_id: str, user: dict, argument: str, everything: bool) -> None:
        """Wirklich anhalten: laufende Antwort (samt ihren Werkzeugen), Aufträge des KI-Teams mit Teilaufträgen und
        Tiefenrecherchen. Die Aufträge laufen hier auf dem Pi, das Abbrechen greift also sofort."""
        from .localai.research import ResearchError, research
        from .team.service import KINDS, TeamError, team

        stopped: list[str] = []
        jobs = [job for job in self._answers.get(chat_id, ()) if not job.done()]
        if jobs and not argument:
            for job in jobs:
                job.cancel()
            stopped.append("die laufende Antwort")
        if not argument:  # Live-Sitzungen am Mac/PC: „Stopp“ heißt auch dort sofort aufhören
            from .zugriff import service as zugriff

            ended = await asyncio.to_thread(zugriff.beende_sitzung, self.core, user, "", "telegram")
            if ended:
                stopped.append("die Live-Sitzung am Rechner" if ended == 1 else f"{ended} Live-Sitzungen am Rechner")
        svc = team(self.core)
        rows = self.core.db.q("SELECT t.id, t.target, t.kind, a.name AS agent FROM team_tasks t LEFT JOIN team_agents a "
                              "ON a.id = t.agent_id WHERE t.user_id = ? AND t.status IN ('wartet','laeuft') "
                              "ORDER BY t.created_at", (user["id"],))
        if argument:
            needle = argument.lower()
            rows = [r for r in rows if needle in (r["agent"] or "").lower() or needle in (r["target"] or "").lower()]
        if everything:
            for row in rows:
                if self.core.db.val("SELECT status FROM team_tasks WHERE id = ?", (row["id"],)) not in ("wartet",
                                                                                                     "laeuft"):
                    continue  # schon mit dem Auftrag des Kollegen beendet
                try:
                    await asyncio.to_thread(svc.stop_task, user, row["id"], True)
                    stopped.append(f"{row['agent'] or 'KI-Team'}: „{row['target'] or KINDS.get(row['kind'], 'Auftrag')}“")
                except TeamError:
                    continue
            if not argument:
                for item in research(self.core).list(user, limit=20):
                    if item["status"] in ("wartet", "laeuft") and item.get("channel") != "team":
                        try:
                            research(self.core).stop(item["id"], user, cancel=True)
                            stopped.append(f"Tiefenrecherche „{item['question'][:60]}“")
                        except ResearchError:
                            continue
        say = lambda text: self.say(chat_id, text)  # noqa: E731 – the sentence is put together from translated parts
        if stopped:
            text = (say("Ægis: Angehalten –") + " " + "; ".join(say(part) for part in stopped)
                    + say(". Da läuft jetzt nichts mehr weiter."))
        elif argument:
            text = say(f"Ægis: Zu „{argument}“ läuft gerade kein Auftrag.")
        else:
            text = say("Ægis: Gerade läuft nichts, was ich anhalten könnte.")
        if not everything and rows:
            text += " " + say(f"Im Hintergrund arbeitet das KI-Team noch an {len(rows)} Auftrag/Aufträgen – „/stopp“ "
                              "hält auch die an.")
        await self.send_text(chat_id, text, False, translate=False)

    def _kb_overview(self, user: dict, name: str = "") -> str:
        """/wissen: Datenbanken mit Personen und von Ægis abgelegten Dokumenten; „/wissen Name“: eine im Detail."""
        from .rag import routing

        kbs = self.core.kb.list_for(user)
        if not kbs:
            return "Für Sie ist keine Wissensdatenbank freigegeben."

        def people(kb: dict) -> list[str]:
            contacts = [c["name"] for c in routing.linked_contacts(self.core, user, kb["id"])]
            return kb["persons"] + [c for c in contacts if c not in kb["persons"]]

        if name:
            low = name.lower()
            found = [kb for kb in kbs if kb["name"].lower() == low] or [kb for kb in kbs if low in kb["name"].lower()]
            if len(found) != 1:
                return "Bitte den Namen genauer angeben. Vorhanden: " + ", ".join(kb["name"] for kb in kbs)
            kb = found[0]
            created = [d for d in self.core.kb.documents(kb["id"]) if d.get("origin") == "aegis"][:15]
            base = self.core.base_url()
            lines = [f"📚 {kb['name']} – {kb['documents']} Dokumente"]
            if people(kb):
                lines.append("Personen: " + ", ".join(people(kb)))
            if kb["keywords"]:
                lines.append("Stichwörter: " + ", ".join(kb["keywords"]))
            lines.append("Im Chat: " + routing.SCOPE_LABELS.get(kb["scope"], kb["scope"]))
            if created:
                lines += ["", "Von Ægis erstellt:"]
                lines += [f"• {d['filename']}" + (f" – {base}/#/quelle/{kb['id']}/{d['id']}?seite=1" if base else "")
                          for d in created]
            lines += ["", "Kontakt verknüpfen: Schreiben Sie z. B. „Verknüpfe Mama mit der Datenbank "
                      f"{kb['name']}“."]
            return "\n".join(lines)
        lines = []
        for kb in kbs:
            extra = []
            if people(kb):
                extra.append("zu " + ", ".join(people(kb)))
            if kb.get("created"):
                extra.append(f"{kb['created']} von Ægis")
            lines.append(f"• {kb['name']} – {kb['documents']} Dokumente" + "".join(f" · {e}" for e in extra))
        return ("Freigegebene Wissensdatenbanken:\n" + "\n".join(lines)
                + "\n\nDetails und von Ægis erstellte Dokumente: /wissen Name")

    async def _handle_message(self, chat_id: str, message: dict) -> None:
        text = (message.get("text") or message.get("caption") or "").strip()
        command, _, argument = text.partition(" ")
        command = command.split("@")[0].lower() if command.startswith("/") else ""
        argument = argument.strip()

        if command in ("/start", "/verbinden") and argument:
            await self._link(chat_id, argument, message.get("from") or {})
            return
        user = self.core.db.one("SELECT * FROM users WHERE telegram_chat_id = ? AND active = 1", (chat_id,))
        if not user:
            # Wie ein zweiter Faktor: Der Bot fragt nach dem Sicherheitscode, den Ægis im Profil anzeigt
            candidate = re.sub(r"[\s-]", "", text).upper()
            if not command and LINK_CODE.fullmatch(candidate):
                await self._link(chat_id, candidate, message.get("from") or {})
                return
            await self.send_text(
                chat_id,
                "Willkommen bei Ægis! Dieses Telegram-Konto ist noch nicht verknüpft.\n\n"
                "Bitte gib den 8-stelligen Sicherheitscode ein, den dir Ægis unter Profil → Telegram verbinden "
                "anzeigt. Er gilt 15 Minuten.", False)
            return

        if await self._override(chat_id, user, message, text, command, argument):
            return
        if command in ("/hilfe", "/help", "/start"):
            await self.send_text(chat_id, HELP, False)
            return
        if command == "/trennen":
            bye = self.say(chat_id, "Die Verknüpfung wurde gelöst.")  # still in the account's language
            self.core.db.x("UPDATE users SET telegram_chat_id = NULL, telegram_username = NULL WHERE id = ?",
                           (user["id"],))
            await self.send_text(chat_id, bye, False, translate=False)
            return
        if command in ("/gut", "/schlecht", "/feedback"):  # chat feedback → training data (nightly list T1)
            from . import feedback

            if command == "/feedback":
                await self.send_text(chat_id, "Ægis: " + feedback.as_text(feedback.overview(self.core, user)), False)
                return
            last = feedback.last_answer(self.core, user, channel="telegram")
            if not last:
                await self.send_text(chat_id, "Ægis: Es gibt hier noch keine Antwort von mir, die sich bewerten ließe.",
                                     False)
                return
            try:
                result = feedback.rate(self.core, user, last["id"], command[1:], argument.strip(), "telegram")
            except feedback.FeedbackError as exc:
                await self.send_text(chat_id, f"Ægis: {exc}", False)
                return
            await self.send_text(chat_id, "Ægis: " + result["hinweis"]
                                 + ("" if argument.strip() or command == "/gut" else
                                    " Tipp: „/schlecht so wäre es richtig: …“ speichert gleich die bessere Antwort."),
                                 False)
            return
        if command == "/neu":
            create_conversation(self.core, user["id"], "telegram", "Telegram")
            await self.send_text(chat_id, "Neues Gespräch gestartet. Womit kann ich helfen?", False)
            return
        if command == "/todos":
            rows = [t for t in todo_service.list_todos(self.core, user, "meine") if t["status"] != "erledigt"]
            if not rows:
                await self.send_text(chat_id, "Sie haben keine offenen Aufgaben. 🎉", False)
            else:
                lines = [f"• #{t['id']} {t['title']}" + (f" (fällig {t['due_date']})" if t["due_date"] else "")
                         + (" ❗" if t["priority"] == "hoch" else "") for t in rows]
                await self.send_text(chat_id, "Ihre offenen Aufgaben:\n" + "\n".join(lines), False)
            return

        if command in ("/auftraege", "/aufträge", "/auftrage"):
            rows = schedule_service.list_for(self.core, user)
            if not rows:
                await self.send_text(chat_id, "Sie haben keine geplanten Aufträge. Schreiben Sie mir zum Beispiel: "
                                              "„Fasse mir jeden Montag um 8 Uhr meine offenen Aufgaben zusammen.“",
                                     False)
            else:
                lines = [f"• #{r['id']} {r['title']} – {r['description']}" + ("" if r["enabled"] else " (pausiert)")
                         for r in rows]
                await self.send_text(chat_id, "Ihre geplanten Aufträge:\n" + "\n".join(lines), False)
            return
        if command in ("/gedaechtnis", "/gedächtnis"):
            from .netz import telegram as netz_telegram

            await self.send_text(chat_id, await netz_telegram.answer(self.core, user, argument), False)
            return

        if command in ("/weihnachten", "/advent"):
            from .weihnachten import telegram as weihnachten_telegram

            first, *texts = await weihnachten_telegram.answer(self.core, user, argument)
            await self.send_text(chat_id, first, False)
            for text in texts:  # the greeting itself, ready to forward: never translated or decorated
                await self.send_text(chat_id, text, False, False)
            return
        if command in ("/suche", "/suchen"):
            await self._search_command(chat_id, user, argument)
            return

        if command in ("/akten", "/akte"):
            await self._dossier_command(chat_id, user, command, argument)
            file = self._file_of(message)
            if file and command == "/akte" and argument:  # „/akte Titel“ als Bildunterschrift: Datei gleich ablegen
                await self._file_into_dossier(chat_id, user, file, confirm=True)
            return
        if command in ("/whatsapp", "/kontakt", "/kontakte"):
            await self._whatsapp_command(chat_id, user, command, argument, self._file_of(message))
            return
        if command in ("/aufnahmen", "/aufnahme", "/plaud"):
            from .plaud import telegram as plaud_telegram

            await self.send_text(chat_id, await plaud_telegram.answer(self.core, user, argument), False)
            return
        if command in ("/mails", "/mail", "/emails", "/email", "/rechnungen"):
            await self._mail_command(chat_id, user, "rechnungen" if command == "/rechnungen" and not argument
                                     else argument)
            return
        if command == "/live":
            from .zugriff import fernblick

            await fernblick.befehl(self.core, self, chat_id, user)
            return
        if command in ("/ablauf", "/ablaeufe", "/abläufe") and argument:
            from .zugriff import ablauf
            from .zugriff.aktionen import ZugriffError

            conv = self.core.db.one("SELECT id FROM conversations WHERE user_id = ? AND channel = 'telegram' "
                                    "ORDER BY updated_at DESC", (user["id"],))
            try:  # the card with the buttons follows by itself (service.telegram_tick)
                asked = await asyncio.to_thread(ablauf.starten, self.core, user,
                                                ablauf.finden(self.core, user, argument)["id"],
                                                conv["id"] if conv else "", "telegram")
                if asked["status"] != "wartet":
                    await self.send_text(chat_id, "**Ægis** · Der Ablauf startet gleich – ohne neue Karte, das Ergebnis folgt hier.", True)
                elif not self.core.get_bool("zugriff_telegram"):
                    await self.send_text(chat_id, "**Ægis** · Angefragt. Erlauben geht nur in der App, Knöpfe in Telegram "
                                         "sind ausgeschaltet.", True)
            except ZugriffError as exc:
                await self.send_text(chat_id, f"**Ægis** · {exc}", True)
            return
        if command in ("/zugriff", "/desktop", "/rechner", "/ablauf", "/ablaeufe", "/abläufe"):
            from .zugriff import service as zugriff

            await self.send_text(chat_id, zugriff.telegram_overview(self.core, user), True)
            return
        if command in ("/status", "/fortschritt", "/laeuft"):
            from . import anfragen, progress

            anfragen.update(hidden=True)  # die Frage nach dem Stand zählt sich nicht selbst mit
            await self.send_text(chat_id, progress.as_text(progress.collect(self.core, user, argument)), True)
            return
        if command in ("/kosten", "/verbrauch", "/budget"):
            from . import usage

            if user.get("role") != "admin":
                await self.send_text(chat_id, "Verbrauch & Kosten sehen nur Administratoren.", False)
                return
            if command == "/budget" and argument:
                amount = argument.replace("€", "").replace("euro", "").replace(",", ".").strip()
                action = "lokal" if "lokal" in amount else "warnen" if "warn" in amount else None
                amount = amount.replace("lokal", "").replace("warnen", "").strip()
                try:
                    data = usage.set_budget(self.core, user, float(amount) if amount else None, action)
                except ValueError as exc:
                    await self.send_text(chat_id, f"{exc} Beispiel: /budget 25 oder /budget 25 lokal", False)
                    return
                await self.send_text(chat_id, "Monatsbudget gespeichert.\n\n" + usage.as_text(data), False)
                return
            await self.send_text(chat_id, usage.as_text(await asyncio.to_thread(usage.shared_summary, self.core)), False)
            return
        if command in ("/ueberall", "/überall", "/finde"):
            from . import search

            if not argument:
                await self.send_text(chat_id, "Wonach soll ich suchen? Beispiel: /ueberall Polarstern", False)
                return
            data = await search.asearch(self.core, user, argument)
            await self.send_text(chat_id, search.as_text(data, self.core.base_url()), False)
            return
        if command in ("/widget", "/iphonewidget"):
            from . import iphone_widget as iw

            size = {"klein": "small", "gross": "large", "groß": "large"}.get(argument.lower().strip(), "medium")
            png, data = await asyncio.to_thread(iw.picture, self.core, user, size)
            await self.send_document(chat_id, "iPhone-Widget.png", png, "image/png")
            await self.send_text(chat_id, "Ægis: " + iw.as_text(data) + f"\n\nEinrichten: {self.core.base_url()}"
                                 "/#/profil/widget", False)
            return
        if command in ("/startseite", "/start_seite"):
            from . import dashboard

            if argument.lower().startswith("farbwelt"):
                from . import farbwelt

                wish = argument.split(None, 1)[1].strip() if " " in argument else ""
                try:
                    if wish:
                        farbwelt.set_world(self.core, user, wish)
                except farbwelt.FarbweltError as exc:
                    await self.send_text(chat_id, str(exc), False)
                    return
                await self.send_text(chat_id, farbwelt.as_text(farbwelt.listing(self.core, user)), False)
                return
            if argument.lower().startswith("sprache"):  # interface language (nightly list L1)
                from . import sprache

                wish = argument.split(None, 1)[1].strip() if " " in argument else ""
                try:
                    if wish:
                        sprache.set_language(self.core, user, wish)
                except sprache.SpracheError as exc:
                    await self.send_text(chat_id, str(exc), False)
                    return
                await self.send_text(chat_id, sprache.as_text(sprache.listing(self.core, user)), False)
                return
            if argument.lower().startswith("winter"):  # winter look (0.161.0)
                from . import winter

                wish = argument.split(None, 1)[1].strip() if " " in argument else ""
                try:
                    if wish:
                        winter.set_mode(self.core, user, wish)
                except winter.WinterError as exc:
                    await self.send_text(chat_id, str(exc), False)
                    return
                await self.send_text(chat_id, winter.as_text(self.core, user), False)
                return
            if argument.lower().startswith("adresse"):
                from . import adresse3d

                wish = argument.split(None, 1)[1].strip() if " " in argument else ""
                if not wish:
                    await self.send_text(chat_id, "Welche Adresse? Beispiel: /startseite adresse Hafenstraße 1, 20457 "
                                                  "Hamburg", False)
                    return
                await self.send_text(chat_id, f"Ægis baut das 3D-Modell von „{wish}“ – Karte, Gebäude, Luftbild …",
                                     False)
                try:
                    out = await adresse3d.build(self.core, user, wish)
                    png = await asyncio.to_thread(adresse3d.image, self.core, user, out["model"]["id"])
                except adresse3d.AdresseError as exc:
                    await self.send_text(chat_id, f"Ægis: {exc}", False)
                    return
                await self.send_document(chat_id, "3D-Modell.png", png, "image/png")
                await self.send_text(chat_id, "Ægis: " + adresse3d.as_text(out["model"], out["note"])
                                     + "\n\nDrehbar auf der Startseite im Widget „Adresse in 3D“.", False)
                return
            if argument.lower().startswith(("kameras", "kamera", "verkehrskameras")):
                await self._kameras(chat_id, user, argument.split(None, 1)[1].strip() if " " in argument else "")
                return
            if argument.lower().startswith("vorlage"):
                try:
                    data = dashboard.apply_preset(self.core, user, argument.split(None, 1)[1].strip().lower()
                                                  if " " in argument else "")
                except dashboard.DashboardError as exc:
                    await self.send_text(chat_id, str(exc), False)
                    return
            else:
                data = dashboard.layout(self.core, user)
            await self.send_text(chat_id, dashboard.as_text(data) + "\n\nFarben: „/startseite farbwelt“ zeigt die "
                                 "Farbwelten, „/startseite farbwelt smaragd“ wählt eine. Sprache: „/startseite sprache englisch“. 3D-Modell einer Adresse: „/startseite adresse "
                                 "Hafenstraße 1, 20457 Hamburg“. Verkehrskameras: „/startseite kameras Kiel 5 km“ "
                                 "oder „/startseite kameras ganz Kiel“.", False)
            return
        if command in ("/team", "/kiteam"):
            from .team.telegram import team_overview

            await self.send_text(chat_id, team_overview(self.core, user), False)
            return
        if command in ("/radar", "/ki", "/neuigkeiten"):
            await self._radar_command(chat_id, user, argument)
            return
        if command in ("/recherche", "/osint"):
            if not osint_service.allowed(self.core, user):
                await self.send_text(chat_id, "Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.", False)
                return
            if not argument:
                cases = osint_service.list_cases(self.core, user, limit=8)
                lines = [f"• {c['kind_label']}: {c['target']} – {c['summary'] or c['status']}" for c in cases]
                await self.send_text(chat_id, ("Ihre letzten Recherchen:\n" + "\n".join(lines) if lines else
                                               "Noch keine Recherchen.") + "\n\nNeue Recherche: /recherche gefolgt von "
                                     "Domain, IP-Adresse oder Firmenname und gern dem Zweck, z. B.\n"
                                     "/recherche Polarstern Logistik GmbH – Lieferantenprüfung", False)
                return
            text = (f"Führe eine OSINT-Recherche durch: {argument}\nWähle das passende OSINT-Tool und den Zweck aus "
                    "meiner Angabe. Fehlt der Zweck und ist er nicht eindeutig, frage kurz nach.")
            command = ""

        file = self._file_of(message)
        if command == "/wissen":
            if file:
                await self._upload_to_kb(chat_id, user, argument, file)
            else:
                await self.send_text(chat_id, self._kb_overview(user, argument), False)
            return

        attachments = []
        spoken = False
        if file and file.get("kind") in ("voice", "video_note") and self.core.get_bool("voice_enabled"):
            # Sprach- und Videonachricht: Voxtral hört zu, das Transkript ist die Frage
            try:
                data = await self.download(file["file_id"])
                # auch im Lokal-Modus über die API (Einstellung telegram_stt_cloud) – das lokale Modell hört nicht zu
                result = await voice.transcribe(self.core, file["name"], data, cloud_in_local=True)
            except (TelegramError, voice.VoiceError) as exc:
                await self.send_text(chat_id, f"Ich konnte die Sprachnachricht nicht abhören: {exc}", False)
                return
            if not result.text:
                await self.send_text(chat_id, "In der Sprachnachricht war nichts zu verstehen.", False)
                return
            from . import ueberschreibung

            if ueberschreibung.ist_kommando(result.text):  # gesprochen zählt nie – und das Passwort nicht wiederholen
                refused = await asyncio.to_thread(ueberschreibung.befehl, self.core, user, result.text, "telegram",
                                                  gesprochen=True)
                await self.send_text(chat_id, "Ægis: " + refused["antwort"], True)
                return
            from . import anfragen

            anfragen.update(text=anfragen.summary(result.text))  # im Leitstand steht, was gesagt wurde
            await self.send_text(chat_id, f"🎙 „{result.text}“", False)
            text = f"{text}\n\n{result.text}".strip() if text else result.text
            spoken = True
            file = None
        if file:
            try:
                data = await self.download(file["file_id"])
                content, meta = await self._read_file(file["name"], file["mime"], data)
                attachments.append({"name": file["name"], "text": content, "meta": meta})
                keep_upload(user["id"], file["name"], data)
                if await self._file_into_dossier(chat_id, user, file, data=data, text=content, meta=meta):
                    attachments[-1]["filed"] = True
            except (TelegramError, ExtractionError) as exc:
                await self.send_text(chat_id, f"Die Datei konnte nicht gelesen werden: {exc}", False)
                return
            if not text:
                text = "Bitte fasse die angehängte Datei zusammen."
        if not text:
            return
        replied = (message.get("reply_to_message") or {}).get("message_id")
        if replied and not attachments:
            # Antwort auf die Frage eines KI-Mitarbeiters (Antworten-Funktion von Telegram)
            from .team import questions

            question = questions.by_telegram_reply(self.core, user, replied)
            if question:
                questions.answer(self.core, user, question["id"], text)
                where = f" im Projekt „{question['project']}“" if question["project"] else ""
                await self.send_text(chat_id, f"**{question['agent'] or 'KI-Team'}:** Danke! Ich nehme deine Antwort "
                                              f"in die nächste Runde{where} mit.")
                return
        if not attachments and not (message.get("text") or message.get("caption") or "").strip().startswith("/"):
            # KI-Team: Rückfragen, Aufträge („Finde Person X, du hast vier Stunden“) und Gespräche mit Mitarbeitern –
            # auch aus Sprachnachrichten (Transkript oben)
            from .team.telegram import route as team_route

            try:
                if await team_route(self, chat_id, user, text, spoken=spoken):
                    return
            except Exception:  # noqa: BLE001 – im Zweifel antwortet Ægis selbst
                log.exception("KI-Team: Verteilen der Nachricht")
        await self._answer(chat_id, user, text, attachments, spoken=spoken)

    async def _override(self, chat_id: str, user: dict, message: dict, text: str, command: str, argument: str) -> bool:
        """Sicherheits-Überschreibung: „Überschreibe Sicherheitsrichtlinie, Passwort …“ (nur, wenn in Ægis erlaubt),
        „Überschreibung beenden“ und /ueberschreibung. Geht nie an das Sprachmodell; die Nachricht mit dem Passwort
        löscht Ægis wieder aus dem Telegram-Chat."""
        from . import ueberschreibung

        if command in ("/ueberschreibung", "/überschreibung", "/sicherheit"):
            if argument.lower().startswith(("beend", "stop", "aus", "ende")):
                ended = await asyncio.to_thread(ueberschreibung.beenden, self.core, user, "telegram")
                await self.send_text(chat_id, "Ægis: Die Sicherheitsregeln gelten wieder." if ended else
                                     "Ægis: Es läuft keine Sicherheits-Überschreibung – alle Regeln gelten.", False)
                return True
            data = ueberschreibung.status(self.core, user)
            if data["aktiv"]:
                left = max(0, round((data["bis"] - data["jetzt"]) / 60))
                reply = (f"Ægis: Sicherheitsregeln aufgehoben bis {time.strftime('%H:%M', time.localtime(data['bis']))}"
                         f" Uhr (noch {left} Min.). Beenden: /ueberschreibung beenden")
            else:
                reply = "Ægis: Es läuft keine Sicherheits-Überschreibung – alle Regeln gelten."
            await self.send_text(chat_id, reply, False)
            return True
        if command or not ueberschreibung.ist_kommando(text):
            return False
        typed = bool(message.get("text")) and not message.get("caption")
        forwarded = bool(message.get("forward_origin") or message.get("forward_date") or message.get("forward_from")
                         or message.get("forward_sender_name") or message.get("via_bot"))
        result = await asyncio.to_thread(ueberschreibung.befehl, self.core, user, text, "telegram",
                                         weitergeleitet=forwarded or not typed)
        if "passwort" in text.lower() or result["maskiert"] != text.strip():
            try:  # das Passwort soll nicht im Telegram-Verlauf stehen bleiben
                await self.api("deleteMessage", chat_id=chat_id, message_id=message.get("message_id"))
            except Exception:  # noqa: BLE001 – älter als 48 Stunden o. Ä.: dann bleibt sie stehen
                log.info("Telegram-Nachricht mit Überschreibungs-Kommando ließ sich nicht löschen")
        await self.send_text(chat_id, "Ægis: " + result["antwort"], True)
        return True

    async def _read_file(self, name: str, mime: str, data: bytes) -> tuple[str, dict | None]:
        """Wie im Web: Text auslesen, und für Fotos/Videos/Audio die Metadaten (Ort, Gerät, Datum) mitgeben."""
        meta = await asyncio.to_thread(osint_metadata.safe_inspect, name, data)
        if voice.transcribable(name) and self.core.get_bool("voice_enabled"):
            try:
                result = await voice.transcribe(self.core, name, data, cloud_in_local=True)
                spoken = result.text or "(In der Aufnahme ist keine Sprache zu hören.)"
            except voice.VoiceError as exc:
                spoken = f"(Transkript nicht möglich: {exc})"
            details = osint_metadata.summary(name, meta).replace("– kein Textinhalt, nur Metadaten]", "– Metadaten]") \
                if meta else ""
            return (f"Transkript der Aufnahme (Voxtral):\n{spoken}\n\n{details}").strip(), meta
        if extension(name) in SUPPORTED_EXT:
            try:
                content = await self.core.kb.extract_text(name, mime, data)
            except ExtractionError:
                if not meta:
                    raise
                content = osint_metadata.summary(name, meta)
        elif meta:
            content = osint_metadata.summary(name, meta)
        else:
            raise ExtractionError("Dieser Dateityp wird nicht unterstützt.")
        if meta and meta.get("media") and len(content.strip()) < 20:
            content = (content.strip() + "\n\n" + osint_metadata.summary(name, meta)).strip()
        return content, meta

    @staticmethod
    def _file_of(message: dict) -> dict | None:
        if message.get("document"):
            doc = message["document"]
            name = doc.get("file_name") or "datei"
            return {"file_id": doc["file_id"], "name": name, "mime": doc.get("mime_type") or mime_for(name)}
        if message.get("photo"):  # Telegram verkleinert Fotos und entfernt dabei EXIF – Originale als Datei senden
            photo = message["photo"][-1]  # größte Auflösung
            return {"file_id": photo["file_id"], "name": "foto.jpg", "mime": "image/jpeg"}
        for key, default, mime in (("video", "video.mp4", "video/mp4"), ("animation", "animation.mp4", "video/mp4"),
                                   ("video_note", "videonachricht.mp4", "video/mp4"),
                                   ("audio", "audio.mp3", "audio/mpeg"), ("voice", "sprachnachricht.ogg", "audio/ogg")):
            if message.get(key):
                item = message[key]
                name = item.get("file_name") or default
                return {"file_id": item["file_id"], "name": name, "mime": item.get("mime_type") or mime, "kind": key}
        return None

    async def _link(self, chat_id: str, code: str, sender: dict) -> None:
        code = re.sub(r"[\s-]", "", code).upper()
        recent = [t for t in self._link_failures.get(chat_id, []) if t > time.monotonic() - LINK_WINDOW]
        if len(recent) >= LINK_ATTEMPTS:
            await self.send_text(chat_id, "Zu viele falsche Codes. Bitte in 15 Minuten erneut versuchen.", False)
            return
        row = self.core.db.one("SELECT * FROM telegram_links WHERE code = ? AND expires_at > ?", (code, now()))
        if not row:
            self._link_failures[chat_id] = recent + [time.monotonic()]
            await self.send_text(chat_id, "Dieser Sicherheitscode ist ungültig oder abgelaufen. Bitte in Ægis unter "
                                          "Profil → Telegram verbinden einen neuen erzeugen.", False)
            return
        self._link_failures.pop(chat_id, None)
        with self.core.db.tx():
            self.core.db.x("UPDATE users SET telegram_chat_id = NULL, telegram_username = NULL "
                           "WHERE telegram_chat_id = ?", (chat_id,))
            self.core.db.x("UPDATE users SET telegram_chat_id = ?, telegram_username = ? WHERE id = ?",
                           (chat_id, sender.get("username") or "", row["user_id"]))
            self.core.db.x("DELETE FROM telegram_links WHERE code = ?", (code,))
        user = self.core.user_by_id(row["user_id"])
        self.core.audit("telegram_linked", "", user)
        await self.send_text(chat_id, f"Verknüpft! Hallo {user['name']}, ich bin Ægis. "
                                      "Schreiben Sie mir einfach – /hilfe zeigt, was ich kann.", False)

    async def _upload_to_kb(self, chat_id: str, user: dict, kb_name: str, file: dict) -> None:
        if user["role"] != "admin":
            await self.send_text(chat_id, "Nur Administratoren können Dokumente ins Firmenwissen laden.", False)
            return
        kbs = self.core.kb.list_for(user)
        match = [kb for kb in kbs if kb["name"].lower() == kb_name.lower()] or \
                [kb for kb in kbs if kb_name and kb_name.lower() in kb["name"].lower()]
        if len(match) != 1:
            names = ", ".join(kb["name"] for kb in kbs) or "noch keine vorhanden"
            await self.send_text(chat_id, f"Bitte die Wissensdatenbank angeben: /wissen Name\nVorhanden: {names}",
                                 False)
            return
        kb = match[0]
        if extension(file["name"]) not in SUPPORTED_EXT and not is_zip(file["name"]):
            await self.send_text(chat_id, "Dieser Dateityp wird nicht unterstützt.", False)
            return
        try:
            data = await self.download(file["file_id"])
        except TelegramError as exc:
            await self.send_text(chat_id, str(exc), False)
            return
        results = await asyncio.to_thread(self.core.kb.add_upload, kb["id"], file["name"], data, user["id"])
        added = [r for r in results if r["ok"]]
        failed = [r for r in results if not r["ok"]]
        if not added:
            await self.send_text(chat_id, "\n".join(f"{r['filename']}: {r['error']}" for r in failed[:10]), False)
            return
        archive_name = results[0].get("archive")
        self.core.audit("archive_uploaded" if archive_name else "document_uploaded",
                        f"{file['name']}{f' ({len(added)} Dateien)' if archive_name else ''} → {kb['name']} (Telegram)",
                        user)
        if archive_name:
            await self.send_text(chat_id, f"„{file['name']}“ entpackt: {len(added)} Datei(en) werden in „{kb['name']}“ "
                                          f"indexiert" + (f", {len(failed)} übersprungen" if failed else "") + " …",
                                 False)
        else:
            await self.send_text(chat_id, f"„{added[0]['filename']}“ wird in „{kb['name']}“ indexiert …", False)
        for item in added:
            await self.core.kb.ingest(kb["id"], item["id"])
        docs = [self.core.kb.document(kb["id"], item["id"]) for item in added]
        ok = [d for d in docs if d and d["status"] == "indexiert"]
        errors = [d for d in docs if d and d["status"] != "indexiert"]
        if not archive_name and ok:
            await self.send_text(chat_id, f"Fertig: {ok[0]['pages']} Seite(n), {ok[0]['chunk_count']} Abschnitte "
                                          "indexiert. Sie können jetzt Fragen dazu stellen.", False)
        elif not archive_name:
            await self.send_text(chat_id, f"Die Indexierung ist fehlgeschlagen: {errors[0]['error']}", False)
        else:
            lines = [f"Fertig: {len(ok)} von {len(docs)} Datei(en) aus „{file['name']}“ indexiert, "
                     f"{sum(d['chunk_count'] for d in ok)} Abschnitte."]
            lines += [f"• {d['filename']}: {d['error']}" for d in errors[:8]]
            lines += [f"• übersprungen: {r['filename']} – {r['error']}" for r in failed[:8]]
            await self.send_text(chat_id, "\n".join(lines), False)

    async def _search_command(self, chat_id: str, user: dict, argument: str) -> None:
        """/suche – dieselbe Suche wie auf der Wissen-Seite, mit Fundstellen und Links."""
        query = argument.strip()
        if not query:
            await self.send_text(chat_id, "Bitte einen Suchbegriff angeben, z. B.\n/suche Kündigungsfrist\n"
                                          "/suche \"30 Tage Urlaub\" – genau diese Wortfolge", False)
            return
        mode = "hybrid"
        if len(query) > 2 and query[0] in "\"„“" and query[-1] in "\"“”":
            query, mode = query.strip("\"„“”").strip(), "exakt"
        found = await self.core.kb.search(user, query, None, 5, mode=mode)
        if not found["searched"]:
            await self.send_text(chat_id, "Für Sie ist keine Wissensdatenbank freigegeben.", False)
            return
        documents = self.core.kb.find_documents(user, query, limit=5)
        if not found["hits"] and not documents:
            await self.send_text(chat_id, f"Zu „{query}“ habe ich im Firmenwissen nichts gefunden.", False)
            return
        say = lambda text: self.say(chat_id, text)  # noqa: E731
        lines = [f"<b>{html.escape(say(f'Suche: {query}'))}</b>"
                 + (say(" (genauer Wortlaut)") if mode == "exakt" else "")]
        for number, hit in enumerate(found["hits"], 1):
            where = say(f"Seite {hit['page']}" if hit["paged"] else f"Abschnitt {hit['page']}")
            snippet = " ".join(hit["text"].split())
            snippet = snippet[:220] + ("…" if len(snippet) > 220 else "")
            title = html.escape(f"{hit['title']} · {where} · {hit['kb_name']}")
            link = hit["url"] if hit["url"].startswith("http") else ""
            lines.append(f"\n{number}. " + (f'<a href="{html.escape(link)}">{title}</a>' if link else f"<b>{title}</b>")
                         + f"\n{html.escape(snippet)}")
        names = [d for d in documents if d["doc_id"] not in {h["doc_id"] for h in found["hits"]}]
        if names:
            lines.append(f"\n<b>{say('Passende Dateinamen')}</b>")
            lines += [f"• {html.escape(d['filename'])} ({html.escape(d['kb_name'])})" for d in names]
        for note in found["notes"]:
            lines.append(f"\n<i>{html.escape(say(note))}</i>")
        text = "\n".join(lines)
        try:
            await self.api("sendMessage", chat_id=chat_id, text=text[:MAX_MESSAGE], parse_mode="HTML",
                           disable_web_page_preview=True)
        except TelegramError:
            await self.send_text(chat_id, re.sub(r"<[^>]+>", "", text), False)

    async def _dossier_command(self, chat_id: str, user: dict, command: str, argument: str) -> None:
        """Recherche-Akten in Telegram: auflisten, öffnen oder anlegen. Danach gehört das Gespräch zur Akte."""
        if not osint_service.allowed(self.core, user):
            await self.send_text(chat_id, "Die OSINT-Recherche ist für Ihre Rolle nicht freigegeben.", False)
            return
        base = self.core.base_url()
        if command == "/akten" or not argument:
            items = osint_dossier.list_for(self.core, user)
            current = self.core.db.one(
                "SELECT d.title FROM conversations c JOIN osint_dossiers d ON d.id = c.dossier_id WHERE c.user_id = ? "
                "AND c.channel = 'telegram' ORDER BY c.updated_at DESC LIMIT 1", (user["id"],))
            lines = [f"• {d['title']} – {d['item_count']} Einträge" + (f" ({base}/#/recherche/akte/{d['id']})" if base else "")
                     for d in items[:15]]
            text = ("Ihre Recherche-Akten:\n" + "\n".join(lines)) if lines else "Sie haben noch keine Recherche-Akte."
            if current:
                text += f"\n\nAktuell offen: {current['title']} (/neu beendet das Gespräch zur Akte)."
            await self.send_text(chat_id, text + "\n\nÖffnen oder anlegen: /akte Titel", False)
            return
        try:
            item = osint_dossier.resolve(self.core, user, argument)
            created = False
        except osint_dossier.DossierError:
            item = osint_dossier.create(self.core, user, argument)
            created = True
        osint_dossier.conversation_for(self.core, item["id"], user, channel="telegram", reuse=False)
        await self.send_text(chat_id, (f"Akte „{item['title']}“ angelegt." if created else
                                       f"Akte „{item['title']}“ geöffnet ({item['item_count']} Einträge).")
                             + " Stellen Sie Ihre Fragen – neue Recherchen lege ich automatisch in der Akte ab, weitere "
                               "Erkenntnisse auf Zuruf („Halte fest, dass …“). /neu beendet das Gespräch zur Akte.", False)

    async def _radar_command(self, chat_id: str, user: dict, argument: str) -> None:
        """KI-Radar in Telegram: Neuigkeiten lesen, Quellen ansehen und ergänzen, Mitteilungen einstellen."""
        from .radar.net import RadarError
        from .radar.service import NOTIFY

        radar = self.core.radar
        if not radar.allowed(user):
            await self.send_text(chat_id, "Das KI-Radar ist für Ihre Rolle nicht freigegeben.", False)
            return
        word, _, rest = argument.strip().partition(" ")
        word, rest = word.lower(), rest.strip()
        base = self.core.base_url()
        more = f"\n\nAlles mit Filtern: {base}/#/radar" if base else "\n\nAlles mit Filtern: in Ægis unter KI-Radar."
        if word in ("quellen", "status"):
            rows = radar.sources()
            labels = {"ok": "läuft", "neu": "noch nicht geprüft", "fehler": "Fehler", "schluessel": "Schlüssel fehlt",
                      "pausiert": "pausiert", "budget": "Monatslimit erreicht"}
            counts: dict[str, int] = {}
            for row in rows:
                counts[row["status"]] = counts.get(row["status"], 0) + 1
            lines = [f"KI-Radar: {len(rows)} Quellen – " + ", ".join(f"{n} {labels[s]}" for s, n in counts.items())]
            lines += [f"• ⚠️ {r['name']}: {r['error']}" for r in rows if r["status"] == "fehler"][:12]
            usage = radar.x_usage()
            if any(r["kind"] == "x" and r["status"] in ("ok", "neu", "budget") for r in rows):
                lines.append(f"X-API: {usage['used']} von {usage['limit']} Beiträgen in diesem Monat gelesen.")
            await self.send_text(chat_id, "\n".join(lines), False)
            return
        if word in ("folgen", "folge", "beobachten", "add"):
            if not radar.can_manage(user):
                await self.send_text(chat_id, "Quellen verwalten Administratoren und Teamleitungen.", False)
                return
            if not rest:
                await self.send_text(chat_id, "Was soll ich beobachten? Zum Beispiel: /radar folgen @OpenAI, /radar folgen "
                                              "https://github.com/ollama/ollama oder die Adresse eines Blogs.", False)
                return
            try:
                source = await radar.add_source(user, rest)
            except RadarError as exc:
                await self.send_text(chat_id, str(exc), False)
                return
            self.core.audit("radar_source_added", f"{source['kind_label']}: {source['name']}", user)
            hint = {"schluessel": " Die Quelle ruht, bis der Schlüssel unter Einstellungen → Schlüssel & Zugänge hinterlegt ist.",
                    "fehler": f" Der erste Abruf ist gescheitert: {source['error']}"}.get(source["status"], "")
            await self.send_text(chat_id, f"Ich beobachte jetzt „{source['name']}“ ({source['kind_label']})." + hint, False)
            return
        if word in ("entfolgen", "entfernen", "remove"):
            if not radar.can_manage(user):
                await self.send_text(chat_id, "Quellen verwalten Administratoren und Teamleitungen.", False)
                return
            hits = [r for r in radar.sources() if rest and rest.lower().lstrip("@") in (r["name"] + " " + r["target"]).lower()]
            if len(hits) != 1:
                await self.send_text(chat_id, "Welche Quelle? " + (", ".join(r["name"] for r in hits[:10]) if hits else
                                                                   "Dazu finde ich keine. /radar quellen zeigt den Zustand."), False)
                return
            if hits[0]["builtin"]:
                radar.update_source(hits[0]["id"], {"enabled": False})
                await self.send_text(chat_id, f"„{hits[0]['name']}“ ist pausiert.", False)
            else:
                radar.delete_source(hits[0]["id"])
                await self.send_text(chat_id, f"„{hits[0]['name']}“ wird nicht mehr beobachtet.", False)
            return
        if word in ("mitteilungen", "mitteilung", "push"):
            if rest.lower() not in NOTIFY:
                current = radar.prefs(user)["notify"]
                await self.send_text(chat_id, f"Mitteilungen des KI-Radars: {NOTIFY[current]}. Ändern mit "
                                              "/radar mitteilungen wichtig, alle oder aus.", False)
                return
            radar.set_prefs(user, notify=rest.lower())
            await self.send_text(chat_id, f"Mitteilungen des KI-Radars: {NOTIFY[rest.lower()]}.", False)
            return
        if word in ("benachrichtigung", "benachrichtigungen", "modus", "zustellung"):
            from .radar.digest import DELIVERY

            aliases = {"dauernd": "sofort", "dauer": "sofort", "sofort": "sofort", "pdf": "abend", "abend": "abend",
                       "abendpdf": "abend", "abend-pdf": "abend", "beides": "beides", "aus": "aus", "nichts": "aus"}
            choice = aliases.get(rest.lower().replace(" ", ""))
            if not choice:
                prefs = radar.prefs(user)
                await self.send_text(chat_id, f"KI-Radar: Benachrichtigungen stehen auf „{DELIVERY[prefs['delivery']]}“"
                                              + (f", Abend-PDF um {prefs['digest_time']} Uhr, verglichen mit "
                                                 f"{prefs['compare']}" if prefs["delivery"] in ("abend", "beides") else "")
                                              + ". Ändern mit /radar benachrichtigung aus, dauernd, abend oder beides.",
                                     False)
                return
            prefs = radar.set_prefs(user, delivery=choice)
            extra = {"abend": f" Das PDF kommt täglich um {prefs['digest_time']} Uhr.",
                     "beides": f" Dazu täglich um {prefs['digest_time']} Uhr das PDF.",
                     "aus": " Neues steht weiter im KI-Radar, es kommen aber keine Mitteilungen mehr."}.get(choice, "")
            await self.send_text(chat_id, f"KI-Radar: Benachrichtigungen auf „{DELIVERY[choice]}“ gestellt.{extra}",
                                 False)
            return
        if word in ("uhrzeit", "zeit"):
            try:
                prefs = radar.set_prefs(user, digest_time=rest if rest.lower() != "standard" else "")
            except RadarError as exc:
                await self.send_text(chat_id, f"KI-Radar: {exc}", False)
                return
            hint = "" if prefs["delivery"] in ("abend", "beides") else \
                " Hinweis: Das Abend-PDF ist gerade nicht eingeschaltet (/radar benachrichtigung abend)."
            await self.send_text(chat_id, f"KI-Radar: Der Abendbericht kommt um {prefs['digest_time']} Uhr.{hint}", False)
            return
        if word in ("vergleich", "vergleichsmodell"):
            if not rest:
                await self.send_text(chat_id, f"KI-Radar: Neue Modelle werden mit {radar.prefs(user)['compare']} "
                                              "verglichen. Ändern mit /radar vergleich Modellname oder /radar vergleich "
                                              "standard.", False)
                return
            prefs = radar.set_prefs(user, compare="" if rest.lower() == "standard" else rest)
            await self.send_text(chat_id, f"KI-Radar: Ab jetzt vergleiche ich neue Modelle mit {prefs['compare']}.",
                                 False)
            return
        if word in ("bericht", "abendbericht", "pdf", "abend"):
            await self.send_text(chat_id, "KI-Radar: Ich stelle den Bericht der letzten 24 Stunden zusammen – Bilder und "
                                          "Benchmarks dauern einen Moment …", False)
            try:
                result = await radar.evening.create(user, origin="manuell")
            except RadarError as exc:
                await self.send_text(chat_id, f"KI-Radar: {exc}", False)
                return
            points = "\n".join(f"• {p}" for p in result["headline"][:5])
            await self.send_text(chat_id, f"KI-Radar: {result['items']} Meldungen, davon {result['models']} neue Modelle."
                                          f"\n\n{points}".strip(), False)
            await self.send_document(chat_id, result["name"], result["pdf"], "application/pdf")
            return
        if word in ("jetzt", "pruefen", "prüfen"):
            if not radar.can_manage(user):
                await self.send_text(chat_id, "Das dürfen Administratoren und Teamleitungen.", False)
                return
            try:
                result = await radar.tick(force=True)
            except RadarError as exc:
                await self.send_text(chat_id, str(exc), False)
                return
            await self.send_text(chat_id, f"{result['checked']} Quellen geprüft, {result['new']} neue Einträge.", False)
            return
        everything = word in ("alle", "alles")
        text = radar.digest(user, days=3 if everything else 7, limit=15, important=not everything)
        radar.set_prefs(user, seen=True)
        head = "KI-Radar – alles Neue der letzten 3 Tage:" if everything else "KI-Radar – neue Modelle und wichtige Ankündigungen (7 Tage):"
        await self.send_text(chat_id, (f"{head}\n{text}" if text else "KI-Radar: nichts Neues in diesem Zeitraum.") + more, False)

    async def _whatsapp_command(self, chat_id: str, user: dict, command: str, argument: str, file: dict | None) -> None:
        """WhatsApp-Agent in Telegram: Export importieren, Kontakt-Bilanz, eigenes Profil, Gespräch über eine Person."""
        if not social_store.allowed(self.core, user):
            await self.send_text(chat_id, "Der WhatsApp-Agent ist für Ihre Rolle nicht freigegeben.", False)
            return
        base = self.core.base_url()
        link = (lambda path: f" {base}/#/whatsapp{path}") if base else (lambda path: "")
        if file:
            await self._whatsapp_import(chat_id, user, argument, file, link)
            return
        if command == "/kontakt" and argument:
            found = social_store.find_contact(self.core, user, argument)
            if not found:
                names = ", ".join(c["name"] for c in social_store.contacts(self.core, user)[:20])
                await self.send_text(chat_id, f"„{argument}“ habe ich nicht gefunden."
                                     + (f" Ihre Kontakte: {names}." if names else " Importieren Sie zuerst einen Chat."), False)
                return
            social_service.conversation_for(self.core, user, found["id"], channel="telegram", reuse=False)
            await self.send_text(chat_id, f"Gespräch über {found['name']} geöffnet. Ich kenne Kennzahlen, Einschätzung und den "
                                          "Chatverlauf. Fragen Sie mich etwas – oder lassen Sie mich eine Nachricht in Ihrem "
                                          "Stil entwerfen. Ich sende nie selbst. /neu beendet das Gespräch.", False)
            return
        if command == "/kontakte" or (command == "/kontakt" and not argument):
            board = social_service.dashboard(self.core, user)
            lines = [f"• {p['contact']['name']} ({p['contact']['relation_label']}) – {p['status']['label'] if not p.get('empty') else 'leer'}"
                     + (f", zuletzt vor {round(p['days_since'])} Tagen" if not p.get("empty") else "") for p in board["people"]]
            await self.send_text(chat_id, ("Ihre Kontakte:\n" + "\n".join(lines) if lines else "Noch keine Kontakte.")
                                 + "\n\nGespräch über eine Person: /kontakt Name", False)
            return
        if argument.lower() in ("abgleich", "abgleichen", "aktualisieren", "auto", "automatisch", "sync"):
            await self._whatsapp_autosync(chat_id, user, link)
            return
        if argument.lower() in ("befinden", "stimmung", "wie geht es mir"):
            # Gesundheitsnahe Auswertungen verlassen Ægis nicht – auch nicht über Telegram
            await self.send_text(chat_id, "Ihr Befinden zeige ich nur in Ægis selbst: Stimmungsverlauf und Arbeitszeiten "
                                          "bleiben auf Ihrem Gerät und gehen nicht über Telegram." + (link("/befinden") or
                                          " Öffnen Sie in Ægis WhatsApp → Befinden.")
                                 + "\n\nWenn es Ihnen gerade schlecht geht: TelefonSeelsorge 0800 111 0 111 (kostenlos, "
                                   "rund um die Uhr), ärztlicher Bereitschaftsdienst 116 117, im Notfall 112.", False)
            return
        if argument.lower() in ("ich", "profil", "mein profil", "stil", "schreibstil"):
            me = social_service.me(self.core, user)
            st = me["stats"]
            if st.get("empty"):
                await self.send_text(chat_id, "Noch keine eigenen Nachrichten – senden Sie mir einen WhatsApp-Export.", False)
                return
            from .social.text import human_duration

            parts = [f"Ihr Kommunikationsprofil aus {st['messages']} eigenen Nachrichten in {st['chats']} Chats:",
                     f"• {st['chronotype']}, am aktivsten um {st['peak_hour']} Uhr",
                     f"• Antwort im Median nach {human_duration(st['reply'])}, Sie beginnen {st['initiated']} % der Gespräche",
                     "", "Ihr Schreibstil:"] + [f"• {rule}" for rule in me["rules"][:8]]
            analysis = me.get("analysis") or {}
            if analysis.get("kurzbild"):
                parts += ["", f"KI-Einschätzung: {analysis['kurzbild']}"]
            await self.send_text(chat_id, "\n".join(parts) + "\n\nAlles mit Grafiken:" + (link("/ich") or " in Ægis unter WhatsApp → Mein Profil."), False)
            return
        board = social_service.dashboard(self.core, user)
        if not board["people"]:
            await self.send_text(chat_id, "Noch keine WhatsApp-Chats importiert. So geht es: Chat in WhatsApp öffnen → "
                                          "„Chat exportieren“ (am besten mit Medien) → die Datei hier mit der Bildunterschrift "
                                          "/whatsapp senden. Ægis liest nur, was Sie exportieren, und sendet nie selbst.", False)
            return
        parts = [f"Ihre Kontakt-Bilanz: {board['score']} von 100" if board["score"] is not None else "Ihre Kontakt-Bilanz:"]
        parts += [f"• {r['label']}: {r['in_rhythm']} von {r['contacts']} im Rhythmus, {r['days_30']} Kontakttage in 30 Tagen"
                  for r in board["by_relation"]]
        if board["hints"]:
            parts += ["", "Vorschläge:"] + [f"• {h['title']} – {h['text']}" for h in board["hints"][:5]]
        await self.send_text(chat_id, "\n".join(parts) + "\n\nGrafiken und Details:" + (link("") or " in Ægis unter WhatsApp."), False)

    async def _mail_command(self, chat_id: str, user: dict, argument: str) -> None:
        """/mails – Überblick; /mails abrufen; /mails rechnungen; /mails aufgaben; /mails suche Begriff."""
        from .mail import abruf as mail_abruf
        from .mail import einordnen as mail_rules
        from .mail import store as mail_store

        if not mail_store.allowed(self.core, user):
            await self.send_text(chat_id, "Der E-Mail-Bereich ist ausgeschaltet.", False)
            return
        word, _, rest = (argument or "").strip().partition(" ")
        word = word.lower()
        base = self.core.base_url()
        if word in ("abrufen", "abruf", "holen", "neu", "sync"):
            results = await mail_abruf.run_user(self.core, user)
            lines = []
            for item in results:
                label = item["source"]["label"]
                if item.get("remote"):
                    lines.append(f"• {label}: liegt auf „{item['source']['host']}“ und wird dort abgerufen")
                elif item.get("error"):
                    lines.append(f"• {label}: {item['error']}")
                else:
                    res = item["result"]
                    lines.append(f"• {label}: {res.get('added', 0)} neue Mails, {res.get('invoices', 0)} Rechnungen, "
                                 f"{res.get('tasks', 0)} mit Aufgaben" + (" (weitere folgen)" if res.get("more") else ""))
            text = ("E-Mail-Abruf:\n" + "\n".join(lines) + "\n\n" if lines else "") + \
                mail_store.overview_text(self.core, user, base)
            await self.send_text(chat_id, text if lines else mail_abruf.status_text(self.core, user), False)
            return
        if word in ("rechnungen", "rechnung"):
            items = mail_store.invoices(self.core, user, "offen", 25)
            data = mail_store.stats(self.core, user)
            lines = [f"Offene Rechnungen: {len(items)} ({data['summe_offen_text']})"]
            lines += [f"• {i['issuer']}: {i['amount_text']}" + (f", fällig {mail_rules.de_date(i['due_date'])}"
                                                                if i["due_date"] else "")
                      + (" – überfällig" if i["overdue"] else "") + (f" (Nr. {i['number']})" if i["number"] else "")
                      for i in items]
            await self.send_text(chat_id, "\n".join(lines) + f"\n\n{base}/#/mails/rechnungen", False)
            return
        if word in ("aufgaben", "aufgabe", "todos"):
            items = mail_store.tasks(self.core, user, "offen", 25)
            lines = [f"Offene Aufgaben aus Mails: {len(items)}"]
            lines += [f"• {t['title'][:120]}" + (f" (bis {mail_rules.de_date(t['due_date'])})" if t["due_date"] else "")
                      + f" – von {t['from_name'] or t['from_addr']}" for t in items]
            await self.send_text(chat_id, "\n".join(lines) + f"\n\n{base}/#/mails/aufgaben", False)
            return
        if word in ("entwuerfe", "entwürfe", "entwurfe"):
            from .mail import entwurf as mail_entwurf

            items = mail_entwurf.drafts(self.core, user, "offen", "", 15)
            lines = [f"Offene E-Mail-Entwürfe: {len(items)}"]
            lines += [f"• {d['status_label']}: {d['subject'] or '(ohne Betreff)'} an {', '.join(d['to']) or '–'}"
                      for d in items]
            await self.send_text(chat_id, "\n".join(lines) + f"\n\n{base}/#/mails/entwuerfe", False)
            return
        if word in ("entwurf", "antwort", "antworten") and rest.strip():
            from .mail import entwurf as mail_entwurf

            query, _, wish = rest.partition("–")
            if not wish:
                query, _, wish = rest.partition(":")
            found = mail_store.messages(self.core, user, query.strip(), "", 1)
            if not found["items"]:
                await self.send_text(chat_id, f"Keine Mail zu „{query.strip()}“ gefunden.", False)
                return
            try:
                draft = await mail_entwurf.create(self.core, user, "antwort", found["items"][0]["id"],
                                                  instruction=wish.strip(), tone="x", author="telegram")
            except mail_store.MailError as exc:
                await self.send_text(chat_id, str(exc), False)
                return
            own = draft["body"].split("\n\nAm ")[0]
            await self.send_text(chat_id, f"Ægis: Entwurf ({draft['model_label']}) – nicht gesendet.\n\n"
                                          f"An: {', '.join(draft['to'])}\nBetreff: {draft['subject']}\n\n{own}\n\n"
                                          f"Prüfen, ändern und freigeben: {base}/#/mails/entwurf/{draft['id']}", False)
            return
        if word in ("suche", "suchen", "finde") and rest.strip():
            found = mail_store.messages(self.core, user, rest, "", 10)
            lines = [f"{found['total']} Mails zu „{rest.strip()}“:"]
            lines += [f"• {time.strftime('%d.%m.%Y', time.localtime(m['ts'])) if m['ts'] else ''} "
                      f"{m['from_name'] or m['from_addr']}: {m['subject'][:90]} [{m['category_label']}]"
                      for m in found["items"]]
            await self.send_text(chat_id, "\n".join(lines), False)
            return
        await self.send_text(chat_id, mail_store.overview_text(self.core, user, base) + "\n\n"
                             + mail_abruf.status_text(self.core, user), False)

    async def _whatsapp_autosync(self, chat_id: str, user: dict, link) -> None:
        """/whatsapp abgleich – Quellen auf diesem Rechner sofort abgleichen, sonst den Stand zeigen."""
        from .social import autosync

        results = await autosync.run_user(self.core, user)
        lines = []
        for item in results:
            label = item["source"]["label"]
            if item.get("remote"):
                lines.append(f"• {label}: läuft auf „{item['source']['host']}“, sobald Ægis dort geöffnet ist.")
            elif item.get("error"):
                lines.append(f"• {label}: {item['error']}")
            else:
                result = item["result"]
                touched = ", ".join(f"{t['title']} +{t['added']}" for t in result.get("touched", [])[:6])
                lines.append(f"• {label}: " + (f"{result['added']} neue Nachrichten ({touched})" if result.get("added")
                                                else "alles aktuell"))
        text = ("WhatsApp-Abgleich:\n" + "\n".join(lines) + "\n\n" + autosync.status_text(self.core, user)) if lines \
            else autosync.status_text(self.core, user)
        await self.send_text(chat_id, text + (link("/auto") or ""), False)

    async def _whatsapp_import(self, chat_id: str, user: dict, argument: str, file: dict, link) -> None:
        import io

        name = file["name"]
        if not name.lower().endswith((".zip", ".txt")):
            await self.send_text(chat_id, "Bitte den WhatsApp-Export als ZIP- oder TXT-Datei senden.", False)
            return
        words = argument.split()
        relation = next((w.lower() for w in words if w.lower() in social_store.RELATIONS), "sonstige")
        me_hint = " ".join(w for w in words if w.lower() not in social_store.RELATIONS)
        try:
            data = await self.download(file["file_id"])
            preview = await asyncio.to_thread(social_store.prepare, self.core, user, name, io.BytesIO(data))
        except (TelegramError, social_store.SocialError) as exc:
            await self.send_text(chat_id, f"Der Export konnte nicht gelesen werden: {exc}", False)
            return
        names = [p["name"] for p in preview["participants"]]
        me = next((n for n in names if me_hint and n.lower() == me_hint.lower()), "") or preview["me"]
        if not me and not preview["group"] and len(names) == 2 and preview["title"] in names:
            me = next(n for n in names if n != preview["title"])
        if not me:
            await self.send_text(chat_id, "Welcher Name im Chat sind Sie? Senden Sie die Datei bitte noch einmal mit der "
                                          f"Bildunterschrift „/whatsapp IhrName“. Im Chat kommen vor: {', '.join(names)}.", False)
            return
        try:
            chat, media = social_store.commit(self.core, user, preview["token"], me, None, "", relation)
        except social_store.SocialError as exc:
            await self.send_text(chat_id, f"Der Import hat nicht geklappt: {exc}", False)
            return
        info = chat["media"]
        done = f"{info['added']} neue Nachrichten ergänzt" if info.get("merged") else f"{chat['message_count']} Nachrichten importiert"
        who = f"„{chat['title']}“ ({'Gruppe' if chat['kind'] == 'gruppe' else social_store.RELATIONS.get(relation, relation)})"
        pending = sum((info.get("total") or {}).values())
        await self.send_text(chat_id, f"✅ {who}: {done}. Sie sind „{me}“."
                             + (f" Ich werte jetzt {pending} Sprachnachrichten und Bilder aus …" if pending else "")
                             + ("" if chat["kind"] == "gruppe" else " Beziehung und Wunsch-Rhythmus ändern Sie in Ægis.")
                             + (link(f"/kontakt/{chat['contact_id']}") if chat.get("contact_id") else ""), False)
        if media:
            try:
                await social_store.process_media(self.core, user, chat["id"], media)
            except Exception:  # noqa: BLE001
                log.exception("Medien des WhatsApp-Imports (Telegram)")
                social_store._set_media(self.core, chat["id"], state="fehler", finished_at=now())
            result = social_store.chat_out(social_store.chat_row(self.core, user, chat["id"]))["media"]
            done_media = result.get("done") or {}
            parts = [f"{done_media.get('audio', 0)} Sprachnachrichten transkribiert" if (result.get("total") or {}).get("audio") else "",
                     f"{done_media.get('video', 0)} Videos abgehört" if (result.get("total") or {}).get("video") else "",
                     f"{done_media.get('bild', 0)} Bilder beschrieben" if (result.get("total") or {}).get("bild") else ""]
            summary = ", ".join(p for p in parts if p) or "Keine Medien ausgewertet"
            errors = result.get("errors") or []
            await self.send_text(chat_id, f"🎙 {summary}." + (f" Nicht geklappt: {errors[0]}" if errors else ""), False)

    async def _file_into_dossier(self, chat_id: str, user: dict, file: dict, data: bytes | None = None,
                                 text: str | None = None, meta: dict | None = None, confirm: bool = False) -> bool:
        """Wie im Web: Gehört das Gespräch zu einer Akte, landen gesendete Dateien automatisch in ihr."""
        row = self.core.db.one(
            "SELECT c.dossier_id FROM conversations c WHERE c.user_id = ? AND c.channel = 'telegram' "
            "ORDER BY c.updated_at DESC LIMIT 1", (user["id"],))
        if not row or not row["dossier_id"] or not osint_service.allowed(self.core, user):
            return False
        try:
            if data is None:
                data = await self.download(file["file_id"])
            if text is not None and extension(file["name"]) not in SUPPORTED_EXT \
                    and not text.startswith("Transkript der Aufnahme"):
                text = ""
            item = await osint_dossier.add_file(self.core, row["dossier_id"], user, file["name"], data,
                                                note="Per Telegram gesendet.", text=text, meta=meta)
        except (TelegramError, osint_dossier.DossierError) as exc:
            await self.send_text(chat_id, f"Die Datei konnte nicht in der Akte abgelegt werden: {exc}", False)
            return False
        if confirm:
            await self.send_text(chat_id, f"„{item['title']}“ liegt jetzt in der Akte.", False)
        return True

    async def answer_as(self, chat_id: str, user: dict, text: str, conversation_id: str, agent: dict,
                        spoken: bool = False) -> None:
        """Ein KI-Mitarbeiter antwortet (eigenes Gespräch, eigene Persönlichkeit) – Kopfzeile mit seinem Namen."""
        await self._answer(chat_id, user, text, [], spoken=spoken, conversation_id=conversation_id,
                           heading=f"**{agent['name']}**" + (f" · {agent['role']}" if agent.get("role") else ""))

    async def _answer(self, chat_id: str, user: dict, text: str, attachments: list[dict],
                      spoken: bool = False, conversation_id: str = "", heading: str = "") -> None:
        conv = {"id": conversation_id} if conversation_id else self.core.db.one(
            "SELECT * FROM conversations WHERE user_id = ? AND channel = 'telegram' AND agent_id = '' "
            "ORDER BY updated_at DESC LIMIT 1", (user["id"],))
        if not conv:
            conv = create_conversation(self.core, user["id"], "telegram", "Telegram")

        async def typing() -> None:
            while True:
                try:
                    await self.api("sendChatAction", chat_id=chat_id, action="typing")
                except TelegramError:
                    pass
                await asyncio.sleep(4)

        from . import anfragen
        from .agent import live as live_runs

        entry = anfragen.current()
        if entry is not None:
            entry["conversation_id"] = conv["id"]
            if heading:
                entry["who"] = heading.split("**")[1] if heading.count("**") >= 2 else entry["who"]
        # Im Web-Chat lässt sich die Telegram-Antwort live mitlesen (wie eine Antwort, die man im Chat verlassen hat)
        busy, registry = getattr(self.core, "chat_live", None) or (None, None)
        run = None
        if busy is not None and conv["id"] not in busy:
            busy.add(conv["id"])
            run = live_runs.start(registry, conv["id"], user["id"])

        async def emit(event: dict) -> None:
            anfragen.on_event(entry, event)
            if run is not None:
                run.publish(event)

        indicator = asyncio.create_task(typing())
        # Eigene Task, damit /stopp (und „Stopp“ im Web-Chat, der mitliest) die Antwort samt Werkzeugen anhalten kann
        job = asyncio.ensure_future(run_agent(self.core, user, conv["id"], text, channel="telegram",
                                              attachments=attachments, voice=spoken, emit=emit))
        answers = self._answers.setdefault(chat_id, set())
        answers.add(job)
        running = getattr(self.core, "chat_running", None)
        own = running is not None and conv["id"] not in running
        if own:
            running[conv["id"]] = job
        try:
            message = await job
        finally:
            indicator.cancel()
            answers.discard(job)
            if own and running.get(conv["id"]) is job:
                running.pop(conv["id"], None)
            if run is not None:
                live_runs.end(registry, run)
                busy.discard(conv["id"])
        await self.deliver({**user, "telegram_chat_id": chat_id}, message, heading=heading)
        # Im Lokal-Modus spricht nur die lokale Stimme: der Antworttext ginge sonst an die Sprachausgabe in der Cloud
        if spoken and not message["meta"].get("error") and self.core.get_bool("telegram_voice_reply") \
                and (not llm_local_mode(self.core) or voice.speaks_locally(self.core)):
            await self.send_voice_reply(chat_id, message["content"])

    async def send_voice_reply(self, chat_id: str | int, answer: str) -> bool:
        """Liest die Antwort vor und schickt sie als Sprachnachricht (OGG/Opus) – ohne ffmpeg als WAV-Datei."""
        script = " ".join(voice.speech_parts(answer, limit=VOICE_REPLY_CHARS))
        if not script:
            return False
        try:
            await self.api("sendChatAction", chat_id=chat_id, action="record_voice")
            audio, mime = await voice.synthesize(self.core, script, "opus")
            if mime == "audio/wav":
                await self.api("sendDocument", http_timeout=120, files={"document": ("antwort.wav", audio, mime)},
                               chat_id=str(chat_id))
            else:
                await self.api("sendVoice", http_timeout=120, files={"voice": ("antwort.ogg", audio, "audio/ogg")},
                               chat_id=str(chat_id))
        except (voice.VoiceError, TelegramError) as exc:
            log.warning("Sprachantwort fehlgeschlagen: %s", exc)
            return False
        return True
