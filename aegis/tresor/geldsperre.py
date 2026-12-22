"""Geldsperre (2026-12-10).

Jede Zahlung aus einer Wallet oder einem Konto geht durch ``authorize()`` – vorher gibt der Tresor den Schlüssel nicht
heraus (``wallets.pay``). Die Prüfung läuft im Code des Servers, nicht im Sprachmodell:

* Grenzen je Wallet: je Zahlung, je Tag, je Monat (Kalendermonat), insgesamt, höchstens N Zahlungen je Stunde,
  optional nur an hinterlegte Empfänger. Gezählt wird in Euro (Kurs zum Zeitpunkt der Zahlung) über alle
  ausgeführten UND gerade laufenden Zahlungen.
* Würde eine Zahlung eine Grenze reißen, wird sie abgelehnt UND die Wallet gesperrt (``locked = 1``). Eine gesperrte
  Wallet verschwindet aus den Werkzeugen des Agenten, ``authorize`` lehnt alles ab, und der Schlüssel bleibt im Tresor.
  Entsperren kann nur ein Admin in der Oberfläche mit seinem Anmeldepasswort – nie über Chat oder Telegram.
* Notaus (``geld_notaus``): sperrt sofort jede Zahlung aller Wallets. Einschalten darf jeder Admin (auch im Chat),
  ausschalten nur in der Oberfläche mit Passwort.
* Kein Kurs (Kursdienst nicht erreichbar)? Dann keine Zahlung – lieber zu vorsichtig (fail closed).
* Zahlungen führt nur der Server (Pi) aus. Mac und PC gleichen ihre Daten ab und könnten sonst parallel ausgeben,
  bevor der jeweils andere davon weiß.
* Über einer Freigabe-Grenze fragt das Werkzeug zurück (``control._confirm``), Ægis zahlt erst nach dem „Ja“.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import secrets
from dataclasses import dataclass

from ..core import Core
from ..db import now

DEFAULT_LIMITS = {
    "pro_zahlung": 25.0,     # € je einzelne Zahlung
    "pro_tag": 50.0,         # € je Kalendertag
    "pro_monat": 200.0,      # € je Kalendermonat
    "gesamt": 0.0,           # € seit Anlage (0 = keine Grenze)
    "pro_stunde_anzahl": 5,  # Zahlungen je Stunde
    "freigabe_ab": 10.0,     # ab diesem Betrag fragt Ægis vorher nach (0 = immer)
    "nur_empfaenger": False,
    "empfaenger": [],        # [{"name": …, "adresse": …}]
}
HARD_MAX = 100_000.0  # niemand stellt aus Versehen eine Million ein
_lock = asyncio.Lock()


def _eur(value: float) -> str:
    """12.5 → „12,50“ (deutsche Schreibweise in Meldungen)."""
    return f"{float(value):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


class SpendBlocked(Exception):
    """Zahlung abgelehnt. ``locked``: die Wallet wurde dabei gesperrt."""

    def __init__(self, message: str, locked: bool = False):
        super().__init__(message)
        self.locked = locked


@dataclass
class Reservation:
    id: str
    wallet_id: str
    amount_eur: float


def limits_of(wallet: dict) -> dict:
    try:
        raw = json.loads(wallet.get("limits") or "{}")
    except (TypeError, ValueError):
        raw = {}
    return {**DEFAULT_LIMITS, **(raw if isinstance(raw, dict) else {})}


def clean_limits(raw: dict | None) -> dict:
    raw = raw or {}
    out = dict(DEFAULT_LIMITS)
    for key in ("pro_zahlung", "pro_tag", "pro_monat", "gesamt", "freigabe_ab"):
        if key in raw and raw[key] not in (None, ""):
            value = float(raw[key])
            if value < 0 or value > HARD_MAX:
                raise ValueError(f"„{key}“ muss zwischen 0 und {HARD_MAX:,.0f} € liegen.".replace(",", "."))
            out[key] = round(value, 2)
    if raw.get("pro_stunde_anzahl") not in (None, ""):
        out["pro_stunde_anzahl"] = max(1, min(int(raw["pro_stunde_anzahl"]), 1000))
    out["nur_empfaenger"] = bool(raw.get("nur_empfaenger", False))
    people = []
    for item in raw.get("empfaenger") or []:
        address = str((item or {}).get("adresse") or "").strip()
        if address:
            people.append({"name": str(item.get("name") or "").strip()[:80], "adresse": address[:120]})
    out["empfaenger"] = people[:200]
    if out["pro_zahlung"] <= 0 or out["pro_tag"] <= 0 or out["pro_monat"] <= 0:
        raise ValueError("Grenzen je Zahlung, Tag und Monat müssen größer als 0 € sein – ganz ausschalten geht über "
                         "„Wallet aus“.")
    return out


def notaus(core: Core) -> bool:
    return core.get("geld_notaus") == "an"


def set_notaus(core: Core, on: bool, user: dict | None = None) -> None:
    core.set("geld_notaus", "an" if on else "aus", (user or {}).get("id"))
    core.audit("geld_notaus", "eingeschaltet – alle Zahlungen gesperrt" if on else "ausgeschaltet", user)


def _day_start(t: float) -> float:
    d = dt.datetime.fromtimestamp(t)
    return dt.datetime(d.year, d.month, d.day).timestamp()


def _month_start(t: float) -> float:
    d = dt.datetime.fromtimestamp(t)
    return dt.datetime(d.year, d.month, 1).timestamp()


def spent(core: Core, wallet_id: str, since: float = 0.0) -> float:
    return float(core.db.val("SELECT coalesce(sum(amount_eur), 0) FROM wallet_ledger WHERE wallet_id = ? AND ts >= ? "
                             "AND status IN ('ausgefuehrt', 'laeuft', 'unklar')", (wallet_id, since)) or 0)


def usage(core: Core, wallet: dict) -> dict:
    t = now()
    limits = limits_of(wallet)
    return {"heute": round(spent(core, wallet["id"], _day_start(t)), 2),
            "monat": round(spent(core, wallet["id"], _month_start(t)), 2),
            "gesamt": round(spent(core, wallet["id"]), 2),
            "stunde_anzahl": int(core.db.val("SELECT count(*) FROM wallet_ledger WHERE wallet_id = ? AND ts >= ? AND "
                                             "status IN ('ausgefuehrt', 'laeuft', 'unklar')", (wallet["id"], t - 3600)) or 0),
            "grenzen": limits}


def lock_wallet(core: Core, wallet: dict, reason: str, user: dict | None = None) -> None:
    core.db.x("UPDATE wallets SET locked = 1, lock_reason = ?, locked_at = ? WHERE id = ?", (reason, now(), wallet["id"]))
    core.audit("geldsperre", f"{wallet['name']} gesperrt: {reason}", user)
    for admin in core.db.q("SELECT id FROM users WHERE role = 'admin' AND active = 1"):
        try:
            core.notify(admin["id"], f"Geldsperre: „{wallet['name']}“ ist gesperrt. {reason} Entsperren nur unter "
                                     "Skills → Geld mit deinem Passwort.", "#/skills/wallet/" + wallet["id"],
                        title="Ægis – Geldsperre")
        except Exception:  # noqa: BLE001 – Mitteilung ist nett, die Sperre zählt
            pass


def unlock_wallet(core: Core, wallet: dict, user: dict) -> None:
    core.db.x("UPDATE wallets SET locked = 0, lock_reason = '', locked_at = 0 WHERE id = ?", (wallet["id"],))
    core.audit("geldsperre_aufgehoben", wallet["name"], user)


def _ledger(core: Core, wallet: dict, status: str, amount: str, asset: str, eur: float, recipient: str, purpose: str,
            channel: str, user: dict | None, note: str = "") -> str:
    entry_id = secrets.token_hex(8)
    core.db.x("INSERT INTO wallet_ledger(id, wallet_id, ts, amount, asset, amount_eur, recipient, purpose, status, "
              "channel, user_id, note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (entry_id, wallet["id"], now(), str(amount), asset, round(eur, 2), recipient[:200], purpose[:300], status,
               channel, (user or {}).get("id"), note[:500]))
    return entry_id


def check_server(core: Core) -> None:
    sync = getattr(core, "sync", None)
    if sync is not None and sync.is_client():
        raise SpendBlocked("Zahlungen führt nur der Ægis-Server (Pi) aus – auf diesem Gerät nicht, damit nie zwei "
                           "Geräte gleichzeitig ausgeben. Frag Ægis über das iPhone, die Web-Oberfläche des Pi oder "
                           "Telegram.")


async def authorize(core: Core, wallet: dict, *, amount: str, asset: str, eur: float | None, recipient: str,
                    purpose: str, channel: str, user: dict | None) -> Reservation:
    """Prüft alle Grenzen und reserviert den Betrag. Danach ``settle()`` mit dem Ergebnis aufrufen."""
    async with _lock:
        check_server(core)
        fresh = core.db.one("SELECT * FROM wallets WHERE id = ?", (wallet["id"],)) or wallet
        if notaus(core):
            _ledger(core, fresh, "abgelehnt", amount, asset, eur or 0, recipient, purpose, channel, user, "Notaus")
            raise SpendBlocked("Der Geld-Notaus ist eingeschaltet – alle Zahlungen sind gesperrt.")
        if not fresh["enabled"]:
            raise SpendBlocked(f"„{fresh['name']}“ ist ausgeschaltet.")
        if fresh["locked"]:
            _ledger(core, fresh, "abgelehnt", amount, asset, eur or 0, recipient, purpose, channel, user, "gesperrt")
            raise SpendBlocked(f"„{fresh['name']}“ ist durch die Geldsperre gesperrt ({fresh['lock_reason']}). Nur ein "
                               "Admin kann sie in der Oberfläche mit Passwort aufheben.", locked=True)
        if eur is None:
            _ledger(core, fresh, "abgelehnt", amount, asset, 0, recipient, purpose, channel, user, "kein Kurs")
            raise SpendBlocked("Der aktuelle Kurs ist nicht abrufbar – ohne Euro-Wert prüft die Geldsperre nicht, also "
                               "zahlt Ægis nicht. Später noch einmal versuchen.")
        limits = limits_of(fresh)
        if limits["nur_empfaenger"]:
            allowed = {e["adresse"].lower().replace(" ", "") for e in limits["empfaenger"]}
            if recipient.lower().replace(" ", "") not in allowed:
                _ledger(core, fresh, "abgelehnt", amount, asset, eur, recipient, purpose, channel, user,
                        "Empfänger nicht freigegeben")
                raise SpendBlocked("Dieser Empfänger steht nicht auf der Liste der erlaubten Empfänger. Ein Admin kann "
                                   "ihn unter Skills → Geld hinzufügen.")
        t = now()
        use = usage(core, fresh)
        breach = ""
        if eur > limits["pro_zahlung"]:
            breach = f"Zahlung über {_eur(eur)} € > Grenze je Zahlung {_eur(limits['pro_zahlung'])} €."
        elif use["heute"] + eur > limits["pro_tag"]:
            breach = f"Heute schon {_eur(use['heute'])} € + {_eur(eur)} € > Tagesgrenze {_eur(limits['pro_tag'])} €."
        elif use["monat"] + eur > limits["pro_monat"]:
            breach = f"Diesen Monat schon {_eur(use['monat'])} € + {_eur(eur)} € > Monatsgrenze {_eur(limits['pro_monat'])} €."
        elif limits["gesamt"] and use["gesamt"] + eur > limits["gesamt"]:
            breach = f"Insgesamt schon {_eur(use['gesamt'])} € + {_eur(eur)} € > Gesamtgrenze {_eur(limits['gesamt'])} €."
        elif use["stunde_anzahl"] + 1 > limits["pro_stunde_anzahl"]:
            breach = f"Mehr als {limits['pro_stunde_anzahl']} Zahlungen in einer Stunde."
        if breach:
            _ledger(core, fresh, "gesperrt", amount, asset, eur, recipient, purpose, channel, user, breach)
            lock_wallet(core, fresh, breach, user)
            raise SpendBlocked(f"Geldsperre ausgelöst: {breach} Die Wallet „{fresh['name']}“ ist jetzt gesperrt; "
                               "nur ein Admin kann sie mit Passwort wieder freigeben.", locked=True)
        entry = _ledger(core, fresh, "laeuft", amount, asset, eur, recipient, purpose, channel, user)
        del t
        return Reservation(entry, fresh["id"], eur)


def settle(core: Core, reservation: Reservation, ok: bool, tx: str = "", note: str = "") -> None:
    core.db.x("UPDATE wallet_ledger SET status = ?, tx = ?, note = ? WHERE id = ?",
              ("ausgefuehrt" if ok else "fehler", tx, note[:500], reservation.id))


def needs_confirmation(wallet: dict, eur: float | None) -> bool:
    limits = limits_of(wallet)
    return eur is None or limits["freigabe_ab"] <= 0 or eur >= limits["freigabe_ab"]


async def authorize_exit(core: Core, wallet: dict, *, amount: str, asset: str, purpose: str, channel: str,
                         user: dict | None) -> Reservation:
    """Verkauf einer gehaltenen Position zurück in SOL/USD (Trading-Seite). Gibt kein Geld aus und zählt deshalb nicht
    gegen die Grenzen – auch eine durch die Geldsperre gesperrte Wallet darf so Risiko abbauen. Der Notaus stoppt
    trotzdem alles, und gezahlt wird nur auf dem Server."""
    async with _lock:
        check_server(core)
        fresh = core.db.one("SELECT * FROM wallets WHERE id = ?", (wallet["id"],)) or wallet
        if notaus(core):
            raise SpendBlocked("Der Geld-Notaus ist eingeschaltet – auch Verkäufe warten, bis du ihn ausschaltest.")
        if not fresh["enabled"]:
            raise SpendBlocked(f"„{fresh['name']}“ ist ausgeschaltet.")
        entry = _ledger(core, fresh, "verkauf", amount, asset, 0, "eigene Wallet", purpose, channel, user)
        return Reservation(entry, fresh["id"], 0.0)


def settle_exit(core: Core, reservation: Reservation, ok: bool, tx: str = "", note: str = "") -> None:
    """Wie ``settle``, aber der Eintrag bleibt ein Verkauf (zählt weder als Ausgabe noch als Zahlung je Stunde)."""
    core.db.x("UPDATE wallet_ledger SET status = ?, tx = ?, note = ? WHERE id = ?",
              ("verkauf" if ok else "fehler", tx, note[:500], reservation.id))
