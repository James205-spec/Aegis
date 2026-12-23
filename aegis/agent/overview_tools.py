"""Überblick im Chat (Grundregel: jede Funktion auch im Chat): Verbrauch & Kosten mit Monatsbudget
(aegis/usage.py) und die Überall-Suche (aegis/search.py). Den Leitstand „Läuft gerade“ beantwortet ``status``
(aegis/agent/team_tools.py) über dasselbe Register (aegis/progress.py)."""
from __future__ import annotations

import asyncio

from .. import adresse3d, dashboard, farbwelt, feedback, search, sprache, usage, verkehrskameras, winter
from .tools import _STR, Tool, ToolContext, _obj

_GROUPS = ", ".join(search.GROUPS)


async def verbrauch(ctx: ToolContext, action: str = "anzeigen", monat: str = "", budget_eur: float | None = None,
                    bei_erreichen: str = "") -> dict:
    if ctx.user.get("role") != "admin":
        return {"fehler": "Verbrauch & Kosten sehen und einstellen dürfen nur Administratoren."}
    if action == "budget":
        if budget_eur is None and not bei_erreichen:
            return {"fehler": "Bitte ein Monatsbudget in Euro (0 = kein Budget) oder „warnen“/„lokal“ angeben."}
        try:
            data = await asyncio.to_thread(usage.set_budget, ctx.core, ctx.user, budget_eur, bei_erreichen or None)
        except ValueError as exc:
            return {"fehler": str(exc)}
        return {"ok": True, "budget": usage.euro(data["budget_eur"]) if data["budget_eur"] else "kein Budget",
                "bei_erreichen": "in den Lokal-Modus wechseln" if data["budget_action"] == "lokal" else "nur warnen",
                "bisher_im_monat": usage.euro(data["total_eur"]),
                "link": f"{ctx.core.base_url()}/#/verbrauch"}
    if monat and not (len(monat) == 7 and monat[4] == "-"):
        return {"fehler": "Monat im Format JJJJ-MM angeben, z. B. 2026-11."}
    data = await asyncio.to_thread(usage.shared_summary, ctx.core, monat or None)
    return {
        "zusammenfassung": usage.as_text(data),
        "kosten_eur": round(data["total_eur"], 2), "aufrufe": data["calls"],
        "budget_eur": data["budget_eur"] or None, "budget_prozent": data["budget_percent"],
        "hochrechnung_eur": data["forecast_eur"], "lokal_gespart_eur": round(data["saved_eur"], 2),
        "anbieter": [{"name": p["label"], "eur": round(p["eur"], 2)} for p in data["providers"]],
        "modelle": [{"name": m["label"], "eur": round(m["eur"], 3), "tokens": m["tokens_in"] + m["tokens_out"]}
                    for m in data["models"][:8]],
        "bereiche": [{"name": a["label"], "eur": round(a["eur"], 2)} for a in data["areas"]],
        "hinweis": "Beträge sind Näherungen nach Listenpreisen.",
        "link": f"{ctx.core.base_url()}/#/verbrauch",
    }


async def ueberall_suchen(ctx: ToolContext, query: str, bereiche: list[str] | None = None) -> dict:
    data = await search.asearch(ctx.core, ctx.user, query, bereiche or None)
    if not data["total"]:
        return {"treffer": [], "hinweis": f"Zu „{query}“ gibt es in Ægis nichts."}
    base = ctx.core.base_url()
    return {"anzahl": data["total"], "treffer": [
        {"bereich": g["label"], "titel": i["title"], "auszug": i["snippet"], "datum": i["date"], "info": i["hint"],
         "link": f"{base}/{i['link']}"} for g in data["groups"] for i in g["items"]]}


