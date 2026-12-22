"""Schlüssel & Zugänge: alle API-Schlüssel an einem Ort – nach Zweck geordnet, mit Status und Prüfung.

Jeder Schlüssel bleibt eine geheime Einstellung (``SETTINGS`` in core.py, AES-256-GCM verschlüsselt, Abgleich
Mac ↔ Pi über die Tabelle ``settings``). Dieses Modul beschreibt nur, *wofür* ein Schlüssel da ist, woher man ihn
bekommt und wie Ægis prüft, ob er funktioniert. Das Ergebnis der letzten Prüfung liegt in ``key_checks`` – zusammen
mit einem Fingerabdruck des geprüften Werts. Ändert sich der Schlüssel (auch per Abgleich vom anderen Gerät), gilt
die alte Prüfung nicht mehr.

Neue Schlüssel (etwa für WhatsApp oder die Bildersuche): Einstellung mit ``secret=True`` in core.py anlegen und hier
mit ``register(KeySpec(...))`` beschreiben. Geheime Einstellungen ohne Beschreibung erscheinen trotzdem – unter
„Weitere Schlüssel“ –, damit nie ein Schlüssel unsichtbar bleibt.
"""
from __future__ import annotations

import asyncio
import hashlib
import smtplib
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import httpx

from .core import SETTINGS, Core
from .db import now

GROUPS: list[tuple[str, str, str, str]] = [
    # id, Titel, Symbol, kurze Beschreibung
    ("ki", "KI-Anbieter", "cpu", "Sprachmodelle für Chat, Wissen, OCR, Sprache und alle Auswertungen."),
    ("recherche", "Recherche (OSINT)", "radar", "Register, Bilder und Standortfotos für Firmen- und Personenprüfungen."),
    ("web", "Websuche", "globe", "Aktuelle Informationen aus dem Internet – im Chat und in der Recherche."),
    ("whatsapp", "WhatsApp", "bubbles", "Zugang für den WhatsApp-Agenten."),
    ("radar", "KI-Radar", "pulse", "Modell-Listen und Profile, die das Radar beobachtet."),
    ("kanaele", "Kanäle", "send", "Telegram-Bot und E-Mail-Versand."),
    ("trading", "Trading", "chart", "Marktzugänge der Trading-Seite (Börsenkonten liegen im Tresor unter Skills → Geld)."),
    ("weitere", "Weitere Schlüssel", "key", "Geheime Einstellungen ohne eigene Beschreibung."),
]
GROUP_IDS = [g[0] for g in GROUPS]


class KeyCheckError(Exception):
    """Der Dienst hat den Schlüssel abgelehnt oder etwas Unerwartetes geantwortet."""


class KeyUnreachable(Exception):
    """Der Dienst war nicht erreichbar – über den Schlüssel sagt das nichts."""


Tester = Callable[[Core, httpx.AsyncClient], Awaitable[str]]


@dataclass(frozen=True)
class KeySpec:
    setting: str                      # Einstellung in SETTINGS (secret=True)
    group: str                        # eine der GROUP_IDS
    name: str                         # „Mistral AI“
    purpose: str                      # ein Satz: wofür
    used_by: tuple[str, ...] = ()     # Bereiche, die ihn nutzen
    level: str = "optional"           # empfohlen | optional
    get_url: str = ""                 # wo man ihn bekommt
    steps: tuple[str, ...] = ()       # kurze Anleitung
    cost: str = ""                    # Kosten in einem Satz
    extras: tuple[str, ...] = ()      # zugehörige normale Einstellungen (Adresse, Benutzer, Schalter …)
    required: tuple[str, ...] = ()    # ohne diese Einstellungen gilt der Zugang als „fehlt“ (statt des Schlüssels)
    test: Tester | None = None
    test_note: str = ""               # z. B. „zählt als eine Abfrage“
    note: Callable[[Core], str] | None = field(default=None, compare=False)  # Hinweis je nach Lage (z. B. „nicht in Gebrauch“)


