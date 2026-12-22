"""Kaufen und Verkaufen: Papierhandel (simuliert, mit Gebühren und Schlupf) und echter Handel.

* ``Papier`` – füllt zum Marktpreis plus Schlupf und Netzgebühr. Honeypots lassen sich nicht verkaufen, nach einem Rug
  Pull ist fast nichts mehr da – genau wie in echt. So zeigt der Papierhandel ehrlich, was die Einstellungen bringen.
* ``EchtSolana`` – tauscht über Jupiter (SOL ↔ Token). Vor jedem Kauf ``geldsperre.authorize`` (Grenzen der Wallet,
  Bruch → Sperre), erst danach holt der Code den Schlüssel aus dem Tresor; ``solana.sign_serialized`` unterschreibt nur
  Transaktionen, deren Zahler diese Wallet ist. Verkäufe gehen über ``authorize_exit`` (zählen nicht als Ausgabe).
* ``EchtBoerse`` – Marktorder bei Kraken/Binance, ebenfalls erst nach der Geldsperre.
"""
from __future__ import annotations

import asyncio
import random
from decimal import Decimal

import httpx

from ..core import Core
from ..tresor import geldsperre, solana, wallets

SOL_MINT = solana.SOL_MINT


class TradeError(Exception):
    pass


# --- Jupiter ---------------------------------------------------------------------------------------------------------
def _jup_headers(core: Core) -> dict:
    key = core.get("trading_jupiter_api_key")
    return {"x-api-key": key} if key else {}


async def jupiter_quote(core: Core, input_mint: str, output_mint: str, amount: int, slippage_bps: int = 300) -> dict:
    base = (core.get("trading_jupiter_url") or "https://api.jup.ag/swap/v1").rstrip("/")
    async with httpx.AsyncClient(timeout=10, transport=core.http_transport) as client:
        response = await client.get(f"{base}/quote", headers=_jup_headers(core),
                                    params={"inputMint": input_mint, "outputMint": output_mint, "amount": str(amount),
                                            "slippageBps": str(slippage_bps), "restrictIntermediateTokens": "true"})
    if response.status_code in (401, 403):
        raise httpx.HTTPError("Jupiter verlangt einen API-Schlüssel (Einstellungen → Schlüssel & Zugänge → Trading).")
    data = response.json() if response.content else {}
    if response.status_code >= 400 or data.get("error"):
        raise TradeError(f"Jupiter: {data.get('error') or response.status_code}")
    return data


async def jupiter_swap_tx(core: Core, quote: dict, owner: str, priority_lamports: int) -> str:
    base = (core.get("trading_jupiter_url") or "https://api.jup.ag/swap/v1").rstrip("/")
    async with httpx.AsyncClient(timeout=15, transport=core.http_transport) as client:
        response = await client.post(f"{base}/swap", headers=_jup_headers(core),
                                     json={"quoteResponse": quote, "userPublicKey": owner, "wrapAndUnwrapSol": True,
                                           "dynamicComputeUnitLimit": True,
                                           "prioritizationFeeLamports": priority_lamports})
    data = response.json() if response.content else {}
    if response.status_code >= 400 or not data.get("swapTransaction"):
        raise TradeError(f"Jupiter: {data.get('error') or 'kein Tausch möglich'}")
    return data["swapTransaction"]


# --- PumpPortal (Bonding Curve direkt) --------------------------------------------------------------------------------
PUMPPORTAL = "https://pumpportal.fun/api/trade-local"


async def pumpportal_tx(core: Core, owner: str, action: str, mint: str, amount: str, in_sol: bool, slippage_pct: float,
                        priority_sol: float) -> str:
    """Fertige, unsignierte Transaktion für Kauf/Verkauf auf der Pump.fun-Kurve (oder PumpSwap, ``pool=auto``).

    Ein Aufruf statt Angebot + Tausch bei Jupiter – spart eine Runde. Ægis unterschreibt lokal (``sign_serialized``
    prüft, dass nur diese Wallet zahlt) und sendet über die eigene RPC-Adresse."""
    import base64

    async with httpx.AsyncClient(timeout=8, transport=core.http_transport) as client:
        response = await client.post(PUMPPORTAL, data={
            "publicKey": owner, "action": action, "mint": mint, "amount": amount,
            "denominatedInSol": "true" if in_sol else "false", "slippage": str(int(round(slippage_pct))),
            "priorityFee": f"{priority_sol:.6f}", "pool": "auto"})
    if response.status_code != 200 or not response.content:
        raise TradeError(f"PumpPortal: {response.text[:120] or response.status_code}")
    return base64.b64encode(response.content).decode()