async def startseite(ctx: ToolContext, action: str = "anzeigen", widget: str = "", groesse: str = "",
                     vorlage: str = "", diagrammart: str = "", farbe: str = "", symbol: str = "",
                     farbwelt_name: str = "", adresse: str = "", sprache_name: str | None = None,
                     winter_modus: str = "") -> dict:
    if action == "adresse":
        return await _adresse(ctx, adresse)
    try:
        if action == "farbwelt":
            if farbwelt_name or farbe:
                farbwelt.set_world(ctx.core, ctx.user, farbwelt_name or farbe)
            data = farbwelt.listing(ctx.core, ctx.user)
            return {"ok": True, "farbwelten": farbwelt.as_text(data), "aktuell": data["current"],
                    "hinweis": "Die Oberfläche übernimmt die Farbwelt beim nächsten Öffnen oder Neuladen.",
                    "link": f"{ctx.core.base_url()}/#/profil"}
        if action == "sprache":
            if sprache_name is not None and sprache_name.strip():
                sprache.set_language(ctx.core, ctx.user, sprache_name)
            data = sprache.listing(ctx.core, ctx.user)
            return {"ok": True, "sprachen": sprache.as_text(data), "aktuell": data["current"] or "automatisch",
                    "hinweis": "Die Oberfläche wechselt beim nächsten Öffnen oder Neuladen.",
                    "link": f"{ctx.core.base_url()}/#/profil"}
        if action == "winter":
            if winter_modus.strip():
                winter.set_mode(ctx.core, ctx.user, winter_modus)
            return {"ok": True, "winter": winter.as_text(ctx.core, ctx.user), "aktuell": winter.get(ctx.core, ctx.user),
                    "hinweis": "Die Oberfläche übernimmt das beim nächsten Öffnen oder Neuladen.",
                    "link": f"{ctx.core.base_url()}/#/profil"}
        if action == "darstellung":
            found = dashboard.find_widget(widget)
            if found is None:
                return {"fehler": f"Kein Widget „{widget}“. Mit action=katalog siehst du alle."}
            if not (diagrammart or farbe or symbol):
                return {"widget": found.title, "diagrammarten": [v for _, v in found.variants],
                        "farben": list(dashboard.WIDGET_COLORS.values()) if found.variants else [],
                        "symbole": list(dashboard.WIDGET_ICONS)}
            data = dashboard.set_look(ctx.core, ctx.user, found.id, diagrammart or None, farbe or None,
                                      symbol or None)
            return {"ok": True, "startseite": dashboard.as_text(data), "link": f"{ctx.core.base_url()}/#/start"}
        if action == "anzeigen":
            data = dashboard.layout(ctx.core, ctx.user)
        elif action == "katalog":
            data = dashboard.layout(ctx.core, ctx.user)
            return {"widgets": [{"name": w["title"], "kennung": w["id"], "bereich": w["category"],
                                 "beschreibung": w["description"], "groessen": [dashboard.SIZE_LABELS[s] for s in w["sizes"]]}
                                 | ({"diagrammarten": [v["label"] for v in w["variants"]]} if w["variants"] else {})
                                for w in data["catalog"]],
                    "vorlagen": data["presets"], "link": f"{ctx.core.base_url()}/#/start?gestalten=1"}
        elif action == "vorlage":
            key = (vorlage or widget).strip().lower()
            key = next((p for p, v in dashboard.PRESETS.items() if key in (p, v["label"].lower())
                        or key and key in v["label"].lower()), key)
            data = dashboard.apply_preset(ctx.core, ctx.user, key)
        elif action == "zuruecksetzen":
            data = dashboard.reset(ctx.core, ctx.user)
        else:
            found = dashboard.find_widget(widget)
            if found is None:
                return {"fehler": f"Kein Widget „{widget}“. Mit action=katalog siehst du alle."}
            size = next((k for k, v in dashboard.SIZE_LABELS.items() if groesse and groesse.lower() in (k, v.lower())), "")
            if action == "hinzufuegen":
                data = dashboard.add(ctx.core, ctx.user, found.id, size, position=1)
            elif action == "entfernen":
                data = dashboard.remove(ctx.core, ctx.user, found.id)
            elif action == "groesse":
                items = dashboard.layout(ctx.core, ctx.user)["items"]
                hit = next((i for i in items if i["widget"] == found.id), None)
                if hit is None:
                    return {"fehler": f"„{found.title}“ steht nicht auf der Startseite."}
                if size not in found.sizes:
                    return {"fehler": f"Für „{found.title}“ gibt es: "
                                      + ", ".join(dashboard.SIZE_LABELS[s] for s in found.sizes)}
                hit["size"] = size
                data = dashboard.save(ctx.core, ctx.user, items)
            else:
                return {"fehler": "Unbekannte Aktion."}
    except (dashboard.DashboardError, farbwelt.FarbweltError, sprache.SpracheError,
            winter.WinterError) as exc:
        return {"fehler": str(exc)}
    return {"ok": True, "startseite": dashboard.as_text(data), "link": f"{ctx.core.base_url()}/#/start"}