REGISTRY: dict[str, KeySpec] = {}


def register(spec: KeySpec) -> KeySpec:
    """Beschreibt einen Schlüssel. Andere Module rufen das beim Import auf."""
    if spec.setting not in SETTINGS or not SETTINGS[spec.setting].secret:
        raise ValueError(f"{spec.setting} ist keine geheime Einstellung")
    if spec.group not in GROUP_IDS:
        raise ValueError(f"Unbekannte Gruppe: {spec.group}")
    REGISTRY[spec.setting] = spec
    return spec


# --- Prüfungen -------------------------------------------------------------
def _answer(response: httpx.Response, service: str) -> None:
    code = response.status_code
    if code in (401, 403):
        raise KeyCheckError(f"{service} lehnt den Schlüssel ab (HTTP {code}).")
    if code == 429:
        raise KeyCheckError(f"{service}: Zu viele Anfragen oder Kontingent aufgebraucht (HTTP 429). Der Schlüssel "
                            "wurde erkannt – bitte später erneut prüfen.")
    if code >= 400:
        raise KeyCheckError(f"{service} antwortet mit HTTP {code}.")


async def _get(http: httpx.AsyncClient, service: str, url: str, **kwargs) -> httpx.Response:
    try:
        response = await http.get(url, **kwargs)
    except httpx.HTTPError as exc:
        raise KeyUnreachable(f"{service} ist nicht erreichbar ({exc.__class__.__name__}).") from exc
    _answer(response, service)
    return response


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {"data": data}


def _llm(provider_id: str) -> Tester:
    async def test(core: Core, http: httpx.AsyncClient) -> str:
        from .llm import LLMError, get_provider

        provider = get_provider(core, provider_id, raw=True)
        try:
            models = await provider.list_models()
        except LLMError as exc:
            text = str(exc)
            if any(word in text.lower() for word in ("nicht erreichbar", "zeitüberschreitung", "connect", "timeout")):
                raise KeyUnreachable(text) from exc
            raise KeyCheckError(text) from exc
        return f"Verbindung steht – {len(models)} Modelle verfügbar."
    return test