# --- Papier ----------------------------------------------------------------------------------------------------------
class Papier:
    """Papierhandel. Im Übungsmarkt (``markt.sim``) füllt er auf der echten Kurve: Die Transaktion landet erst nach der
    Sende-Zeit (Prioritätsgebühr → Blöcke), der eigene Kauf bewegt den Kurs, Schlupf über der Grenze lässt die
    Transaktion scheitern, ein Teil landet gar nicht (Netz voll). Im echten Markt: Marktpreis plus Schlupf."""
    echt = False
    SWAP_FEE = 0.01  # Handelsgebühr der Pools/Plattformen (Pump.fun, Raydium) – rund 1 % je Kauf und Verkauf

    def __init__(self, markt, cfg: dict, seed: int = 1):
        self.markt, self.cfg = markt, cfg
        self.rng = random.Random(seed)
        self.sol_usd = getattr(markt, "sol_usd", 180.0)
        self.tempo: dict | None = None

    def _fee(self) -> float:
        return (self.cfg["prioritaet_sol"] + self.cfg.get("jito_tip_sol", 0.0) + 0.000005) * self.sol_usd

    async def kaufen(self, token: dict, usd: float, ts: float) -> dict:
        if getattr(self.markt, "sim", False):
            return self._kaufen_kurve(token, usd, ts)
        price = await self.markt.preis(token["mint"], ts)
        if not price:
            raise TradeError("Kein Kurs.")
        slip = self.rng.uniform(0.2, max(self.cfg["slippage_pct"], 0.3)) / 100
        fee = self._fee() + usd * self.SWAP_FEE
        fill = price * (1 + slip)
        qty = max(usd - fee, 0) / fill
        return {"menge": qty, "preis": fill, "gebuehr_usd": fee, "tx": f"papier-{int(ts)}-{self.rng.randint(1000, 9999)}"}

    def _landet(self, ts: float) -> float:
        tempo = self.tempo or {"senden_s": 0.95, "fehlquote": 0.1}
        if self.rng.random() < tempo["fehlquote"]:
            raise TradeError("Transaktion nicht gelandet (Netz voll, Prioritätsgebühr zu niedrig).")
        return ts + tempo["senden_s"]

    def _kaufen_kurve(self, token: dict, usd: float, ts: float) -> dict:
        net = self._fee()
        sol = max(usd - net, 0) / self.sol_usd
        seen = token.get("preis_usd") or 0
        t_exec = self._landet(ts)
        tokens, fee = self.markt.fill_kauf(token["mint"], t_exec, sol)
        if tokens <= 0:
            raise TradeError("Kauf ergab keine Token.")
        paid = sol * (1 - fee) * self.sol_usd / tokens
        if seen and paid > seen * (1 + self.cfg["slippage_pct"] / 100):
            raise TradeError(f"Schlupf zu groß: Kurs schon {(paid / seen - 1) * 100:+.0f} % über dem gesehenen – "
                             f"Transaktion abgebrochen (Grenze {self.cfg['slippage_pct']:g} %).")
        return {"menge": tokens, "preis": usd / tokens, "gebuehr_usd": net + sol * fee * self.sol_usd,
                "tx": f"papier-{int(t_exec)}-{self.rng.randint(1000, 9999)}", "ts": t_exec}

    async def verkaufen(self, position: dict, menge: float, ts: float) -> dict:
        mint = position["mint"]
        if hasattr(self.markt, "verkaufbar") and not self.markt.verkaufbar(mint):
            raise TradeError("Verkauf nicht möglich (Honeypot).")
        if getattr(self.markt, "sim", False):
            seen = await self.markt.preis(mint, ts) or 0.0
            t_exec = self._landet(ts)
            sol, fee = self.markt.fill_verkauf(mint, t_exec, menge)
            got = sol * self.sol_usd
            limit = max(self.cfg["slippage_pct"] * 3, 20.0)  # Verkäufe mit weiterer Grenze: raus kommt vor billig
            if seen and menge and got / (1 - fee) / menge < seen * (1 - limit / 100):
                raise TradeError(f"Schlupf beim Verkauf über {limit:g} % – nächster Versuch gleich.")
            net = self._fee()
            return {"erloes_usd": max(got - net, 0.0), "preis": got / menge if menge else 0.0,
                    "gebuehr_usd": net + got / (1 - fee) * fee, "tx": f"papier-{int(t_exec)}-{self.rng.randint(1000, 9999)}",
                    "ts": t_exec}
        price = await self.markt.preis(mint, ts) or 0.0
        if not self.markt.liquide(mint, ts):
            price *= 0.05  # Topf abgezogen: kaum noch etwas zu holen
        slip = self.rng.uniform(0.2, max(self.cfg["slippage_pct"], 0.3)) / 100
        fill = price * (1 - slip)
        fee = self._fee() + menge * fill * self.SWAP_FEE
        return {"erloes_usd": max(menge * fill - fee, 0.0), "preis": fill, "gebuehr_usd": fee,
                "tx": f"papier-{int(ts)}-{self.rng.randint(1000, 9999)}"}