async def _adresse(ctx: ToolContext, adresse: str) -> dict:
    """„Adresse in 3D“: baut das 3D-Modell einer beliebigen Adresse, zeigt es auf der Startseite und hängt es als Bild
    an die Antwort (im Web unter der Antwort, in Telegram als Foto)."""
    try:
        out = await adresse3d.build(ctx.core, ctx.user, adresse)
    except adresse3d.AdresseError as exc:
        return {"fehler": str(exc)}
    model = out["model"]
    on_start = any(i["widget"] == "firmensitz_3d" for i in dashboard.layout(ctx.core, ctx.user)["items"])
    if not on_start:
        try:
            dashboard.add(ctx.core, ctx.user, "firmensitz_3d", "", position=1)
            on_start = True
        except dashboard.DashboardError:
            pass
    try:
        png = await asyncio.to_thread(adresse3d.image, ctx.core, ctx.user, model["id"])
        stem = "".join(c if c.isalnum() or c in " -." else "_" for c in model["title"]).strip()[:60] or "Adresse"
        ctx.store_file(f"3D-Modell {stem}.png", "image/png", png)
        picture = True
    except Exception:  # noqa: BLE001 – ohne Bild geht die Antwort trotzdem raus
        picture = False
    return {"ok": True, "modell": adresse3d.as_text(model, out["note"]), "bild_angehaengt": picture,
            "auf_startseite": on_start, "link": f"{ctx.core.base_url()}/#/start"}


def _cam_file(cam: dict, kind: str, prefix: str) -> str:
    stem = "".join(c if c.isalnum() or c in " -." else "_" for c in cam["title"]).strip()[:60] or "Kamera"
    return f"{prefix} {stem}.{'png' if kind == 'image/png' else 'jpg'}"


async def kameras(ctx: ToolContext, ort: str = "", modus: str = "umkreis", umkreis_km: float | None = None,
                  auch_webcams: bool = True, bilder: int = 3, aktion: str = "suchen", nummer: int = 0) -> dict:
    """Öffentliche Verkehrskameras rund um eine Adresse oder in einem ganzen Ort – mit den aktuellen Bildern der
    nächsten Kameras als Anhang (im Web unter der Antwort, in Telegram als Foto). aktion=merkliste zeigt die gemerkten
    Kameras mit Livebild, aktion=merken merkt Kamera Nr. ``nummer`` der letzten Suche."""
    limit = max(0, min(int(bilder or 0), 5))
    try:
        if aktion == "merken":
            cam, items = verkehrskameras.favorite_number(ctx.core, ctx.user, nummer)
            return {"ok": True, "gemerkt": cam["title"], "merkliste": verkehrskameras.favorites_text(items),
                    "hinweis": "Erscheint im Startseiten-Widget „Lieblingskameras“ und in der Kamerawand."}
        if aktion == "merkliste":
            items = verkehrskameras.favorites(ctx.core, ctx.user)
            attached = 0
            for cam in items:
                if attached >= limit:
                    break
                if not cam.get("has_image"):
                    continue
                try:
                    data, kind = await verkehrskameras.fav_snapshot(ctx.core, ctx.user, cam["fav"])
                except verkehrskameras.KameraError:
                    continue
                ctx.store_file(_cam_file(cam, kind, "Gemerkt"), kind, data)
                attached += 1
            return {"ok": True, "merkliste": verkehrskameras.favorites_text(items), "anzahl": len(items),
                    "bilder_angehaengt": attached,
                    "link": f"{ctx.core.base_url()}/#/verkehrskameras?ansicht=merkliste"}
        if not (ort or "").strip():
            return {"fehler": "Bitte einen Ort angeben (Adresse, Stadt oder Dorf).",
                    "schnellwahl": [p["label"] for p in verkehrskameras.quick_picks(ctx.core)]}
        pick = verkehrskameras.pick_for(ctx.core, ort)
        if pick and umkreis_km is None:  # „Großraum München“ & Co. aus der Schnellwahl
            ort, modus, umkreis_km = pick["ort"], pick["modus"], pick["radius_km"]
        result = await verkehrskameras.search(ctx.core, ctx.user, ort, modus, umkreis_km, auch_webcams)
    except verkehrskameras.KameraError as exc:
        return {"fehler": str(exc)}
    attached = 0
    for cam in result["cameras"]:
        if attached >= limit:
            break
        if not cam.get("has_image"):
            continue
        try:
            data, kind = await verkehrskameras.snapshot(ctx.core, ctx.user, result["id"], cam["id"])
        except verkehrskameras.KameraError:
            continue
        ctx.store_file(_cam_file(cam, kind, f"Kamera {cam['n']}"), kind, data)
        attached += 1
    return {"ok": True, "kameras": verkehrskameras.as_text(result, 15), "anzahl": len(result["cameras"]),
            "bilder_angehaengt": attached,
            "link": f"{ctx.core.base_url()}/#/verkehrskameras?suche={result['id']}"}


