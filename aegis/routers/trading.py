"""Trading-Seite (2026-12-10): Sniper für Meme-Coins mit Grenzen, Graphen, Probeläufen und Freischaltung.

Nur Admins. Lockern (mehr Einsatz/Budget, weniger Filter, andere Wallet) braucht den entsperrten Tresor; echten Handel
freischalten braucht zusätzlich das Passwort noch einmal und das Wort „ECHT“. Senken, Stoppen und zurück zum
Papierhandel gehen immer sofort.
"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..core import Core
from ..deps import client_ip, get_core, require_admin
from ..security import verify_password
from ..tresor import geldsperre, wallets
from ..trading import einstellungen, engine, kette, ki, markt, optimieren, scam, sim, wale
from .tresor import _unlocked_until

router = APIRouter(prefix="/api/trading", tags=["trading"])


def _models(core: Core) -> list[dict]:
    from ..llm import chat_models

    try:
        return [{"id": f"{m['provider']}:{m['model']}", "label": m.get("label") or m["model"], "group": m.get("group", ""),
                 "local": bool(m.get("local"))} for m in chat_models(core)]
    except Exception:  # noqa: BLE001 – Liste ist nett, aber nicht nötig
        return []


def _wallets(core: Core) -> list[dict]:
    rows = core.db.q("SELECT * FROM wallets WHERE kind IN ('solana', 'boerse') ORDER BY created_at")
    return [wallets.public(core, r) for r in rows]


@router.get("")
def overview(request: Request, lauf: str = "", admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    cfg = einstellungen.load(core)
    svc = engine.service(core)
    chosen = lauf or engine.lauf_id(cfg)
    runs = core.db.q("SELECT id, art, name, ts, start_usd, ergebnis FROM trading_laeufe ORDER BY ts DESC LIMIT 30")
    import json

    for run in runs:
        run["ergebnis"] = json.loads(run["ergebnis"] or "{}")
    return {"einstellungen": cfg, "standard": einstellungen.DEFAULTS, "hart": einstellungen.HARD,
            "echt_frei": einstellungen.echt_frei(core), "notaus": geldsperre.notaus(core),
            "status": {"aktiv": cfg["aktiv"], "fehler": svc.fehler, "letzter_schritt": svc.letzter_schritt,
                       "lauf": engine.lauf_id(cfg), "server": not core.sync.is_client()},
            "laeufe": runs, "wallets": _wallets(core), "modelle": _models(core), "empfehlung": ki.EMPFEHLUNG,
            "tresor_offen": bool(_unlocked_until(core, request)), "daten": engine.overview_payload(core, chosen, cfg),
            "tempo": sim.tempo(cfg, "stream", cfg["ki_an"]), "tempo_ohne_ki": sim.tempo(cfg, "stream", False),
            "strom": _strom_status(core), "abweichungen": einstellungen.abweichungen(cfg), "suche": einstellungen.SUCHE,
            "optimierung": optimieren.stand(core), "wale": wale.liste(core, chosen, 60)}


def _strom_status(core: Core) -> dict:
    from ..trading import strom

    on = (core.get("trading_strom") or "an").strip().lower() not in ("aus", "0", "nein", "off")
    return {"an": on, **(strom.strom().status() if strom._strom else {"verbunden": False, "ereignisse": 0, "coins": 0})}


def _apply(core: Core, request: Request, admin: dict, old: dict, new: dict, what: str) -> dict:
    why = einstellungen.looser(old, new)
    if why and not _unlocked_until(core, request):
        raise HTTPException(423, "Diese Werte lockern Regeln (" + ", ".join(why[:4]) + ") – dafür den Tresor mit "
                                 "deinem Passwort entsperren.")
    einstellungen.save(core, new, admin)
    core.audit("trading_einstellungen", f"{what}" + (f" (gelockert: {', '.join(why)})" if why else ""), admin)
    return {"einstellungen": new, "gelockert": why}


@router.post("/empfohlen")
def use_recommended(request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Die Werte aus der Parameter-Suche übernehmen. Grenzen, Wallet und Modus bleiben, wie sie sind."""
    old = einstellungen.load(core)
    return _apply(core, request, admin, old, einstellungen.empfohlen(old), "empfohlene Werte übernommen")


class SucheBody(BaseModel):
    versuche: int = 40


