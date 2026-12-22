"""Ketten-Scan: Hängen die Käufer eines Coins zusammen? (0.78.0)

Coins, in denen viele Wallets stecken, die sich schon öfter gegenseitig Geld geschickt haben, gelten als schlecht.

Genau das ist die stärkste bekannte Rug-Warnung: Wer 30 % oder mehr des Angebots über verbundene Wallets hält, lässt
den Coin fast immer fallen (Auswertung von 720 Coins: 1 % überlebt statt 16 %). Bundle-Prüfer schauen meist nur auf
den Erstellungsblock – „unbündelte“ Starts, bei denen frische Wallets Sekunden bis Minuten später kaufen, sehen sie
nicht. Darum verbindet dieser Scan Wallets über Geldflüsse:

* **Gleicher Geldgeber** – die erste SOL-Überweisung kam von derselben Adresse (direkt oder über eine Zwischen-Wallet).
  Börsen und Dienste befüllen Millionen Wallets; solche Sammeladressen verbinden nichts (``service``).
* **Hin- und Herschieben** – SOL-Überweisungen zwischen den Haltern selbst (Wash Trading, Umschichten).
* **Entwickler** – eine Wallet, die vom Entwickler befüllt wurde oder ihm Geld schickte, gehört zu ihm.
* **Frische Wallets** – erst kurz vor dem Start angelegt.

Gleicher Code für Übungsmarkt und echten Markt: ``markt.halter()`` liefert die größten Halter, ``markt.wallet_info()``
die Geldflüsse einer Wallet (im echten Markt per Solana-RPC, Ergebnisse werden zwischengespeichert – Geldgeber
ändern sich nie). Ergebnis: Cluster mit Anteil, größter verbundener Anteil, Überweisungen untereinander.
"""
from __future__ import annotations

import asyncio
from typing import Any


class _Union:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, a: str) -> str:
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def join(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


async def scannen(markt, mint: str, ts: float, ersteller: str = "", n: int = 20, start_ts: float | None = None,
                  parallel: int = 8) -> dict[str, Any]:
    """Die ``n`` größten Halter auf Verbindungen prüfen. Fehlen Ketten-Daten, steht ``vollstaendig=False`` im Ergebnis
    (die Scam-Prüfung wertet das als unbekannt = nicht bestanden, wenn der Scan Pflicht ist)."""
    holders = await markt.halter(mint, ts, n)
    if not holders:
        return {"vollstaendig": False, "halter": 0, "cluster": [], "cluster_pct": None, "verbunden_pct": None,
                "wash": 0, "frisch_pct": None, "dev_verbunden_pct": None}
    sem = asyncio.Semaphore(parallel)

    async def info(addr: str) -> dict:
        async with sem:
            try:
                return await markt.wallet_info(addr)
            except Exception:  # noqa: BLE001 – eine fehlende Wallet macht den Scan unvollständig, nicht kaputt
                return {"adresse": addr, "fehler": True}
    infos = await asyncio.gather(*(info(h["adresse"]) for h in holders))
    return auswerten(holders, list(infos), ersteller, start_ts)


def auswerten(holders: list[dict], infos: list[dict], ersteller: str = "", start_ts: float | None = None) -> dict[str, Any]:
    """Der eigentliche Scan ohne Netz: Halter + Geldflüsse → Verbünde (auch für den Trainingsdatensatz)."""
    if not holders:
        return {"vollstaendig": False, "halter": 0, "cluster": [], "cluster_pct": None, "verbunden_pct": None,
                "wash": 0, "frisch_pct": None, "dev_verbunden_pct": None}
    by_addr = {h["adresse"]: h for h in holders}
    uf = _Union()
    funders: dict[str, list[str]] = {}
    wash = 0
    missing = 0
    fresh = 0.0
    total = sum(h["anteil_pct"] for h in holders) or 1.0
    for h, item in zip(holders, infos):
        addr = h["adresse"]
        uf.find(addr)
        if item.get("fehler"):
            missing += 1
            continue
        for key in ("funder", "funder_funder"):
            funder = item.get(key) or ""
            if not funder or (key == "funder" and item.get("funder_service")):
                continue
            if key == "funder_funder" and (item.get("funder_service") or item.get("funder_funder_service")
                                           or not item.get("funder")):
                continue
            funders.setdefault(funder, []).append(addr)
            if funder in by_addr:
                uf.join(funder, addr)
            if ersteller and funder == ersteller:
                uf.join(ersteller, addr)
        for other in item.get("transfers") or []:
            if other in by_addr:
                uf.join(addr, other)
                if addr < other:
                    wash += 1
            if ersteller and other == ersteller:
                uf.join(ersteller, addr)
        created = item.get("erstellt")
        if start_ts is not None and created is not None and created >= start_ts - 86400:
            fresh += h["anteil_pct"]
    for funder, addrs in funders.items():
        for other in addrs[1:]:
            uf.join(addrs[0], other)
    groups: dict[str, list[str]] = {}
    for addr in by_addr:
        groups.setdefault(uf.find(addr), []).append(addr)
    dev_root = uf.find(ersteller) if ersteller else None
    clusters = []
    for root, addrs in groups.items():
        if len(addrs) < 2 and root != dev_root:
            continue
        share = sum(by_addr[a]["anteil_pct"] for a in addrs)
        clusters.append({"wallets": len(addrs), "anteil_pct": round(share, 2), "adressen": addrs[:12],
                         "entwickler": bool(dev_root and root == dev_root)})
    clusters.sort(key=lambda c: c["anteil_pct"], reverse=True)
    linked = [c for c in clusters if c["wallets"] >= 2]
    return {"vollstaendig": missing == 0, "halter": len(holders), "fehlend": missing,
            "cluster": clusters[:6],
            "cluster_pct": round(linked[0]["anteil_pct"], 2) if linked else 0.0,
            "verbunden_pct": round(sum(c["anteil_pct"] for c in linked), 2),
            "dev_verbunden_pct": round(next((c["anteil_pct"] for c in clusters if c["entwickler"]), 0.0), 2),
            "wash": wash, "frisch_pct": round(fresh / total * 100, 1) if start_ts is not None else None,
            "top10_pct": round(sum(h["anteil_pct"] for h in holders[:10]), 2),
            "dev_pct": round(by_addr[ersteller]["anteil_pct"], 2) if ersteller in by_addr else 0.0}


def kurz(scan: dict) -> str:
    if not scan or scan.get("cluster_pct") is None:
        return "Ketten-Scan: keine Daten"
    parts = [f"größter Cluster {scan['cluster_pct']:.0f} %"]
    if scan.get("verbunden_pct"):
        parts.append(f"verbunden {scan['verbunden_pct']:.0f} %")
    if scan.get("wash"):
        parts.append(f"{scan['wash']}× Geld untereinander")
    if scan.get("frisch_pct") is not None:
        parts.append(f"frische Wallets {scan['frisch_pct']:.0f} %")
    return "Ketten-Scan: " + ", ".join(parts)