async def iphone_widget(ctx: ToolContext, action: str = "anzeigen", login: str = "", groesse: str = "medium") -> dict:
    """iPhone widget of the Claude app (aegis/iphone_widget.py): current picture, allowed Tailscale logins."""
    from .. import iphone_widget as iw

    link = f"{ctx.core.base_url()}/#/profil/widget"
    if action == "freigeben":
        try:
            result = iw.allow(ctx.core, ctx.user, login)
        except iw.WidgetError as exc:
            return {"fehler": str(exc)}
        return {"ok": True, "freigegeben": result["login"], "link": link}
    if action == "entfernen":
        match = next((a for a in iw.access_list(ctx.core, ctx.user) if a["login"].lower() == login.lower()), None)
        if not match:
            return {"fehler": f"Für „{login}“ gibt es keine Freigabe."}
        iw.revoke(ctx.core, ctx.user, match["id"])
        return {"ok": True, "entfernt": match["login"], "link": link}
    try:
        png, data = await asyncio.to_thread(iw.picture, ctx.core, ctx.user, groesse)
    except iw.WidgetError as exc:
        return {"fehler": str(exc)}
    ctx.store_file("iPhone-Widget.png", "image/png", png)
    return {"widget": iw.as_text(data), "freigaben": [a["login"] for a in iw.access_list(ctx.core, ctx.user)],
            "bild_angehaengt": True, "link": link}


async def chat_feedback(ctx: ToolContext, action: str = "bewerten", bewertung: str = "",
                        bessere_antwort: str = "") -> dict:
    """Thumbs up/down by words (nightly list T1): rates the previous answer of this conversation."""
    if action == "uebersicht":
        data = feedback.overview(ctx.core, ctx.user)
        return {"feedback": feedback.as_text(data), "link": f"{ctx.core.base_url()}/#/labor"}
    last = feedback.last_answer(ctx.core, ctx.user, ctx.conversation_id or None, "" if ctx.conversation_id else ctx.channel)
    if not last:
        return {"fehler": "In diesem Gespräch gibt es noch keine Antwort, die sich bewerten ließe."}
    try:
        result = await asyncio.to_thread(feedback.rate, ctx.core, ctx.user, last["id"], bewertung, bessere_antwort,
                                         ctx.channel)
    except feedback.FeedbackError as exc:
        return {"fehler": str(exc)}
    return {"ok": True, "bewertung": result["rating"], "trainingsbeispiel": result["example"],
            "datensatz": result.get("dataset", ""), "hinweis": result.get("hinweis", "")}