# --- Echt: Solana über Jupiter -----------------------------------------------------------------------------------------
class EchtSolana:
    echt = True

    def __init__(self, core: Core, wallet: dict, markt, cfg: dict, user: dict | None = None):
        if wallet["kind"] != "solana":
            raise TradeError("Für frische Meme-Coins braucht der Sniper eine Solana-Wallet.")
        self.core, self.wallet, self.markt, self.cfg, self.user = core, wallet, markt, cfg, user

    async def _sol_usd(self) -> float:
        usd_per_eur = await wallets.eur_price(self.core, "USDC")
        sol_eur = await wallets.eur_price(self.core, "SOL")
        if not usd_per_eur or not sol_eur:
            raise TradeError("Kein SOL-Kurs – ohne Kurs prüft die Geldsperre nicht, also kauft Ægis nicht.")
        return sol_eur / usd_per_eur

    async def _confirm(self, signature: str) -> bool:
        for _ in range(60):  # alle 0,4 s (ein Block) nachsehen, höchstens ~24 s
            await asyncio.sleep(0.4)
            try:
                res = await wallets.sol_rpc(self.core, self.wallet, "getSignatureStatuses", [[signature]])
            except (wallets.WalletError, httpx.HTTPError):
                continue
            status = ((res or {}).get("value") or [None])[0]
            if status and status.get("err"):
                return False
            if status and status.get("confirmationStatus") in ("confirmed", "finalized"):
                return True
        return False

    async def kaufen(self, token: dict, usd: float, ts: float) -> dict:
        sol_usd = await self._sol_usd()
        usdc_eur = await wallets.eur_price(self.core, "USDC")
        eur = round(usd * usdc_eur, 2) if usdc_eur else None
        lamports = int(usd / sol_usd * solana.LAMPORTS)
        reservation = await geldsperre.authorize(self.core, self.wallet, amount=str(solana.from_lamports(lamports)),
                                                 asset="SOL", eur=eur, recipient=token["mint"],
                                                 purpose=f"Trading: Kauf {token.get('symbol', '')}", channel="trading",
                                                 user=self.user)
        kurve = token.get("phase") in ("kurve", "pumpswap") and str(token["mint"]).endswith("pump")
        quote: dict = {}
        try:
            if kurve:  # Pump.fun: direkt über PumpPortal (eine Runde, auch auf der Bonding Curve)
                tx = await pumpportal_tx(self.core, self.wallet["address"], "buy", token["mint"],
                                         f"{lamports / solana.LAMPORTS:.9f}", True, self.cfg["slippage_pct"],
                                         self.cfg["prioritaet_sol"] + self.cfg.get("jito_tip_sol", 0.0))
            else:
                quote = await jupiter_quote(self.core, SOL_MINT, token["mint"], lamports, int(self.cfg["slippage_pct"] * 100))
                tx = await jupiter_swap_tx(self.core, quote, self.wallet["address"],
                                           int(self.cfg["prioritaet_sol"] * solana.LAMPORTS))
            seed = await wallets.sol_seed(self.core, self.wallet, "trading-kauf")
            signed, signature = solana.sign_serialized(seed, tx)
            del seed
            await wallets.sol_send(self.core, self.wallet, signed)
        except (TradeError, solana.SolanaError, wallets.WalletError, KeyError, ValueError) as exc:
            geldsperre.settle(self.core, reservation, False, note=str(exc))
            raise TradeError(str(exc)) from exc
        except httpx.HTTPError as exc:
            self.core.db.x("UPDATE wallet_ledger SET status = 'unklar', note = ? WHERE id = ?", (str(exc)[:300], reservation.id))
            raise TradeError("Verbindung brach beim Kauf ab – Ergebnis unklar, zählt gegen die Grenzen.") from exc
        ok = await self._confirm(signature)
        geldsperre.settle(self.core, reservation, ok, tx=signature, note="" if ok else "nicht bestätigt")
        if not ok:
            raise TradeError("Kauf nicht bestätigt (Netz überlastet oder Schlupf zu groß).")
        decimals = int(quote.get("outputDecimals") or 6) if "outputDecimals" in quote else 6
        qty = int(quote.get("outAmount") or 0) / 10 ** decimals
        if kurve or not qty:
            qty = await self._bestand(token["mint"]) or (usd * 0.98 / token["preis_usd"] if token.get("preis_usd") else 0)
        price = usd / qty if qty else (token.get("preis_usd") or 0)
        return {"menge": qty, "preis": price, "gebuehr_usd": self.cfg["prioritaet_sol"] * sol_usd, "tx": signature,
                "roh_menge": int(quote.get("outAmount") or 0)}

    async def _bestand(self, mint: str) -> float:
        """Token-Bestand der Wallet nach dem Kauf (bei PumpPortal gibt es vorher kein Angebot mit Menge)."""
        try:
            res = await wallets.sol_rpc(self.core, self.wallet, "getTokenAccountsByOwner",
                                        [self.wallet["address"], {"mint": mint}, {"encoding": "jsonParsed"}])
        except (wallets.WalletError, httpx.HTTPError):
            return 0.0
        total = 0.0
        for acc in (res or {}).get("value", []):
            info = (((acc.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
            total += float(((info.get("tokenAmount") or {}).get("uiAmountString")) or 0)
        return total

    async def verkaufen(self, position: dict, menge: float, ts: float) -> dict:
        import json

        meta = json.loads(position.get("kette") or "{}") if position.get("kette") else {}
        if str(position["mint"]).endswith("pump") and meta.get("phase"):
            return await self._verkaufen_pump(position, menge)
        sol_usd = await self._sol_usd()
        share = menge / position["menge"] if position["menge"] else 1.0
        raw_total = int(round(position["menge"] * 10 ** 6))  # Pump.fun-Token haben 6 Nachkommastellen
        raw = max(1, int(raw_total * share))
        reservation = await geldsperre.authorize_exit(self.core, self.wallet, amount=str(menge), asset=position["symbol"],
                                                      purpose=f"Trading: Verkauf {position['symbol']}", channel="trading",
                                                      user=self.user)
        try:
            quote = await jupiter_quote(self.core, position["mint"], SOL_MINT, raw, int(self.cfg["slippage_pct"] * 100) * 2)
            tx = await jupiter_swap_tx(self.core, quote, self.wallet["address"],
                                       int(self.cfg["prioritaet_sol"] * solana.LAMPORTS))
            seed = await wallets.sol_seed(self.core, self.wallet, "trading-verkauf")
            signed, signature = solana.sign_serialized(seed, tx)
            del seed
            await wallets.sol_send(self.core, self.wallet, signed)
        except (TradeError, solana.SolanaError, wallets.WalletError, httpx.HTTPError, KeyError, ValueError) as exc:
            geldsperre.settle_exit(self.core, reservation, False, note=str(exc))
            raise TradeError(str(exc)) from exc
        ok = await self._confirm(signature)
        geldsperre.settle_exit(self.core, reservation, ok, tx=signature, note="" if ok else "nicht bestätigt")
        if not ok:
            raise TradeError("Verkauf nicht bestätigt.")
        got = int(quote.get("outAmount") or 0) / solana.LAMPORTS * sol_usd
        return {"erloes_usd": got, "preis": got / menge if menge else 0, "gebuehr_usd": self.cfg["prioritaet_sol"] * sol_usd,
                "tx": signature}


async def _pump_sell(self: EchtSolana, position: dict, menge: float) -> dict:
    sol_usd = await self._sol_usd()
    all_of_it = menge >= position["rest"] * 0.999
    before = await self._sol_balance()
    reservation = await geldsperre.authorize_exit(self.core, self.wallet, amount=str(menge), asset=position["symbol"],
                                                  purpose=f"Trading: Verkauf {position['symbol']}", channel="trading",
                                                  user=self.user)
    try:
        tx = await pumpportal_tx(self.core, self.wallet["address"], "sell", position["mint"],
                                 "100%" if all_of_it else f"{menge:.6f}", False,
                                 max(self.cfg["slippage_pct"] * 3, 20.0),
                                 self.cfg["prioritaet_sol"] + self.cfg.get("jito_tip_sol", 0.0))
        seed = await wallets.sol_seed(self.core, self.wallet, "trading-verkauf")
        signed, signature = solana.sign_serialized(seed, tx)
        del seed
        await wallets.sol_send(self.core, self.wallet, signed)
    except (TradeError, solana.SolanaError, wallets.WalletError, httpx.HTTPError, KeyError, ValueError) as exc:
        geldsperre.settle_exit(self.core, reservation, False, note=str(exc))
        raise TradeError(str(exc)) from exc
    ok = await self._confirm(signature)
    geldsperre.settle_exit(self.core, reservation, ok, tx=signature, note="" if ok else "nicht bestätigt")
    if not ok:
        raise TradeError("Verkauf nicht bestätigt.")
    after = await self._sol_balance()
    got = max(after - before, 0.0) * sol_usd
    return {"erloes_usd": got, "preis": got / menge if menge else 0, "gebuehr_usd": self.cfg["prioritaet_sol"] * sol_usd,
            "tx": signature}


async def _sol_balance(self: EchtSolana) -> float:
    try:
        res = await wallets.sol_rpc(self.core, self.wallet, "getBalance", [self.wallet["address"], {"commitment": "confirmed"}])
        return int(res["value"]) / solana.LAMPORTS
    except (wallets.WalletError, httpx.HTTPError, KeyError, TypeError):
        return 0.0


EchtSolana._verkaufen_pump = _pump_sell
EchtSolana._sol_balance = _sol_balance


# --- Echt: Börse -----------------------------------------------------------------------------------------------------
class EchtBoerse:
    echt = True

    def __init__(self, core: Core, wallet: dict, cfg: dict, user: dict | None = None):
        from ..tresor import boerse

        if wallet["kind"] != "boerse":
            raise TradeError("Kein Börsenkonto.")
        self.core, self.wallet, self.cfg, self.user = core, wallet, cfg, user
        self.client = boerse.client(core, wallet)

    async def kaufen(self, token: dict, usd: float, ts: float) -> dict:
        usdc_eur = await wallets.eur_price(self.core, "USDC")
        reservation = await geldsperre.authorize(self.core, self.wallet, amount=f"{usd:.2f}", asset="USD",
                                                 eur=round(usd * usdc_eur, 2) if usdc_eur else None,
                                                 recipient=token["mint"], purpose=f"Trading: Kauf {token['mint']}",
                                                 channel="trading", user=self.user)
        try:
            res = await self.client.buy(token["mint"], Decimal(str(usd)))
        except Exception as exc:  # noqa: BLE001 – Börse lehnt ab, Netz weg …
            geldsperre.settle(self.core, reservation, False, note=str(exc))
            raise TradeError(str(exc)) from exc
        geldsperre.settle(self.core, reservation, True, tx=res["id"])
        return {"menge": float(res["menge"]), "preis": float(res["preis"]), "gebuehr_usd": usd * 0.0026, "tx": res["id"]}

    async def verkaufen(self, position: dict, menge: float, ts: float) -> dict:
        reservation = await geldsperre.authorize_exit(self.core, self.wallet, amount=str(menge), asset=position["symbol"],
                                                      purpose=f"Trading: Verkauf {position['symbol']}", channel="trading",
                                                      user=self.user)
        try:
            res = await self.client.sell(position["mint"], Decimal(str(menge)).quantize(Decimal("0.00000001")))
        except Exception as exc:  # noqa: BLE001
            geldsperre.settle_exit(self.core, reservation, False, note=str(exc))
            raise TradeError(str(exc)) from exc
        geldsperre.settle_exit(self.core, reservation, True, tx=res["id"])
        got = float(res["erloes"])
        return {"erloes_usd": got * (1 - 0.0026), "preis": float(res["preis"]), "gebuehr_usd": got * 0.0026, "tx": res["id"]}
