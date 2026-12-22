"""Konnektoren und Wallets im Chat (Grundregel: jede Funktion auch im Chat und über Telegram).

* ``konnektor``: Konnektoren auflisten, prüfen und ihre Aktionen ausführen. Zugangsdaten setzt ``tresor/connectors.py``
  ein – das Modell sieht sie nie, und anlegen/ändern geht nur in der Oberfläche (Passwörter gingen sonst an den
  KI-Anbieter). Schreibende Aktionen fragen vorher zurück, solange „Vor dem Senden nachfragen“ an ist.
* ``wallet``: Wallets ansehen (Kontostand, Ausgaben, Grenzen, Verlauf) und zahlen. Jede Zahlung läuft durch die
  Geldsperre (``tresor/geldsperre.py``). Gesperrte Wallets fehlen in der Liste der zahlbaren; Grenzen ändern, Sperren
  aufheben und den Notaus ausschalten kann das Werkzeug nicht – das geht nur in der Oberfläche mit Passwort.
  Den Notaus EINschalten darf jeder Admin auch im Chat („Stopp, keine Zahlungen mehr!“).
"""
from __future__ import annotations

from ..tresor import connectors, geldsperre, vault, wallets
from .tools import _STR, Tool, ToolContext, _obj


def _usable_connectors(ctx: ToolContext) -> list[dict]:
    rows = ctx.core.db.q("SELECT * FROM connectors ORDER BY name COLLATE NOCASE")
    if ctx.agent_connectors is not None:  # KI-Mitarbeiter mit zugeteilten Konnektoren: nur diese
        rows = [r for r in rows if r["id"] in ctx.agent_connectors]
    return [r for r in rows if not connectors.may_use(r, ctx.user, ctx.channel)]


def _connectors_available(ctx: ToolContext) -> bool:
    return bool(_usable_connectors(ctx))


async def konnektor(ctx: ToolContext, aktion: str = "liste", konnektor: str = "", befehl: str = "",
                    werte: dict | None = None, bestaetigung: bool | None = None) -> dict:
    link = f"{ctx.core.base_url()}/#/skills"
    usable = _usable_connectors(ctx)
    if aktion == "liste":
        return {"konnektoren": connectors.describe_for_model(ctx.core, usable),
                "hinweis": "Ausführen mit aktion=ausfuehren, konnektor=Name, befehl=Aktions-ID, werte={…}. Neue "
                           "Konnektoren verbindet ein Admin unter Skills → Konnektoren (Zugangsdaten nie im Chat).",
                "link": link}
    row = connectors.find(ctx.core, konnektor) if konnektor else (usable[0] if len(usable) == 1 else None)
    if not row:
        return {"fehler": f"Keinen Konnektor „{konnektor}“ gefunden.", "verfuegbar": [r["name"] for r in usable]}
    if ctx.agent_connectors is not None and row["id"] not in ctx.agent_connectors:
        return {"fehler": f"„{row['name']}“ ist diesem KI-Mitarbeiter nicht zugeteilt.",
                "verfuegbar": [r["name"] for r in usable]}
    why = connectors.may_use(row, ctx.user, ctx.channel)
    if why:
        return {"fehler": why}
    if aktion == "pruefen":
        if ctx.user.get("role") != "admin":
            return {"fehler": "Prüfen dürfen nur Admins."}
        return await connectors.check(ctx.core, ctx.user, row)
    if aktion != "ausfuehren":
        return {"fehler": "Unbekannte Aktion. Möglich: liste, ausfuehren, pruefen."}
    spec = connectors.CATALOG_BY_TYPE.get(row["type"])
    try:
        action = connectors.action_of(spec, befehl)
    except connectors.ConnectorError as exc:
        return {"fehler": str(exc)}
    import json

    if row["confirm_writes"] and connectors.is_write(spec, action, werte or {}, json.loads(row["config"] or "{}")):
        from .control import _confirm

        shown = ", ".join(f"{k}: {str(v)[:120]}" for k, v in (werte or {}).items())
        ask = _confirm(ctx, "konnektor", {"k": row["id"], "b": action["id"], "w": werte or {}},
                       f"Soll ich mit „{row['name']}“ „{action['label']}“ ausführen ({shown})", bestaetigung)
        if ask:
            return ask
    try:
        return await connectors.run(ctx.core, ctx.user, row, action["id"], werte or {}, ctx.channel)
    except (connectors.ConnectorError, vault.VaultError) as exc:
        return {"fehler": str(exc)}