@router.get("/optimieren")
def search_state(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    return optimieren.stand(core)


@router.post("/optimieren")
async def search_start(body: SucheBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Parameter-Suche im Hintergrund: Training auf 3 Übungsmärkten, Prüfung der Besten auf 4 frischen."""
    try:
        state = optimieren.starten(core, einstellungen.load(core), body.versuche)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    core.audit("trading_suche", f"{body.versuche} Versuche", admin)
    return state


@router.post("/optimieren/uebernehmen")
def search_apply(request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    res = optimieren.stand(core).get("ergebnis")
    if not res:
        raise HTTPException(409, "Es gibt noch kein Ergebnis der Parameter-Suche.")
    old = einstellungen.load(core)
    return _apply(core, request, admin, old, optimieren.uebernehmen(old, res), "Ergebnis der Parameter-Suche übernommen")


class WalBody(BaseModel):
    status: str  # folgen_hand | beobachten | gesperrt_hand
    lauf: str = ""


@router.put("/wale/{adresse}")
def set_whale(adresse: str, body: WalBody, request: Request, admin: dict = Depends(require_admin),
              core: Core = Depends(get_core)):
    """Wal-Radar: einer Wallet folgen (deren Käufe sind dann Kaufsignale), beobachten oder sperren.
    Folgen lockert (mehr Käufe) und braucht den entsperrten Tresor; entfolgen und sperren gehen immer."""
    from ..tresor import solana

    if not solana.valid_address(adresse) and not adresse.isalnum():
        raise HTTPException(422, "Das ist keine Wallet-Adresse.")
    if body.status not in ("folgen_hand", "beobachten", "gesperrt_hand"):
        raise HTTPException(422, "Status muss folgen_hand, beobachten oder gesperrt_hand sein.")
    if body.status == "folgen_hand" and not _unlocked_until(core, request):
        raise HTTPException(423, "Einer Wallet folgen heißt mitkaufen – dafür den Tresor entsperren.")
    lauf = body.lauf or engine.lauf_id(einstellungen.load(core))
    wale.setzen(core, lauf, adresse, body.status)
    core.audit("trading_wal", f"{wale.kurz(adresse)} → {body.status}", admin)
    return {"ok": True, "wale": wale.liste(core, lauf, 60)}


class SettingsBody(BaseModel):
    werte: dict


@router.put("/einstellungen")
def save_settings(body: SettingsBody, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    old = einstellungen.load(core)
    try:
        new = einstellungen.clean(body.werte, old)
    except einstellungen.SettingsError as exc:
        raise HTTPException(422, str(exc)) from exc
    if new["handel"] == "echt" and not einstellungen.echt_frei(core):
        raise HTTPException(409, "Echter Handel ist noch nicht freigeschaltet – unten „Echten Handel freischalten“.")
    if new["wallet_id"] and not core.db.one("SELECT 1 FROM wallets WHERE id = ? AND kind IN ('solana', 'boerse')",
                                            (new["wallet_id"],)):
        raise HTTPException(422, "Diese Wallet gibt es nicht (oder es ist keine Solana-Wallet bzw. kein Börsenkonto).")
    why = einstellungen.looser(old, new)
    if why and not _unlocked_until(core, request):
        raise HTTPException(423, "Grenzen lockern geht nur mit deinem Anmeldepasswort (Tresor entsperren).")
    einstellungen.save(core, new, admin)
    core.audit("trading_einstellungen", ("gelockert: " + ", ".join(why)) if why else "gespeichert", admin)
    return {"einstellungen": new}


@router.post("/start")
def start(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    cfg = einstellungen.load(core)
    if cfg["handel"] == "echt" and not einstellungen.echt_frei(core):
        raise HTTPException(409, "Echter Handel ist nicht freigeschaltet.")
    cfg["aktiv"] = True
    einstellungen.save(core, cfg, admin)
    core.audit("trading_start", engine.lauf_name(engine.lauf_id(cfg)), admin)
    return {"aktiv": True}


@router.post("/stopp")
def stop(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    cfg = einstellungen.load(core)
    cfg["aktiv"] = False
    einstellungen.save(core, cfg, admin)
    core.audit("trading_stopp", "", admin)
    return {"aktiv": False}


class EchtBody(BaseModel):
    password: str
    bestaetigung: str


@router.post("/echt")
def unlock_real(body: EchtBody, request: Request, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Echten Handel freischalten: Tresor entsperrt + Passwort + „ECHT“ + Wallet mit Grenzen."""
    if not _unlocked_until(core, request):
        raise HTTPException(423, "Bitte zuerst den Tresor mit deinem Passwort entsperren.")
    if not verify_password(admin["password_hash"], body.password):
        core.audit("trading_echt_abgelehnt", "falsches Passwort", admin, client_ip(request))
        raise HTTPException(403, "Das Passwort stimmt nicht.")
    if body.bestaetigung.strip().upper() != "ECHT":
        raise HTTPException(422, "Bitte zur Bestätigung ECHT eintippen.")
    cfg = einstellungen.load(core)
    wallet = core.db.one("SELECT * FROM wallets WHERE id = ?", (cfg["wallet_id"],)) if cfg["wallet_id"] else None
    if not wallet or wallet["kind"] not in ("solana", "boerse"):
        raise HTTPException(422, "Erst eine Solana-Wallet oder ein Börsenkonto wählen (Skills → Geld → Wallet anlegen).")
    if wallet["locked"] or not wallet["enabled"]:
        raise HTTPException(409, "Die gewählte Wallet ist gesperrt oder ausgeschaltet.")
    einstellungen.set_echt(core, True, admin)
    cfg["handel"] = "echt"
    cfg["aktiv"] = False  # nach dem Freischalten startet der Nutzer selbst
    einstellungen.save(core, cfg, admin)
    return {"echt_frei": True}


@router.delete("/echt")
def lock_real(admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    einstellungen.set_echt(core, False, admin)
    cfg = einstellungen.load(core)
    cfg["handel"] = "papier"
    einstellungen.save(core, cfg, admin)
    return {"echt_frei": False}


class ProbeBody(BaseModel):
    stunden: float = 24
    seed: int = 7
    mit_ki: bool = False
    name: str = ""
    werte: dict | None = None  # andere Grenzen nur für diesen Probelauf (z. B. zum Vergleichen)


@router.post("/probelauf")
async def probe(body: ProbeBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    cfg = einstellungen.load(core)
    if body.werte:
        try:
            cfg = einstellungen.clean(body.werte, cfg)
        except einstellungen.SettingsError as exc:
            raise HTTPException(422, str(exc)) from exc
    hours = max(1.0, min(body.stunden, 24 * 7))
    started = time.time()
    result = await engine.probelauf(core, cfg, hours, body.seed, body.mit_ki, body.name.strip()[:80])
    result["dauer_s"] = round(time.time() - started, 1)
    core.audit("trading_probelauf", f"{hours:g} h, Startwert {body.seed}: {result['ergebnis_usd']:+.2f} $", admin)
    return result


@router.delete("/laeufe/{lauf}")
def delete_run(lauf: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    if lauf == "echt":
        raise HTTPException(409, "Der Verlauf des echten Handels bleibt erhalten.")
    if core.db.val("SELECT count(*) FROM trading_positionen WHERE lauf = ? AND status IN ('offen', 'festgesteckt')", (lauf,)):
        raise HTTPException(409, "Es sind noch Positionen offen – erst verkaufen oder den Sniper laufen lassen.")
    engine.loeschen(core, lauf)
    return {"ok": True}


@router.post("/positionen/{position_id}/verkaufen")
async def sell(position_id: str, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    try:
        fill = await engine.service(core).verkaufen(position_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(409, str(exc)) from exc
    if fill is None:
        raise HTTPException(409, "Die Position ist schon geschlossen – oder lässt sich gerade nicht verkaufen.")
    return {"ok": True, "erloes_usd": round(fill["erloes_usd"], 2)}


class CheckBody(BaseModel):
    mint: str


@router.post("/pruefen")
async def check(body: CheckBody, admin: dict = Depends(require_admin), core: Core = Depends(get_core)):
    """Einen Coin von Hand prüfen (Adresse des Tokens) – Scam-Prüfung mit den aktuellen Filtern."""
    from ..tresor import solana

    mint = body.mint.strip()
    if not solana.valid_address(mint):
        raise HTTPException(422, "Bitte die Token-Adresse (Mint, Base58) eintragen.")
    cfg = einstellungen.load(core)
    live = markt.LiveMarkt(core)
    token = await live.daten(mint, time.time())
    if not token:
        raise HTTPException(404, "DexScreener kennt diesen Token (noch) nicht – oder das Netz ist nicht erreichbar.")
    token = await live.sicherheit(token)
    token["verkaufbar"] = await live.verkaufstest(token)
    scan = None
    if cfg["filter"]["kette_scan"]:
        try:  # Ketten-Scan: größte Halter, gemeinsame Geldgeber, Überweisungen untereinander (Solana-RPC)
            scan = await asyncio.wait_for(kette.scannen(live, mint, time.time(), token.get("ersteller") or ""), 20)
            token["kette"] = scan
        except Exception:  # noqa: BLE001 – ohne Scan sagt die Prüfung „unbekannt“ und kauft nicht
            scan = None
    report = scam.pruefen(token, cfg["filter"])
    return {"token": token, "pruefung": report, "kurz": scam.kurz(report),
            "kette": kette.kurz(scan) if scan else ""}