OVERVIEW_TOOLS: list[Tool] = [
    Tool("chat_feedback", "Antwort bewerten (Training)",
         "Bewertet die vorige Antwort in diesem Gespräch – NUR wenn der Nutzer das ausdrücklich sagt („die Antwort war "
         "gut“, „merk dir das fürs Training“, „falsch, richtig wäre …“). bewertung gut → Trainingsbeispiel; schlecht "
         "mit bessere_antwort → die bessere Antwort wird Beispiel, die alte Gegenbeispiel fürs Präferenztraining. "
         "bewertung leer nimmt die Bewertung zurück. action=uebersicht zählt das Feedback und die Datensätze.",
         _obj({"action": {"type": "string", "enum": ["bewerten", "uebersicht"], "default": "bewerten"},
               "bewertung": {"type": "string", "enum": ["gut", "schlecht", ""]},
               "bessere_antwort": {**_STR, "description": "Nur bei schlecht: so wäre die Antwort richtig gewesen"}}),
         chat_feedback, "Persönlich"),
    Tool("iphone_widget", "iPhone-Widget",
         "Das iPhone-Widget der Claude-App: zeigt im Ruhezustand nur das KI-Gehirn, sonst die laufenden Aufgaben mit "
         "Fortschritt, verbunden über Tailscale. action=anzeigen hängt das aktuelle Widget-Bild an (groesse small, "
         "medium oder large) und nennt die freigegebenen Tailscale-Anmeldungen; action=freigeben gibt eine "
         "Tailscale-Anmeldung (login, z. B. name@gmail.com) für das Widget frei, action=entfernen sperrt sie wieder.",
         _obj({"action": {"type": "string", "enum": ["anzeigen", "freigeben", "entfernen"], "default": "anzeigen"},
               "login": {**_STR, "description": "Tailscale-Anmeldung für freigeben/entfernen"},
               "groesse": {"type": "string", "enum": ["small", "medium", "large"], "default": "medium"}}),
         iphone_widget, "Persönlich"),
    Tool("startseite", "Startseite gestalten",
         "Zeigt oder ändert die eigene Startseite: Widgets (3D-Ansichten wie KI-Gehirn, Team-Orbit, Kosten-Landschaft, "
         "Wissens-Galaxie, Ægis-Netz, Adresse in 3D; Diagramme; Listen) hinzufügen, entfernen, Größe ändern "
         "(Klein, Mittel, Groß, Breit, Riesig), eine Vorlage wählen (Klassisch, Kommandozentrale, Zahlen & Diagramme) "
         "oder zurücksetzen. action=katalog listet alle Widgets. action=darstellung ändert bei einem Widget die "
         "Diagrammart (z. B. Säulen, Fläche, Linie, Punkte, Radial, Ring, Halbring, Kuchen, Balken, Kacheln), die "
         "Farbe (Ozean, Smaragd, Glut, Amethyst, Rosé, Gold, Polarlicht, Graphit, Regenbogen, Automatisch) oder das "
         "Symbol; ohne Werte nennt es die Möglichkeiten. action=farbwelt zeigt oder setzt die Farbwelt der ganzen "
         "Oberfläche (farbwelt_name: Ægis, Ozean, Smaragd, Glut, Amethyst, Rosé, Gold, Polarlicht, Graphit). "
         "action=sprache zeigt oder setzt die Sprache der Oberfläche (sprache_name: Deutsch, English, automatisch). "
         "action=winter zeigt oder ändert das Winter-Design mit Schneefall, das im Dezember von selbst kommt und geht "
         "(winter_modus: an, ohne Schnee, aus). "
         "action=adresse baut aus einer beliebigen Adresse (adresse) ein 3D-Modell der Gebäude (OpenStreetMap, in "
         "Deutschland auf dem amtlichen Luftbild), zeigt es im Widget „Adresse in 3D“ und hängt es als Bild an.",
         _obj({"action": {"type": "string", "enum": ["anzeigen", "katalog", "hinzufuegen", "entfernen", "groesse",
                                                     "vorlage", "zuruecksetzen", "darstellung", "farbwelt",
                                                     "sprache", "winter", "adresse"],
                          "default": "anzeigen"},
               "diagrammart": {**_STR, "description": "Diagrammart für action=darstellung, z. B. „Halbring“"},
               "farbe": {**_STR, "description": "Farbe des Widgets für action=darstellung, z. B. „Smaragd“"},
               "symbol": {**_STR, "description": "Symbol des Widgets für action=darstellung, z. B. rocket, flame"},
               "farbwelt_name": {**_STR, "description": "Farbwelt der Oberfläche für action=farbwelt"},
               "sprache_name": {**_STR, "description": "Sprache der Oberfläche für action=sprache"},
               "winter_modus": {"type": "string", "enum": ["an", "ohne Schnee", "aus"],
                                "description": "Winter-Design für action=winter"},
               "adresse": {**_STR, "description": "Anschrift für action=adresse, z. B. „Hafenstraße 1, 20457 Hamburg“"},
               "widget": {**_STR, "description": "Name des Widgets, z. B. „KI-Gehirn“"},
               "groesse": {"type": "string", "enum": ["Klein", "Mittel", "Groß", "Breit", "Riesig"]},
               "vorlage": {**_STR, "description": "klassisch, kommandozentrale oder zahlen"}}),
         startseite, "Persönlich"),
    Tool("verkehrskameras", "Verkehrskameras",
         "Zeigt alle öffentlich erreichbaren Verkehrskameras im Umkreis einer Adresse (umkreis_km, Standard 2 km, "
         "bis 50 km) oder in einer ganzen Stadt bzw. einem Dorf (modus=ort) – aus offiziellen Quellen (Windy Webcams "
         "weltweit, Verkehrsleitzentrale Hamburg, TfL London, Fintraffic Finnland, Trafikverket Schweden, Singapur, "
         "Hongkong, Kalifornien, New York City, Sydney, OpenStreetMap). Hängt die aktuellen Bilder der nächsten "
         "Kameras an (bilder, 0–5) und verlinkt die 3D-Ansicht und Kamerawand in Ægis, in der man jede Kamera öffnen "
         "kann. Standardmäßig alle öffentlichen Webcams; auch_webcams=false zeigt nur Verkehrskameras. aktion=merken merkt Kamera "
         "Nr. nummer der letzten Suche (Startseiten-Widget „Lieblingskameras“), aktion=merkliste zeigt die gemerkten "
         "Kameras mit aktuellen Bildern. Namen aus der Schnellwahl (Einstellung, voreingestellt große "
         "Städte) gehen direkt als ort. Keine privaten Kameras.",
         _obj({"aktion": {"type": "string", "enum": ["suchen", "merken", "merkliste"], "default": "suchen"},
               "ort": {**_STR, "description": "Adresse, Stadt oder Dorf, z. B. „Jungfernstieg 1, Hamburg“ oder „Kiel“"},
               "modus": {"type": "string", "enum": ["umkreis", "ort"], "default": "umkreis",
                         "description": "umkreis = um die Adresse, ort = ganze Stadt bzw. ganzes Dorf"},
               "umkreis_km": {"type": "number", "description": "Umkreis in Kilometern (0,2 bis 50)"},
               "auch_webcams": {"type": "boolean", "default": True,
                                "description": "false = nur Verkehrskameras"},
               "bilder": {"type": "integer", "default": 3, "description": "So viele aktuelle Kamerabilder anhängen"},
               "nummer": {"type": "integer", "description": "Nummer der Kamera aus der letzten Suche (aktion=merken)"}}),
         kameras, "Recherche"),
    Tool("verbrauch", "Verbrauch & Kosten",
         "Was die KI kostet: Euro und Tokens je Anbieter, Modell und Bereich im Monat, Hochrechnung, was lokal "
         "gespart wurde, Monatsbudget. action=budget setzt das Monatsbudget (budget_eur, 0 = keins) und was bei 100 % "
         "passiert (bei_erreichen: warnen oder lokal = in den Lokal-Modus wechseln). Nur Administratoren.",
         _obj({"action": {"type": "string", "enum": ["anzeigen", "budget"], "default": "anzeigen"},
               "monat": {**_STR, "description": "JJJJ-MM, leer = dieser Monat"},
               "budget_eur": {"type": "number", "description": "Monatsbudget in Euro, 0 = kein Budget"},
               "bei_erreichen": {"type": "string", "enum": ["warnen", "lokal"]}}),
         verbrauch, "System", available=lambda ctx: ctx.user.get("role") == "admin"),
    Tool("ueberall_suchen", "Überall-Suche",
         "Sucht in ganz Ægis nach einem Begriff: Inhalte von Chats, Akten des KI-Teams, Projekten, Aufgaben, Notizen, "
         "geplanten Aufträgen, Recherche-Akten, WhatsApp-Kontakten, KI-Mitarbeitern und im Firmenwissen. Liefert "
         "Auszüge mit Fundstelle und Links. Für „Wo hatten wir … besprochen?“, „Finde alles zu …“.",
         _obj({"query": _STR, "bereiche": {"type": "array", "items": {"type": "string"},
                                           "description": f"Optional eingrenzen: {_GROUPS}"}}, ["query"]),
         ueberall_suchen, "Gedächtnis"),
]
