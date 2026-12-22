"""3D-Modell einer beliebigen Adresse für die Startseite (Widget „Adresse in 3D“, früher „Firmensitz (3D)“).

Das 3D-Modell soll nicht aus einer Akte kommen, man soll einfach eine Adresse eingeben können.
Gebaut wird es mit denselben Bausteinen wie der Firmensitz einer Firmenprüfung – nur ohne Fall und ohne Bewertung:

- ``osint.geo`` verortet die Adresse (OpenStreetMap/Nominatim) und baut aus den Gebäuden im Umkreis (Overpass-API)
  die Szene in Metern; das Gebäude an der Adresse ist hervorgehoben.
- ``osint.siteview.orthophoto`` legt in Deutschland das amtliche Luftbild des Landes als Boden darunter.

Straßenfotos und die KI-Bewertung des Gebäudes entfallen bewusst: kein Schlüssel, keine Kosten, nichts über Personen.
Die Modelle liegen je Nutzer in ``start_sites`` (die letzten ``KEEP``), gleichen sich wie alle Tabellen auf Mac, PC
und Pi ab, und das zuletzt gebaute oder gewählte zeigt das Widget. Chat-Werkzeug: ``startseite`` mit
action=adresse, Telegram: ``/startseite adresse …``.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .core import Core

KEEP = 8
MAX_LEN = 200
# „Hafenstraße 1, 20457 Hamburg“ / „Hafenstraße 1, Hamburg“ / „…, 20457 Hamburg, Deutschland“
_STRUCTURED = re.compile(r"^\s*(?P<street>[^,]*?\d+\s*[a-zA-Z]?(?:\s*[-–/]\s*\d+\s*[a-zA-Z]?)?)\s*,\s*"
                         r"(?P<postal>\d{4,5})?\s*(?P<city>[^,\d][^,]*?)\s*(?:,\s*(?P<country>[^,]+?))?\s*$")


class AdresseError(Exception):
    pass


def clean(address: str) -> str:
    text = " ".join((address or "").split())
    if len(text) < 3:
        raise AdresseError("Bitte eine Adresse angeben, z. B. „Hafenstraße 1, 20457 Hamburg“.")
    if len(text) > MAX_LEN:
        raise AdresseError(f"Die Adresse ist zu lang (höchstens {MAX_LEN} Zeichen).")
    if "@" in text or "://" in text:
        raise AdresseError("Bitte eine Anschrift eingeben – keine E-Mail-Adresse und keinen Link.")
    return text


def split(address: str) -> tuple[str, str, str, str]:
    """Straße, PLZ, Ort, Land – wenn die Adresse so aussieht. Sonst bleibt alles leer und Nominatim sucht frei."""
    match = _STRUCTURED.match(address)
    if not match:
        return "", "", "", ""
    return (match["street"].strip(), (match["postal"] or "").strip(), match["city"].strip(),
            (match["country"] or "").strip())


def _allowed(core: "Core", user: dict) -> None:
    from .osint import service

    if not service.allowed(core, user):
        raise AdresseError("Die Recherche-Funktionen (OpenStreetMap) sind für deine Rolle nicht freigegeben.")
    if "osm" in service.disabled_sources(core):
        raise AdresseError("Die Quelle OpenStreetMap ist abgeschaltet (Einstellungen → OSINT).")


async def build(core: "Core", user: dict, address: str) -> dict:
    """Verortet die Adresse, baut die 3D-Szene samt Luftbild, speichert sie und gibt ``{model, note}`` zurück."""
    from .osint import geo, sanctions, service, siteview
    from .osint.net import OsintHttp, SourceDisabled, SourceError
    from .osint.report import Report

    text = clean(address)
    _allowed(core, user)
    street, postal, city, country = split(text)
    report = Report("adresse", text)
    note = ""
    async with OsintHttp(core.http_transport, service.disabled_sources(core)) as http:
        try:
            scene = await geo.investigate(http, report, "", street, postal, city, country, text)
            if scene is None:
                raise AdresseError(f"„{text}“ ließ sich auf der Karte nicht finden. Schreibweise prüfen – am besten "
                                   "mit Straße, Hausnummer, Postleitzahl und Ort.")
            if scene.get("coarse"):
                note = ("Straße und Hausnummer kennt OpenStreetMap nicht – das Modell zeigt die Umgebung des Orts, "
                        "ohne ein Gebäude hervorzuheben.")
            if scene.get("degraded"):
                note = "Die Gebäudedaten ließen sich gerade nicht laden – das Modell zeigt nur den Standort."
            state = siteview.state_of(scene.get("label", ""))
            if state and http.enabled("orthophoto"):
                try:
                    ortho = await siteview.orthophoto(http, scene, state,
                                                      siteview.parse_services(core.get("osint_orthophoto_wms") or ""))
                except SourceDisabled:
                    ortho = None
                except SourceError:
                    ortho = None
                    note = note or "Das Luftbild ließ sich gerade nicht laden – das Modell steht ohne Luftbild."
                if ortho:
                    scene["ground"] = {"image": ortho["ground"], "half": ortho["ground_half"], "credit": ortho["credit"],
                                       "license": ortho["license"], "state": ortho["state"]}
        except SourceError as exc:
            raise AdresseError(str(exc)) from exc
        finally:
            if http.requests:
                sanctions.log_requests(core, None, user["id"], http.log())
    scene.pop("cite", None)
    scene["name"] = ""
    scene["pins"] = []
    model = _save(core, user, text, scene)
    return {"model": model, "note": note}


def _short(scene: dict, address: str) -> str:
    """Kurzer Name fürs Modell: Straße und Hausnummer bzw. das, was der Nutzer eingegeben hat."""
    return address.split(",")[0].strip()[:80] or (scene.get("label") or "").split(",")[0][:80]


def _save(core: "Core", user: dict, address: str, scene: dict) -> dict:
    now = time.time()
    old = core.db.one("SELECT id FROM start_sites WHERE user_id = ? AND lower(address) = lower(?)", (user["id"], address))
    model_id = old["id"] if old else secrets.token_hex(6)
    core.db.x("INSERT INTO start_sites(id, user_id, address, label, scene, created_at) VALUES(?,?,?,?,?,?) "
              "ON CONFLICT(id) DO UPDATE SET address = excluded.address, label = excluded.label, "
              "scene = excluded.scene, created_at = excluded.created_at",
              (model_id, user["id"], address, scene.get("label") or "", json.dumps(scene, ensure_ascii=False), now))
    for row in core.db.q("SELECT id FROM start_sites WHERE user_id = ? ORDER BY created_at DESC LIMIT -1 OFFSET ?",
                         (user["id"], KEEP)):
        core.db.x("DELETE FROM start_sites WHERE id = ?", (row["id"],))
    return get(core, user, model_id)


def _out(row: dict, with_scene: bool = True) -> dict:
    out = {"id": row["id"], "address": row["address"], "label": row["label"], "created_at": row["created_at"]}
    if with_scene:
        scene = json.loads(row["scene"] or "{}")
        out["title"] = _short(scene, row["address"])
        out["site"] = scene
    return out


def get(core: "Core", user: dict, model_id: str) -> dict:
    row = core.db.one("SELECT * FROM start_sites WHERE id = ? AND user_id = ?", (model_id, user["id"]))
    if row is None:
        raise AdresseError("Dieses 3D-Modell gibt es nicht (mehr).")
    return _out(row)


def recent(core: "Core", user: dict) -> list[dict]:
    return [_out(r, False) for r in core.db.q("SELECT id, address, label, created_at FROM start_sites WHERE user_id = ? "
                                               "ORDER BY created_at DESC", (user["id"],))]


def current(core: "Core", user: dict) -> dict | None:
    row = core.db.one("SELECT * FROM start_sites WHERE user_id = ? ORDER BY created_at DESC LIMIT 1", (user["id"],))
    return _out(row) if row else None


def select(core: "Core", user: dict, model_id: str) -> dict:
    """Ein früher gebautes Modell wieder ins Widget holen (ohne neu zu laden)."""
    get(core, user, model_id)
    core.db.x("UPDATE start_sites SET created_at = ? WHERE id = ? AND user_id = ?", (time.time(), model_id, user["id"]))
    return get(core, user, model_id)


def remove(core: "Core", user: dict, model_id: str) -> None:
    get(core, user, model_id)
    core.db.x("DELETE FROM start_sites WHERE id = ? AND user_id = ?", (model_id, user["id"]))


def widget_data(core: "Core", user: dict) -> dict:
    """Daten des Startseiten-Widgets: das aktuelle Modell (mit Szene) und die zuletzt gebauten Adressen."""
    now = current(core, user)
    return {"current": now, "recent": [r for r in recent(core, user) if not now or r["id"] != now["id"]]}


def image(core: "Core", user: dict, model_id: str, style: str = "") -> bytes:
    """Das Modell als Bild – für Telegram, Chat und „Als Bild speichern“."""
    from .osint import scene3d

    model = get(core, user, model_id)
    scene = model["site"]
    if style not in scene3d.STYLES:
        style = "luftbild" if (scene.get("ground") or {}).get("image") else "sensor"
    return scene3d.render(scene, 1200, 760, title=model["title"], subtitle=scene.get("label") or model["address"],
                          scale=1, style=style)


def as_text(model: dict, note: str = "") -> str:
    scene = model.get("site") or {}
    hq = scene.get("hq") or {}
    lines = [f"3D-Modell von {model['address']}", scene.get("label") or ""]
    if hq:
        area = f"{hq.get('footprint', 0):,}".replace(",", ".")
        lines.append(f"Gebäude an der Adresse: {hq.get('kind_label', 'Gebäude')}, "
                     f"{'' if hq.get('levels_known') else 'etwa '}{hq.get('levels', '?')} Geschosse, rund {area} m² "
                     "Grundfläche")
    lines.append(f"{len(scene.get('buildings') or [])} Gebäude im Umkreis von {scene.get('radius') or 210} m"
                 + (f", auf dem Luftbild ({scene['ground']['credit']})" if (scene.get("ground") or {}).get("credit")
                    else ""))
    if note:
        lines.append(note)
    return "\n".join(line for line in lines if line)
