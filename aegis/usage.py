"""Verbrauch & Kosten: Was die KI kostet – je Anbieter, Modell und Bereich, mit Monatsbudget.

Jeder Aufruf eines KI-Anbieters (Chat, Embeddings) landet hier mit seinen Tokens. Gespeichert wird je Tag, Gerät,
Anbieter, Modell und Bereich eine Zeile in ``usage_daily`` – die Tabelle gleicht sich wie alle anderen zwischen Mac, PC
und Pi ab, so sieht jedes Gerät den Verbrauch aller Geräte. Die Kennung enthält das Gerät, darum überschreiben sich
die Geräte nie gegenseitig.

Euro-Beträge sind Näherungen nach den Listenpreisen (``PRICES``); Administratoren können je Modell eigene Preise
hinterlegen (Einstellung ``usage_prices``). Lokale Modelle kosten nichts – Ægis zeigt, was dieselbe Arbeit bei Mistral
gekostet hätte („gespart“).

Der Bereich kommt aus ``area(...)`` (ContextVar): Das KI-Team, OSINT, das Radar usw. setzen ihn; alles andere zählt
als „Chat“.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import json
import logging
import time
from datetime import date, timedelta
from typing import TYPE_CHECKING, Iterator

from .db import now

if TYPE_CHECKING:
    from .core import Core

log = logging.getLogger("aegis.usage")

# Euro je 1 Mio. Tokens (Eingabe, Ausgabe), Näherung nach den Listenpreisen der Anbieter (Stand November 2026).
# Längster passender Anfang gewinnt („mistral-small-latest“ → „mistral-small“).
PRICES: dict[str, tuple[float, float]] = {
    # Mistral
    "mistral-small": (0.10, 0.30), "mistral-medium": (0.40, 2.00), "mistral-large": (0.50, 1.50),
    "magistral-small": (0.50, 1.50), "magistral-medium": (2.00, 5.00),
    "ministral-14b": (0.20, 0.20), "ministral-8b": (0.15, 0.15), "ministral": (0.10, 0.10),
    "codestral": (0.30, 0.90), "devstral": (0.10, 0.30), "pixtral-large": (2.00, 6.00), "pixtral": (0.15, 0.15),
    "open-mistral-nemo": (0.15, 0.15), "voxtral": (0.04, 0.04), "mistral-embed": (0.10, 0.0),
    "mistral-ocr": (1.00, 0.0),
    # OpenAI
    "gpt-5-nano": (0.05, 0.40), "gpt-5-mini": (0.25, 2.00), "gpt-5": (1.25, 10.00), "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60), "gpt-4.1": (2.00, 8.00), "gpt-4o-mini": (0.15, 0.60), "gpt-4o": (2.50, 10.00),
    "o4-mini": (1.10, 4.40), "o3": (2.00, 8.00), "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.0),
    # Anthropic
    "claude-haiku": (1.00, 5.00), "claude-3-5-haiku": (0.80, 4.00), "claude-sonnet": (3.00, 15.00),
    "claude-opus": (5.00, 25.00),
}
DEFAULT_PRICE = (1.00, 3.00)  # unbekanntes Cloud-Modell: vorsichtig geschätzt
COMPARE_MODEL = "mistral-small"  # „gespart“: was lokale Arbeit bei Mistral gekostet hätte
FREE = ("ollama", "lokal", "demo")
CLOUD = ("mistral", "openai", "anthropic", "custom")
AREAS = {
    "chat": "Chat", "telegram": "Telegram", "team": "KI-Team", "osint": "OSINT", "radar": "KI-Radar",
    "wissen": "Wissen", "whatsapp": "WhatsApp", "auftrag": "Aufträge", "feintuning": "Feintuning",
    "gedaechtnis": "Wissensnetz", "geschenke": "Geschenke und Grüße", "aufnahmen": "Aufnahmen", "sonst": "Sonstiges",
}
WARN_STEPS = (80, 100)

_AREA: contextvars.ContextVar[str] = contextvars.ContextVar("aegis_usage_area", default="chat")


@contextlib.contextmanager
def area(name: str) -> Iterator[None]:
    """Ordnet alle KI-Aufrufe in diesem Block einem Bereich zu (``with usage.area("team"): …``)."""
    token = _AREA.set(name if name in AREAS else "sonst")
    try:
        yield
    finally:
        _AREA.reset(token)


def current_area() -> str:
    return _AREA.get()


def in_area(name: str):
    """Dekorator für asynchrone Einstiegspunkte (KI-Team, OSINT, Radar …). Ein schon gesetzter Bereich (außer
    „chat“) bleibt – ein Auftrag des KI-Teams bleibt „KI-Team“, auch wenn er intern den Chat-Agenten nutzt."""
    def decorate(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            if current_area() != "chat":
                return await fn(*args, **kwargs)
            with area(name):
                return await fn(*args, **kwargs)
        return wrapper
    return decorate


def estimate(text: str) -> int:
    return 0 if not text else max(1, round(len(text) / 3.6))


def _message_text(messages: list[dict]) -> str:
    parts = []
    for message in messages or []:
        content = message.get("content")
        if isinstance(content, list):
            parts.extend(str(c.get("text") or "") for c in content if isinstance(c, dict))
        elif content:
            parts.append(str(content))
        for call in message.get("tool_calls") or []:
            parts.append(json.dumps(call, ensure_ascii=False, default=str))
    return "\n".join(parts)


# --- Preise -------------------------------------------------------------------
def custom_prices(core: "Core") -> dict[str, tuple[float, float]]:
    try:
        raw = json.loads(core.get("usage_prices") or "{}")
    except (ValueError, TypeError):
        return {}
    out = {}
    for model, pair in (raw.items() if isinstance(raw, dict) else []):
        try:
            out[str(model).lower()] = (max(0.0, float(pair[0])), max(0.0, float(pair[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def price_for(core: "Core | None", provider: str, model: str) -> tuple[float, float, bool]:
    """(Euro je 1 Mio. Eingabe-Tokens, je 1 Mio. Ausgabe-Tokens, bekannt?). Lokale Modelle: 0."""
    if provider in FREE:
        return 0.0, 0.0, True
    name = (model or "").lower().split("/")[-1]
    table = {**PRICES, **(custom_prices(core) if core is not None else {})}
    best = ""
    for key in table:
        if name.startswith(key) and len(key) > len(best):
            best = key
    if not best:
        return (*DEFAULT_PRICE, False)
    return (*table[best], True)


def cost(core: "Core | None", provider: str, model: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout, _ = price_for(core, provider, model)
    return tokens_in / 1e6 * pin + tokens_out / 1e6 * pout


# --- Erfassen -----------------------------------------------------------------
def _node(core: "Core") -> str:
    try:
        return core.sync.node() or "hier"
    except Exception:  # noqa: BLE001 – ohne Abgleich ein fester Name
        return "hier"


def record(core: "Core", provider: str, model: str, messages: list[dict] | None = None, text: str = "",
           tokens_in: int | None = None, tokens_out: int | None = None, kind: str = "chat") -> None:
    """Einen Anbieter-Aufruf verbuchen. Fehlen die Zahlen des Anbieters, schätzt Ægis (≈ 3,6 Zeichen je Token)."""
    if provider == "demo":
        return
    try:
        estimated = tokens_in is None or (tokens_out is None and kind == "chat")
        tin = int(tokens_in) if tokens_in is not None else estimate(_message_text(messages or []))
        tout = int(tokens_out) if tokens_out is not None else (estimate(text) if kind == "chat" else 0)
        day = date.today().isoformat()
        where = current_area()
        node = _node(core)
        row_id = "|".join((node, day, provider, model or "?", where))
        core.db.x(
            "INSERT INTO usage_daily(id, day, node, provider, model, area, calls, tokens_in, tokens_out, estimated, "
            "updated_at) VALUES(?,?,?,?,?,?,1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET calls = calls + 1, "
            "tokens_in = tokens_in + excluded.tokens_in, tokens_out = tokens_out + excluded.tokens_out, "
            "estimated = estimated + excluded.estimated, updated_at = excluded.updated_at",
            (row_id, day, node, provider, model or "?", where, tin, tout, 1 if estimated else 0, now()))
        if provider in CLOUD:
            check_budget(core)
    except Exception:  # noqa: BLE001 – das Zählen darf nie eine Antwort verhindern
        log.exception("Verbrauch verbuchen")


def meter(core: "Core", provider_id: str):
    """Rückruf für einen Anbieter (Provider.meter)."""
    def _meter(model: str, messages=None, text: str = "", tokens_in=None, tokens_out=None, kind: str = "chat"):
        record(core, provider_id, model, messages, text, tokens_in, tokens_out, kind)
    return _meter


# --- Budget -------------------------------------------------------------------
def month_key(day: date | None = None) -> str:
    return (day or date.today()).strftime("%Y-%m")


def month_cost(core: "Core", month: str | None = None) -> float:
    month = month or month_key()
    rows = core.db.q("SELECT provider, model, SUM(tokens_in) AS tin, SUM(tokens_out) AS tout FROM usage_daily "
                     "WHERE day LIKE ? GROUP BY provider, model", (f"{month}-%",))
    return sum(cost(core, r["provider"], r["model"], r["tin"] or 0, r["tout"] or 0) for r in rows)


def budget(core: "Core") -> float:
    return max(0.0, core.get_float("usage_budget_eur", 0.0))


def check_budget(core: "Core") -> int | None:
    """Warnt bei 80 % und 100 % des Monatsbudgets (je Monat einmal), wechselt auf Wunsch in den Lokal-Modus.
    Liefert die gerade erreichte Stufe oder None."""
    limit = budget(core)
    if limit <= 0:
        return None
    spent = month_cost(core)
    percent = spent / limit * 100
    month = month_key()
    warned = core.get("usage_budget_warned")
    done = int(warned.split(":")[1]) if warned.startswith(month + ":") and warned.split(":")[1].isdigit() else 0
    step = max((s for s in WARN_STEPS if percent >= s), default=0)
    if step <= done:
        return None
    core.set("usage_budget_warned", f"{month}:{step}")
    switch = step >= 100 and core.get("usage_budget_action") == "lokal" and core.get("ai_mode") != "lokal"
    if step >= 100:
        text = (f"Verbrauch & Kosten: Das Monatsbudget von {euro(limit)} ist aufgebraucht ({euro(spent)} im "
                f"{month_label(month)}).")
        text += (" Ægis wechselt jetzt in den Lokal-Modus, damit keine weiteren Kosten entstehen." if switch else
                 " Ægis arbeitet weiter mit der API – unter Verbrauch & Kosten kannst du das Budget anpassen.")
    else:
        text = (f"Verbrauch & Kosten: {step} % des Monatsbudgets sind erreicht ({euro(spent)} von {euro(limit)} im "
                f"{month_label(month)}).")
    for admin in core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
        core.notify(admin["id"], text, "#/verbrauch", title="Ægis · Verbrauch", urgent=step >= 100)
    core.audit("verbrauch_budget", f"{step} % ({spent:.2f} € von {limit:.2f} €)")
    if switch:
        _switch_local(core)
    return step


def _switch_local(core: "Core") -> None:
    from .localai.service import local_ai

    async def go():
        try:
            await local_ai(core).set_mode("lokal")
        except Exception as exc:  # noqa: BLE001 – kein lokales Modell: dann bleibt es bei der Warnung
            for admin in core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
                core.notify(admin["id"], f"Verbrauch & Kosten: Wechsel in den Lokal-Modus ging nicht – {exc}",
                            "#/lokal", title="Ægis · Verbrauch")

    try:
        asyncio.get_running_loop().create_task(go())
    except RuntimeError:  # kein laufender Event-Loop (Tests, Skripte)
        asyncio.run(go())


# --- Auswerten ----------------------------------------------------------------
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember")


def month_label(month: str) -> str:
    year, number = month.split("-")
    return f"{MONTHS[int(number) - 1]} {year}"


def euro(value: float) -> str:
    if value < 0.01 and value > 0:
        return "unter 1 Cent"
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def tokens_label(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1e6:.1f} Mio.".replace(".", ",")
    if value >= 1000:
        return f"{value / 1000:.1f} Tsd.".replace(".", ",")
    return str(value)


def _provider_label(provider: str) -> str:
    from .llm import PROVIDER_LABELS

    return PROVIDER_LABELS.get(provider, provider)


def _rows_for(core: "Core", month: str, days: int) -> list[dict]:
    """Alle Zeilen, die ``summary`` braucht: der Monat und die letzten ``days`` Tage."""
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    return [dict(r) for r in core.db.q("SELECT * FROM usage_daily WHERE day LIKE ? OR day >= ?",
                                       (f"{month}-%", start))]


def merge_rows(rows: list[dict], extra: list[dict] | None) -> list[dict]:
    """Zeilen eines Geräts (``extra``) in den Bestand übernehmen. Die Zähler wachsen nur – pro Kennung gilt die Zeile
    mit den meisten Aufrufen (die frischere, auch wenn der Abgleich sie noch nicht gebracht hat)."""
    merged = {r["id"]: r for r in rows}
    for r in extra or []:
        old = merged.get(r["id"])
        if old is None or int(r.get("calls") or 0) >= int(old.get("calls") or 0):
            merged[r["id"]] = r
    return list(merged.values())


def summary(core: "Core", month: str | None = None, days: int = 30, extra_rows: list[dict] | None = None) -> dict:
    """Alles für die Seite Verbrauch & Kosten, das Chat-Werkzeug und Telegram. ``extra_rows``: Zeilen, die ein
    gekoppeltes Gerät mitschickt (siehe :func:`shared_summary`)."""
    month = month or month_key()
    every = merge_rows(_rows_for(core, month, days), extra_rows)
    rows = [r for r in every if str(r["day"]).startswith(f"{month}-")]

    def bucket(key: str) -> list[dict]:
        out: dict[str, dict] = {}
        for r in rows:
            name = r[key]
            slot = out.setdefault(name, {"key": name, "calls": 0, "tokens_in": 0, "tokens_out": 0, "eur": 0.0,
                                         "local": r["provider"] in FREE})
            slot["calls"] += r["calls"]
            slot["tokens_in"] += r["tokens_in"]
            slot["tokens_out"] += r["tokens_out"]
            slot["eur"] += cost(core, r["provider"], r["model"], r["tokens_in"], r["tokens_out"])
            if key == "model":
                slot["provider"] = r["provider"]
            slot["local"] = slot["local"] and r["provider"] in FREE
        return sorted(out.values(), key=lambda s: (-s["eur"], -(s["tokens_in"] + s["tokens_out"])))

    providers = bucket("provider")
    for p in providers:
        p["label"] = _provider_label(p["key"])
    models = bucket("model")
    for m in models:
        m["label"] = m["key"]
        _, _, known = price_for(core, m.get("provider", ""), m["key"])
        m["price_known"] = known
        m["price"] = list(price_for(core, m.get("provider", ""), m["key"])[:2])
    areas = bucket("area")
    for a in areas:
        a["label"] = AREAS.get(a["key"], a["key"])
    devices = bucket("node")
    total = sum(p["eur"] for p in providers)
    local_rows = [r for r in rows if r["provider"] in FREE]
    local_tokens = sum(r["tokens_in"] + r["tokens_out"] for r in local_rows)
    saved = sum(cost(core, "mistral", COMPARE_MODEL, r["tokens_in"], r["tokens_out"]) for r in local_rows)
    cloud_tokens = sum(r["tokens_in"] + r["tokens_out"] for r in rows if r["provider"] not in FREE)

    # Tagesverlauf (letzte ``days`` Tage, unabhängig vom Monat)
    start = date.today() - timedelta(days=days - 1)
    series_rows = [r for r in every if str(r["day"]) >= start.isoformat()]
    series = {(start + timedelta(days=i)).isoformat(): {"eur": 0.0, "tokens": 0, "local_tokens": 0}
              for i in range(days)}
    by_provider: dict[str, dict[str, float]] = {}  # Kosten je Anbieter und Tag (3D-Landschaft der Startseite)
    for r in series_rows:
        slot = series.get(r["day"])
        if slot is None:
            continue
        eur = cost(core, r["provider"], r["model"], r["tokens_in"], r["tokens_out"])
        slot["eur"] += eur
        if r["provider"] not in FREE:
            day_costs = by_provider.setdefault(r["provider"], {})
            day_costs[r["day"]] = day_costs.get(r["day"], 0.0) + eur
        if r["provider"] in FREE:
            slot["local_tokens"] += r["tokens_in"] + r["tokens_out"]
        else:
            slot["tokens"] += r["tokens_in"] + r["tokens_out"]

    limit = budget(core)
    today = date.today()
    current = month == month_key(today)
    forecast = None
    if current and today.day >= 3 and total > 0:
        first = today.replace(day=1)
        next_month = (first + timedelta(days=32)).replace(day=1)
        forecast = total / today.day * (next_month - first).days
    months = sorted({r["m"] for r in core.db.q("SELECT DISTINCT substr(day, 1, 7) AS m FROM usage_daily")}
                    | {str(r["day"])[:7] for r in extra_rows or []}, reverse=True)
    if month_key() not in months:
        months.insert(0, month_key())
    estimated = sum(r["estimated"] for r in rows)
    calls = sum(r["calls"] for r in rows)
    return {
        "month": month, "month_label": month_label(month), "months": months[:24], "current": current,
        "total_eur": round(total, 6), "calls": calls, "cloud_tokens": cloud_tokens, "local_tokens": local_tokens,
        "saved_eur": round(saved, 6), "forecast_eur": round(forecast, 2) if forecast is not None else None,
        "budget_eur": limit, "budget_percent": round(total / limit * 100, 1) if limit else None,
        "budget_action": core.get("usage_budget_action") or "warnen",
        "estimated_share": round(estimated / calls * 100) if calls else 0,
        "providers": providers, "models": models, "areas": areas, "devices": devices,
        "series": [{"day": d, **v, "eur": round(v["eur"], 4)} for d, v in series.items()],
        "provider_days": {p: {d: round(v, 4) for d, v in days_.items()} for p, days_ in by_provider.items()},
        "custom_prices": {k: list(v) for k, v in custom_prices(core).items()},
        "mode": core.get("ai_mode"),
    }


# --- Überall dieselbe Anzeige (2026-12-01) --
# Mac und PC rechnen selbst, der Pi ist die Drehscheibe. Jedes Gerät rechnete die Euro bisher mit seinen eigenen
# Listenpreisen aus – und die hängen an der Ægis-Version (Mac und PC bauen sich ihre Updates selbst, der Pi folgt main
# sofort). Dazu kamen Zeilen, die der Abgleich noch nicht gebracht hatte. Jetzt rechnet immer der Pi: Mac und PC schicken
# ihre eigenen, frischen Zeilen mit und zeigen genau das, was der Pi daraus ausrechnet. Ist der Pi nicht erreichbar,
# rechnet das Gerät selbst und sagt das dazu.
REMOTE_TTL = 5.0
REMOTE_FAIL_TTL = 30.0
_remote_cache: dict[tuple[int, str, int], tuple[float, dict | None, str]] = {}


def own_rows(core: "Core", month: str, days: int) -> list[dict]:
    """Die Zeilen dieses Geräts, die der Pi für die Anzeige braucht."""
    node = _node(core)
    return [r for r in _rows_for(core, month, days) if r["node"] == node]


def shared_summary(core: "Core", month: str | None = None, days: int = 30) -> dict:
    """Wie :func:`summary`, auf Mac und PC aber vom Pi gerechnet – damit alle Geräte dieselben Beträge zeigen."""
    month = month or month_key()
    try:
        client = core.sync.is_client()
    except Exception:  # noqa: BLE001 – ohne Abgleich rechnet dieses Gerät
        client = False
    if not client:
        return {**summary(core, month, days), "source": "hier"}
    key = (id(core), month, days)
    hit = _remote_cache.get(key)
    if hit and time.monotonic() < hit[0]:
        data, error = hit[1], hit[2]
    else:
        data, error = None, ""
        try:
            data = core.sync.remote("POST", "/api/sync/verbrauch",
                                    {"month": month, "days": days, "rows": own_rows(core, month, days)}, timeout=4.0)
            if not isinstance(data, dict) or "total_eur" not in data:
                raise ValueError("unerwartete Antwort")
        except Exception as exc:  # noqa: BLE001 – Pi weg oder ältere Version: dann rechnet dieses Gerät
            data, error = None, str(exc)[:200] or exc.__class__.__name__
        _remote_cache[key] = (time.monotonic() + (REMOTE_TTL if data else REMOTE_FAIL_TTL), data, error)
    if data:
        # Das Budget gleicht sich ohnehin ab – gerade hier geändert, gilt es sofort (der Pi kennt es in Sekunden)
        limit = budget(core)
        total = float(data.get("total_eur") or 0)
        return {**data, "source": "pi", "mode": core.get("ai_mode"), "budget_eur": limit,
                "budget_percent": round(total / limit * 100, 1) if limit else None,
                "budget_action": core.get("usage_budget_action") or "warnen"}
    return {**summary(core, month, days), "source": "lokal", "hub_error": error}


def forget_remote() -> None:
    """Nach einer Änderung (Budget, Preise) sofort frisch vom Pi holen."""
    _remote_cache.clear()


def as_text(data: dict) -> str:
    """Kurzfassung für Telegram und den Chat."""
    lines = [f"Verbrauch & Kosten – {data['month_label']}",
             f"Kosten: {euro(data['total_eur'])} bei {data['calls']} KI-Aufrufen "
             f"({tokens_label(data['cloud_tokens'])} Tokens über die API)."]
    if data["budget_eur"]:
        lines.append(f"Budget: {euro(data['budget_eur'])} – {data['budget_percent']:.0f} % verbraucht.")
    if data["forecast_eur"] is not None:
        lines.append(f"Hochrechnung bis Monatsende: etwa {euro(data['forecast_eur'])}.")
    if data["local_tokens"]:
        lines.append(f"Lokal erledigt: {tokens_label(data['local_tokens'])} Tokens – bei Mistral wären das etwa "
                     f"{euro(data['saved_eur'])} gewesen.")
    if data["providers"]:
        lines.append("Nach Anbieter: " + ", ".join(f"{p['label']} {euro(p['eur'])}" for p in data["providers"][:4]))
    paid_areas = [a for a in data["areas"] if a["eur"] > 0]
    if paid_areas:
        lines.append("Nach Bereich: " + ", ".join(f"{a['label']} {euro(a['eur'])}" for a in paid_areas[:5]))
    if data["models"]:
        top = data["models"][0]
        if top["eur"] > 0:
            lines.append(f"Teuerstes Modell: {top['label']} ({euro(top['eur'])}).")
    lines.append("Beträge sind Näherungen nach Listenpreisen.")
    return "\n".join(lines)


def set_budget(core: "Core", user: dict, amount: float | None = None, action: str | None = None,
               prices: dict | None = None) -> dict:
    if amount is not None:
        if amount < 0 or amount > 1_000_000:
            raise ValueError("Das Budget muss zwischen 0 und 1.000.000 € liegen (0 = kein Budget).")
        core.set("usage_budget_eur", f"{amount:.2f}", user["id"])
        core.set("usage_budget_warned", "", user["id"])  # neue Grenze: Warnungen neu zählen
        check_budget(core)
    if action is not None:
        if action not in ("warnen", "lokal"):
            raise ValueError("Bei Erreichen: „warnen“ oder „lokal“.")
        core.set("usage_budget_action", action, user["id"])
    if prices is not None:
        clean = {}
        for model, pair in prices.items():
            model = str(model).strip().lower()[:80]
            if not model:
                continue
            try:
                pin, pout = float(pair[0]), float(pair[1])
            except (TypeError, ValueError, IndexError):
                raise ValueError(f"Preis für {model}: zwei Zahlen (Eingabe, Ausgabe) in € je 1 Mio. Tokens.")
            if pin < 0 or pout < 0 or pin > 1000 or pout > 1000:
                raise ValueError(f"Preis für {model} liegt außerhalb von 0 bis 1000 €.")
            clean[model] = [round(pin, 4), round(pout, 4)]
        core.set("usage_prices", json.dumps(clean), user["id"])
    core.audit("verbrauch_einstellung", f"Budget {core.get('usage_budget_eur')} €, {core.get('usage_budget_action')}",
               user)
    forget_remote()
    return shared_summary(core)