def _wallets_for(ctx: ToolContext) -> list[dict]:
    if ctx.user.get("role") != "admin":
        return []
    rows = ctx.core.db.q("SELECT * FROM wallets ORDER BY created_at")
    if ctx.channel == "telegram":
        rows = [r for r in rows if r["telegram"]]
    return rows


def _wallet_available(ctx: ToolContext) -> bool:
    return bool(_wallets_for(ctx))


def _brief(ctx: ToolContext, row: dict) -> dict:
    use = geldsperre.usage(ctx.core, row)
    lim = use["grenzen"]
    return {"wallet": row["name"], "art": wallets.KINDS.get(row["kind"]), "netz": wallets.NETWORKS.get(row["network"], {}).get("name", row["network"]),
            "adresse": row["address"], "zahlen_moeglich": row["kind"] != "beobachten" and row["enabled"] and not row["locked"]
            and not geldsperre.notaus(ctx.core),
            **({"gesperrt": row["lock_reason"] or True} if row["locked"] else {}),
            "ausgegeben_eur": {"heute": use["heute"], "monat": use["monat"]},
            "grenzen_eur": {"je_zahlung": lim["pro_zahlung"], "tag": lim["pro_tag"], "monat": lim["pro_monat"],
                            **({"gesamt": lim["gesamt"]} if lim["gesamt"] else {}), "freigabe_ab": lim["freigabe_ab"]},
            **({"nur_an": [e["name"] or e["adresse"] for e in lim["empfaenger"]]} if lim["nur_empfaenger"] else {})}


async def wallet(ctx: ToolContext, aktion: str = "liste", wallet: str = "", betrag: str = "", waehrung: str = "",
                 empfaenger: str = "", empfaenger_name: str = "", zweck: str = "", bestaetigung: bool | None = None) -> dict:
    rows = _wallets_for(ctx)
    link = f"{ctx.core.base_url()}/#/skills/geld"
    if aktion == "notaus":
        geldsperre.set_notaus(ctx.core, True, ctx.user)
        return {"ok": True, "hinweis": "Geld-Notaus ist an: keine Wallet zahlt mehr. Ausschalten nur in der Oberfläche "
                                       "mit Passwort.", "link": link}
    if aktion == "liste":
        return {"wallets": [_brief(ctx, r) for r in rows], "notaus": geldsperre.notaus(ctx.core), "link": link}
    row = wallets.find(ctx.core, wallet) if wallet else None
    if not wallet:
        # Ohne Namen: die einzige Wallet, die gerade zahlen kann (bzw. die einzige überhaupt).
        ready = [r for r in rows if r["kind"] != "beobachten" and r["enabled"] and not r["locked"]]
        pick = ready if aktion == "zahlen" else rows
        row = pick[0] if len(pick) == 1 else (rows[0] if len(rows) == 1 else None)
    if not row or row["id"] not in {r["id"] for r in rows}:
        return {"fehler": f"Keine Wallet „{wallet}“ gefunden." if wallet else "Welche Wallet?",
                "wallets": [r["name"] for r in rows]}
    if aktion == "kontostand":
        return {**_brief(ctx, row), "kontostand": await wallets.balance(ctx.core, row)}
    if aktion == "verlauf":
        return {"wallet": row["name"], "verlauf": [{"betrag": f"{e['amount']} {e['asset']}", "eur": e["amount_eur"],
                                                    "an": e["recipient"], "zweck": e["purpose"], "status": e["status"],
                                                    "notiz": e["note"]} for e in wallets.history(ctx.core, row, 20)]}
    if aktion != "zahlen":
        return {"fehler": "Unbekannte Aktion. Möglich: liste, kontostand, verlauf, zahlen, notaus."}
    if ctx.channel == "auftrag":
        return {"fehler": "In geplanten Aufträgen zahlt Ægis nie – frag den Nutzer mit notify_user."}
    try:
        geldsperre.check_server(ctx.core)
        value, asset, eur = await wallets.quote(ctx.core, row, betrag, waehrung)
    except (wallets.WalletError, geldsperre.SpendBlocked) as exc:
        return {"fehler": str(exc)}
    if eur is None:  # ohne Euro-Wert keine Prüfung – also gar nicht erst nachfragen
        return {"fehler": "Der aktuelle Kurs ist nicht abrufbar – ohne Euro-Wert prüft die Geldsperre nicht, also zahlt "
                          "Ægis nicht. Später noch einmal versuchen."}
    if geldsperre.needs_confirmation(row, eur):
        from .control import _confirm

        ask = _confirm(ctx, "wallet_zahlen", {"w": row["id"], "b": str(value), "a": asset, "e": empfaenger.strip()},
                       f"Soll ich aus „{row['name']}“ {value.normalize()} {asset}"
                       + (f" (~{geldsperre._eur(eur)} €)" if eur is not None else "") + f" an {empfaenger_name or empfaenger} zahlen"
                       + (f" – Zweck: {zweck}" if zweck else ""), bestaetigung)
        if ask:
            return ask
    try:
        return await wallets.pay(ctx.core, ctx.user, row, amount=value, asset=asset, recipient=empfaenger,
                                 recipient_name=empfaenger_name, purpose=zweck, channel=ctx.channel)
    except geldsperre.SpendBlocked as exc:
        return {"fehler": str(exc), "gesperrt": exc.locked, "link": link}
    except wallets.WalletError as exc:
        return {"fehler": str(exc)}