async def _test_search(core: Core, http: httpx.AsyncClient) -> str:
    provider = core.get("search_provider")
    key = core.get("search_api_key")
    if provider == "brave":
        await _get(http, "Brave Search", "https://api.search.brave.com/res/v1/web/search", params={"q": "test", "count": 1},
                   headers={"X-Subscription-Token": key, "Accept": "application/json"})
        return "Brave Search nimmt den Schlüssel an."
    if provider == "tavily":
        try:
            response = await http.post("https://api.tavily.com/search", json={"query": "test", "max_results": 1},
                                       headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as exc:
            raise KeyUnreachable(f"Tavily ist nicht erreichbar ({exc.__class__.__name__}).") from exc
        _answer(response, "Tavily")
        return "Tavily nimmt den Schlüssel an."
    raise KeyCheckError("Der Schlüssel gilt für Brave Search oder Tavily. Als Suchdienst ist gerade "
                        f"„{provider}“ gewählt – bitte erst Brave oder Tavily auswählen.")


async def _test_openregister(core: Core, http: httpx.AsyncClient) -> str:
    await _get(http, "OpenRegister", "https://api.openregister.de/v1/autocomplete/company", params={"query": "Siemens"},
               headers={"Authorization": f"Bearer {core.get('openregister_api_key')}"})
    return "OpenRegister nimmt den Schlüssel an."


_PIXEL = ("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGM8ISfHgA0wYRUdtBIA0MoBFD5jqJkAAAAASUVORK5CYII=")


async def _test_google_vision(core: Core, http: httpx.AsyncClient) -> str:
    body = {"requests": [{"image": {"content": _PIXEL}, "features": [{"type": "LABEL_DETECTION", "maxResults": 1}]}]}
    try:
        response = await http.post("https://vision.googleapis.com/v1/images:annotate", json=body,
                                   headers={"x-goog-api-key": core.get("google_vision_api_key")})
    except httpx.HTTPError as exc:
        raise KeyUnreachable(f"Google Cloud Vision ist nicht erreichbar ({exc.__class__.__name__}).") from exc
    if response.status_code in (400, 403) and "API key not valid" in response.text:
        raise KeyCheckError("Google Cloud Vision lehnt den Schlüssel ab (ungültig).")
    _answer(response, "Google Cloud Vision")
    return "Google Cloud Vision nimmt den Schlüssel an."


async def _test_mapillary(core: Core, http: httpx.AsyncClient) -> str:
    await _get(http, "Mapillary", "https://graph.mapillary.com/images",
               params={"fields": "id", "limit": 1, "bbox": "13.37,52.51,13.38,52.52"},
               headers={"Authorization": f"OAuth {core.get('mapillary_access_token')}"})
    return "Mapillary nimmt den Schlüssel an."


async def _test_windy(core: Core, http: httpx.AsyncClient) -> str:
    await _get(http, "Windy Webcams", "https://api.windy.com/webcams/api/v3/webcams", params={"limit": 1},
               headers={"x-windy-api-key": core.get("windy_webcams_api_key")})
    return "Windy nimmt den Schlüssel an."


async def _test_trafikverket(core: Core, http: httpx.AsyncClient) -> str:
    key = core.get("trafikverket_api_key")
    query = (f'<REQUEST><LOGIN authenticationkey="{_xml_attr(key)}"/>'
             '<QUERY objecttype="Camera" schemaversion="1" limit="1"></QUERY></REQUEST>')
    try:
        response = await http.post("https://api.trafikinfo.trafikverket.se/v2/data.json", content=query,
                                   headers={"Content-Type": "text/xml"}, timeout=20)
    except httpx.HTTPError as exc:
        raise KeyUnreachable(f"Trafikverket ist nicht erreichbar ({exc.__class__.__name__}).") from exc
    _answer(response, "Trafikverket")
    return "Trafikverket nimmt den Schlüssel an."


def _xml_attr(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


async def _test_tfnsw(core: Core, http: httpx.AsyncClient) -> str:
    await _get(http, "Transport for NSW", "https://api.transport.nsw.gov.au/v1/live/cameras",
               headers={"Authorization": f"apikey {core.get('tfnsw_api_key')}"})
    return "Transport for NSW nimmt den Schlüssel an."


async def _test_huggingface(core: Core, http: httpx.AsyncClient) -> str:
    response = await _get(http, "Hugging Face", "https://huggingface.co/api/whoami-v2",
                          headers={"Authorization": f"Bearer {core.get('huggingface_token')}"})
    name = _json(response).get("name")
    return f"Angemeldet als {name}." if name else "Hugging Face nimmt den Schlüssel an."


async def _test_telegram(core: Core, http: httpx.AsyncClient) -> str:
    response = await _get(http, "Telegram", f"https://api.telegram.org/bot{core.get('telegram_bot_token')}/getMe")
    user = (_json(response).get("result") or {}).get("username")
    return f"Bot @{user} antwortet." if user else "Telegram nimmt den Token an."


def _smtp_login(host: str, port: int, user: str, password: str) -> None:
    server = smtplib.SMTP_SSL(host, port, timeout=15) if port == 465 else smtplib.SMTP(host, port, timeout=15)
    try:
        if port != 465:
            server.starttls()
        if user:
            server.login(user, password)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


async def _test_smtp(core: Core, http: httpx.AsyncClient) -> str:
    host = core.get("smtp_host")
    if not host:
        raise KeyCheckError("Bitte zuerst den SMTP-Server eintragen.")
    try:
        await asyncio.to_thread(_smtp_login, host, core.get_int("smtp_port", 587), core.get("smtp_user"),
                                core.get("smtp_password"))
    except smtplib.SMTPAuthenticationError as exc:
        raise KeyCheckError("Der Mailserver lehnt Benutzer oder Passwort ab.") from exc
    except (OSError, smtplib.SMTPException) as exc:
        raise KeyUnreachable(f"Mailserver {host} nicht erreichbar oder Verbindung abgelehnt ({exc.__class__.__name__}).") from exc
    return f"Anmeldung bei {host} erfolgreich."


async def _test_github(core: Core, http: httpx.AsyncClient) -> str:
    response = await _get(http, "GitHub", "https://api.github.com/rate_limit",
                          headers={"Authorization": f"Bearer {core.get('radar_github_token')}",
                                   "Accept": "application/vnd.github+json"})
    limit = ((_json(response).get("resources") or {}).get("core") or {}).get("limit")
    return f"GitHub nimmt den Token an – {limit:,} Abfragen je Stunde.".replace(",", ".") if limit else \
        "GitHub nimmt den Token an."


def _bearer_models(service: str, url: str, setting: str) -> Tester:
    async def test(core: Core, http: httpx.AsyncClient) -> str:
        response = await _get(http, service, url, headers={"Authorization": f"Bearer {core.get(setting)}"})
        count = len(_json(response).get("data") or [])
        return f"{service} nimmt den Schlüssel an" + (f" – {count} Modelle." if count else ".")
    return test


async def _test_gemini(core: Core, http: httpx.AsyncClient) -> str:
    response = await _get(http, "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/models",
                          params={"pageSize": 1000}, headers={"x-goog-api-key": core.get("radar_google_api_key")})
    count = len(_json(response).get("models") or [])
    return "Google Gemini nimmt den Schlüssel an" + (f" – {count} Modelle." if count else ".")


async def _test_x(core: Core, http: httpx.AsyncClient) -> str:
    await _get(http, "X", "https://api.x.com/2/usage/tweets",
               headers={"Authorization": f"Bearer {core.get('radar_x_bearer_token')}"})
    return "X nimmt den Bearer-Token an."


async def _test_instagram(core: Core, http: httpx.AsyncClient) -> str:
    account = core.get("radar_instagram_user_id") or "me"
    response = await _get(http, "Meta (Instagram)", f"https://graph.facebook.com/v25.0/{account}",
                          params={"fields": "username" if account != "me" else "name"},
                          headers={"Authorization": f"Bearer {core.get('radar_instagram_token')}"})
    data = _json(response)
    name = data.get("username") or data.get("name")
    return f"Meta nimmt den Schlüssel an – Konto {name}." if name else "Meta nimmt den Schlüssel an."


def _search_note(core: Core) -> str:
    provider = core.get("search_provider")
    if provider in ("brave", "tavily"):
        return ""
    label = {"duckduckgo": "DuckDuckGo (ohne Schlüssel)", "searxng": "Ihren SearXNG-Server", "aus": "nichts – die Websuche ist aus"}
    return f"Nicht in Gebrauch: Die Websuche nutzt gerade {label.get(provider, provider)}."


def _default_provider_note(provider_id: str) -> Callable[[Core], str]:
    def note(core: Core) -> str:
        return "Standard für alle Mitarbeitenden." if core.get("llm_provider") == provider_id else ""
    return note


# --- Beschreibungen --------------------------------------------------------
for _spec in (
    KeySpec("mistral_api_key", "ki", "Mistral AI",
            "Chat, Embeddings für die Wissensdatenbank, OCR, Voxtral-Sprache und Bildanalyse – alles aus einer Hand, in der EU.",
            ("Chat", "Wissen", "OCR", "Sprache", "OSINT", "WhatsApp"), "empfohlen", "https://console.mistral.ai/api-keys",
            ("Auf console.mistral.ai anmelden.", "Unter „API Keys“ einen neuen Schlüssel erzeugen.", "Hier einfügen und speichern."),
            "Nach Verbrauch; ein kostenloser Probierzugang ist möglich.", extras=("mistral_models",),
            test=_llm("mistral"), note=_default_provider_note("mistral")),
    KeySpec("openai_api_key", "ki", "OpenAI", "GPT-Modelle und Embeddings als Alternative oder Ergänzung.",
            ("Chat", "Wissen"), "optional", "https://platform.openai.com/api-keys",
            ("Auf platform.openai.com anmelden.", "Unter „API keys“ einen Schlüssel anlegen.", "Hier einfügen und speichern."),
            "Nach Verbrauch.", extras=("openai_models",), test=_llm("openai"), note=_default_provider_note("openai")),
    KeySpec("anthropic_api_key", "ki", "Anthropic (Claude)", "Claude-Modelle für den Chat.", ("Chat",), "optional",
            "https://console.anthropic.com/settings/keys",
            ("Auf console.anthropic.com anmelden.", "Unter „API Keys“ einen Schlüssel anlegen.", "Hier einfügen und speichern."),
            "Nach Verbrauch.", extras=("anthropic_models",), test=_llm("anthropic"), note=_default_provider_note("anthropic")),
    KeySpec("custom_api_key", "ki", "Eigener Anbieter",
            "Jeder OpenAI-kompatible Endpunkt – z. B. Ollama, vLLM oder Azure, auch komplett lokal.", ("Chat",), "optional",
            steps=("Adresse des Endpunkts eintragen (endet meist auf /v1).", "Falls nötig den Schlüssel ergänzen.",
                   "Speichern und prüfen."),
            extras=("custom_label", "custom_base_url", "custom_models"), required=("custom_base_url",),
            test=_llm("custom"), note=_default_provider_note("custom")),
    KeySpec("openregister_api_key", "recherche", "OpenRegister (Handelsregister)",
            "Registerauszug, Geschäftsführung, Gesellschafter, Insolvenzen und Bilanzkennzahlen in der Firmenprüfung.",
            ("Firmenprüfung", "Personenprüfung"), "empfohlen", "https://openregister.de",
            ("Auf openregister.de registrieren.", "Im Konto den API-Schlüssel kopieren.", "Hier einfügen und speichern."),
            "500 Abfragepunkte im Monat kostenlos; eine Firmenprüfung braucht rund 31.", test=_test_openregister,
            test_note="Die Prüfung kostet einen Abfragepunkt."),
    KeySpec("google_vision_api_key", "recherche", "Google Cloud Vision",
            "Bilder-Rückwärtssuche: Wo tauchen die Fotos sonst im Netz auf (Stockfotos, fremde Websites)?",
            ("Firmenprüfung", "Personenprüfung"), "optional", "https://console.cloud.google.com/apis/credentials",
            ("In der Google Cloud Console die „Cloud Vision API“ aktivieren.", "Unter „APIs & Dienste → Anmeldedaten“ einen "
             "API-Schlüssel anlegen und auf die Cloud Vision API beschränken.", "Hier einfügen und speichern."),
            "1.000 Bilder im Monat frei, danach kostenpflichtig.", test=_test_google_vision,
            test_note="Die Prüfung zählt als eine Abfrage."),
    KeySpec("huggingface_token", "ki", "Hugging Face",
            "Gesperrte („gated“) Datensätze und Modelle fürs Feintuning laden. Öffentliche Datensätze gehen ohne.",
            ("Feintuning",), "optional", "https://huggingface.co/settings/tokens",
            ("Auf huggingface.co anmelden → Settings → Access Tokens.", "Einen Token mit Leserechten („Read“) erzeugen.",
             "Hier einfügen und speichern."), "Kostenlos.", test=_test_huggingface),
    KeySpec("mapillary_access_token", "recherche", "Mapillary",
            "Straßenfotos am Firmensitz für den Abgleich vor Ort und das 3D-Modell.", ("Standortbilder", "3D-Modell"),
            "optional", "https://www.mapillary.com/dashboard/developers",
            ("Auf mapillary.com anmelden → Developers → „Register application“.", "Den Client-Token kopieren (beginnt mit MLY|).",
             "Hier einfügen und speichern."), "Kostenlos.", test=_test_mapillary),
    KeySpec("windy_webcams_api_key", "recherche", "Windy Webcams",
            "Öffentliche Verkehrs-Webcams weltweit für das Werkzeug „Verkehrskameras“ (Startseite → Adresse in 3D).",
            ("Verkehrskameras",), "optional", "https://api.windy.com/keys",
            ("Auf api.windy.com anmelden → „Keys“ → „Webcams API“.", "Einen Schlüssel für die kostenlose Stufe anlegen.",
             "Hier einfügen und speichern."), "Kostenlos (Bildadressen gelten dort 10 Minuten – Ægis holt sie frisch).",
            test=_test_windy),
    KeySpec("trafikverket_api_key", "recherche", "Trafikverket (Schweden)",
            "Verkehrskameras in ganz Schweden für das Werkzeug „Verkehrskameras“.", ("Verkehrskameras",), "optional",
            "https://data.trafikverket.se/",
            ("Auf data.trafikverket.se ein Konto anlegen und anmelden.", "Unter „API-nycklar“ einen Schlüssel erzeugen.",
             "Hier einfügen und speichern."), "Kostenlos.", test=_test_trafikverket),
    KeySpec("tfnsw_api_key", "recherche", "Transport for NSW (Sydney)",
            "Verkehrskameras in Sydney und New South Wales für das Werkzeug „Verkehrskameras“.", ("Verkehrskameras",),
            "optional", "https://opendata.transport.nsw.gov.au/",
            ("Auf opendata.transport.nsw.gov.au ein Konto anlegen.", "Eine Anwendung anlegen und den API-Schlüssel "
             "kopieren.", "Hier einfügen und speichern."), "Kostenlos.", test=_test_tfnsw),
    KeySpec("search_api_key", "web", "Brave Search / Tavily",
            "Schlüssel für die Websuche über Brave Search oder Tavily. DuckDuckGo und SearXNG brauchen keinen.",
            ("Chat", "Recherche"), "optional", "https://brave.com/search/api/",
            ("Unten den Suchdienst wählen.", "Bei Brave Search (brave.com/search/api) oder Tavily (tavily.com) einen "
             "Schlüssel anlegen.", "Hier einfügen und speichern."),
            "Brave: 2.000 Anfragen im Monat frei; Tavily: 1.000 Anfragen im Monat frei.",
            extras=("search_provider", "search_base_url"), test=_test_search, note=_search_note),
    KeySpec("radar_github_token", "radar", "GitHub", "Hebt das Abfragelimit für neue Repos und Releases von 60 auf 5.000 je Stunde.",
            ("KI-Radar",), "optional", "https://github.com/settings/personal-access-tokens/new",
            ("github.com → Settings → Developer settings → Fine-grained token.", "Nur „Public repositories“, keine weiteren "
             "Rechte.", "Hier einfügen und speichern."), "Kostenlos.", test=_test_github),
    KeySpec("radar_google_api_key", "radar", "Google Gemini", "Modell-Liste von Google direkt beim Anbieter.", ("KI-Radar",),
            "optional", "https://aistudio.google.com/apikey", ("In Google AI Studio einen API-Schlüssel erzeugen.",
                                                                "Hier einfügen und speichern."),
            "Kostenlos.", test=_test_gemini),
    KeySpec("radar_xai_api_key", "radar", "xAI (Grok)", "Modell-Liste von xAI direkt beim Anbieter.", ("KI-Radar",), "optional",
            "https://console.x.ai", ("In der xAI-Konsole einen API-Schlüssel anlegen.", "Hier einfügen und speichern."),
            test=_bearer_models("xAI", "https://api.x.ai/v1/models", "radar_xai_api_key")),
    KeySpec("radar_deepseek_api_key", "radar", "DeepSeek", "Modell-Liste von DeepSeek direkt beim Anbieter.", ("KI-Radar",),
            "optional", "https://platform.deepseek.com/api_keys",
            ("Auf platform.deepseek.com einen API-Schlüssel anlegen.", "Hier einfügen und speichern."),
            test=_bearer_models("DeepSeek", "https://api.deepseek.com/models", "radar_deepseek_api_key")),
    KeySpec("radar_x_bearer_token", "radar", "X (Twitter)", "Beiträge beobachteter X-Profile über die offizielle API.",
            ("KI-Radar",), "optional", "https://console.x.com",
            ("Im X-Entwicklerportal ein Projekt mit App anlegen und Guthaben aufladen.", "Den „Bearer Token“ der App kopieren.",
             "Hier einfügen und speichern."),
            "Nach Verbrauch, rund 0,005 US-Dollar je gelesenem Beitrag (Stand August 2026).",
            extras=("radar_x_monthly_posts",), test=_test_x),
    KeySpec("radar_instagram_token", "radar", "Instagram (Meta)",
            "Öffentliche Business- und Creator-Profile über die offizielle Meta-API.", ("KI-Radar",), "optional",
            "https://developers.facebook.com/apps",
            ("Eigenes Instagram-Konto auf Business oder Creator stellen und mit einer Facebook-Seite verbinden.",
             "Auf developers.facebook.com eine App anlegen und einen langlebigen Schlüssel mit instagram_basic, "
             "instagram_manage_insights und pages_read_engagement erzeugen.", "Schlüssel und Konto-Kennung hier eintragen."),
            "Kostenlos.", extras=("radar_instagram_user_id",), required=("radar_instagram_user_id",), test=_test_instagram),
    KeySpec("telegram_bot_token", "kanaele", "Telegram-Bot", "Ægis im Telegram-Chat – mit denselben Funktionen wie in der Oberfläche.",
            ("Telegram",), "optional", "https://t.me/BotFather",
            ("In Telegram @BotFather öffnen und /newbot senden.", "Den Bot-Token kopieren und hier einfügen.",
             "Bot einschalten und speichern."), "Kostenlos.", extras=("telegram_enabled",), test=_test_telegram),
    KeySpec("smtp_password", "kanaele", "E-Mail (SMTP)", "Damit Ægis E-Mails selbst senden kann – sonst nur Entwürfe.",
            ("Chat", "Aufträge"), "optional",
            steps=("Server, Port und Benutzer Ihres Mailkontos eintragen.", "Passwort (oder App-Passwort) eingeben.",
                   "Speichern und prüfen."),
            extras=("smtp_host", "smtp_port", "smtp_user", "smtp_from"), required=("smtp_host",), test=_test_smtp),
    KeySpec("trading_jupiter_api_key", "trading", "Jupiter (Solana-Tausch)",
            "Kauft und verkauft Solana-Token für die Trading-Seite – nur im echten Handel, immer durch die Geldsperre.",
            ("Trading",), "optional", "https://portal.jup.ag",
            ("Auf portal.jup.ag anmelden und einen API-Schlüssel anlegen.", "Hier einfügen und speichern."),
            "Kostenloser Zugang mit Ratenlimit; Gebühren fallen nur im Netz an (Bruchteile eines Cents).",
            extras=("trading_jupiter_url",)),
):
    register(_spec)


# --- Status ----------------------------------------------------------------
def fingerprint(core: Core, spec: KeySpec) -> str:
    """Fingerabdruck des geprüften Stands: Schlüssel plus Pflichtangaben (z. B. Server-Adresse)."""
    value = "|".join([core.get(spec.setting), *(core.get(k) for k in spec.required)])
    return hashlib.sha256(f"aegis-key-check:{value}".encode()).hexdigest()[:24]


def specs() -> list[KeySpec]:
    """Alle Schlüssel – beschriebene zuerst, dann geheime Einstellungen ohne Beschreibung."""
    out = list(REGISTRY.values())
    for key, setting in SETTINGS.items():
        if setting.secret and setting.group != "intern" and key not in REGISTRY:
            out.append(KeySpec(key, "weitere", setting.label or key, setting.help or "Geheime Einstellung."))
    return out


def get_spec(setting: str) -> KeySpec | None:
    return next((s for s in specs() if s.setting == setting), None)


def _mask(value: str) -> str:
    return "" if not value else "•" * 8 + value[-4:]


def status(core: Core, spec: KeySpec) -> dict:
    value = core.get(spec.setting)
    missing_extra = [k for k in spec.required if not core.get(k)]
    is_set = bool(value)
    configured = (not missing_extra) and (is_set or bool(spec.required))
    check = core.db.one("SELECT * FROM key_checks WHERE key = ?", (spec.setting,))
    state = "fehlt"
    last = None
    if configured:
        state = "gesetzt"
        if check and check["fingerprint"] == fingerprint(core, spec):
            state = {1: "ok", 0: "fehler"}.get(check["ok"], "unerreichbar")
            last = {"message": check["message"], "at": check["checked_at"]}
    setting = SETTINGS[spec.setting]
    return {
        "key": spec.setting, "group": spec.group, "name": spec.name, "purpose": spec.purpose,
        "used_by": list(spec.used_by), "level": spec.level, "get_url": spec.get_url, "steps": list(spec.steps),
        "cost": spec.cost, "extras": list(spec.extras), "required": list(spec.required),
        "testable": spec.test is not None, "test_note": spec.test_note, "field_label": setting.label or "Schlüssel",
        "is_set": is_set, "hint": _mask(value), "state": state, "last_check": last,
        "missing": missing_extra, "note": spec.note(core) if spec.note else "",
    }


def overview(core: Core) -> dict:
    items = [status(core, spec) for spec in specs()]
    counts = {name: sum(1 for i in items if i["state"] == name) for name in ("ok", "gesetzt", "fehler", "unerreichbar", "fehlt")}
    groups = [{"id": gid, "title": title, "icon": icon_name, "text": text}
              for gid, title, icon_name, text in GROUPS if any(i["group"] == gid for i in items)]
    return {"items": items, "groups": groups, "counts": counts, "total": len(items)}


async def check(core: Core, setting: str) -> dict:
    """Prüft einen Schlüssel beim Dienst und merkt sich das Ergebnis (gilt nur für genau diesen Wert)."""
    spec = get_spec(setting)
    if spec is None:
        raise KeyError(setting)
    current = status(core, spec)
    if current["state"] == "fehlt":
        what = ", ".join(SETTINGS[k].label for k in current["missing"]) if current["missing"] else current["field_label"]
        return {**current, "ok": False, "message": f"Noch nicht vollständig: {what} fehlt."}
    if spec.test is None:
        return {**current, "ok": None, "message": "Für diesen Schlüssel gibt es keine automatische Prüfung."}
    ok: int | None
    try:
        async with httpx.AsyncClient(timeout=15, transport=core.http_transport, follow_redirects=True,
                                     headers={"User-Agent": "Aegis/1.0 (Schluesselpruefung)"}) as http:
            message, ok = await asyncio.wait_for(spec.test(core, http), 25), 1
    except KeyCheckError as exc:
        message, ok = str(exc), 0
    except (KeyUnreachable, asyncio.TimeoutError) as exc:
        message, ok = str(exc) or "Zeitüberschreitung – der Dienst antwortet nicht.", None
    core.db.x("INSERT INTO key_checks(key, ok, message, fingerprint, checked_at) VALUES(?,?,?,?,?) "
              "ON CONFLICT(key) DO UPDATE SET ok = excluded.ok, message = excluded.message, "
              "fingerprint = excluded.fingerprint, checked_at = excluded.checked_at",
              (spec.setting, ok, message[:400], fingerprint(core, spec), now()))
    return {**status(core, spec), "ok": bool(ok) if ok is not None else None, "message": message}