TRESOR_TOOLS: list[Tool] = [
    Tool("konnektor", "Konnektor verwenden",
         "Verbundene Dienste nutzen (Gmail, E-Mail, Slack, Discord, Notion, GitHub, Todoist, Trello, Home Assistant, "
         "Kalender, Airtable, HubSpot, Shopify, Stripe, Webhooks, eigene APIs). aktion=liste zeigt die Konnektoren mit "
         "ihren Befehlen und Werten; aktion=ausfuehren mit konnektor, befehl und werte. Zugangsdaten setzt Ægis selbst "
         "ein. Fragt das Werkzeug zurück, stelle die Frage und rufe es nach dem „Ja“ mit bestaetigung=true erneut auf.",
         _obj({"aktion": {"type": "string", "enum": ["liste", "ausfuehren", "pruefen"]},
               "konnektor": {**_STR, "description": "Name des Konnektors, z. B. „Gmail“"},
               "befehl": {**_STR, "description": "ID der Aktion aus der Liste, z. B. „posteingang“"},
               "werte": {"type": "object", "description": "Werte der Aktion, z. B. {\"anzahl\": 5}"},
               "bestaetigung": {"type": "boolean"}}, ["aktion"]),
         konnektor, "Konnektoren", available=_connectors_available),
    Tool("wallet", "Wallet & Konto",
         "Ægis' eigene Wallets und Konten: aktion=liste (Ausgaben und Grenzen), kontostand, verlauf, zahlen (wallet, "
         "betrag, waehrung z. B. USDC/ETH/EUR, empfaenger = Adresse oder IBAN, empfaenger_name, zweck), notaus (sperrt "
         "sofort alle Zahlungen). Die Geldsperre prüft jede Zahlung im Code; wird eine Grenze gerissen, sperrt sie die "
         "Wallet. Grenzen und Sperren kann nur ein Admin in der Oberfläche ändern – versuche es nie über Umwege.",
         _obj({"aktion": {"type": "string", "enum": ["liste", "kontostand", "verlauf", "zahlen", "notaus"]},
               "wallet": _STR, "betrag": {**_STR, "description": "z. B. „5“ oder „12,50“"},
               "waehrung": _STR, "empfaenger": _STR, "empfaenger_name": _STR, "zweck": _STR,
               "bestaetigung": {"type": "boolean"}}, ["aktion"]),
         wallet, "Geld", available=_wallet_available),
]
