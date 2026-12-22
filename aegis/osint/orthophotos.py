"""Freie Luftbild-Dienste (Orthophotos) der Bundesländer – eigene Datei ohne Abhängigkeiten, weil auch das
Quellenverzeichnis die Hosts braucht."""
from __future__ import annotations

from urllib.parse import urlparse

DL_ZERO = "Datenlizenz Deutschland – Zero 2.0"
DL_BY = "Datenlizenz Deutschland – Namensnennung 2.0"
CC_BY = "CC BY 4.0"

# Freie Luftbild-Dienste der Länder: Bundesland → (WMS-Adresse, Lizenz, Quellenvermerk).
# Geprüft (Metadaten der Geodatenkataloge, 2026-11-12): NRW, Berlin, Hessen, Sachsen, Mecklenburg-Vorpommern.
# Die übrigen Adressen stammen aus den Geoportalen der Länder und sind noch nicht live getestet. Antwortet ein Dienst
# nicht, fehlt nur das Luftbild. Administratoren können Adressen unter Einstellungen → OSINT ersetzen oder ergänzen.
ORTHOPHOTO_SERVICES: dict[str, tuple[str, str, str]] = {
    "Nordrhein-Westfalen": ("https://www.wms.nrw.de/geobasis/wms_nw_dop", DL_ZERO, "© Geobasis NRW"),
    "Berlin": ("https://gdi.berlin.de/services/wms/truedop_2020_sommer", DL_ZERO, "© Geoportal Berlin"),
    "Hessen": ("https://www.gds-srv.hessen.de/cgi-bin/lika-services/ogc-freeimages.ows", DL_ZERO, "© HVBG Hessen"),
    "Sachsen": ("https://geodienste.sachsen.de/wms_geosn_dop-rgb/guest", DL_BY, "Geodaten Sachsen"),
    "Mecklenburg-Vorpommern": ("https://www.geodaten-mv.de/dienste/adv_dop", CC_BY, "© GeoBasis-DE/M-V"),
    "Niedersachsen": ("https://opendata.lgln.niedersachsen.de/doorman/noauth/dop_wms", CC_BY, "© LGLN"),
    "Bayern": ("https://geoservices.bayern.de/od/wms/dop/v1/dop40", CC_BY, "© Bayerische Vermessungsverwaltung"),
    "Brandenburg": ("https://isk.geobasis-bb.de/mapproxy/dop20c/service/wms", DL_BY, "© GeoBasis-DE/LGB"),
    "Schleswig-Holstein": ("https://service.gdi-sh.de/WMS_SH_DOP20col_OpenGBD", CC_BY, "© GeoBasis-DE/LVermGeo SH"),
    "Hamburg": ("https://geodienste.hamburg.de/HH_WMS_DOP", DL_BY, "© Freie und Hansestadt Hamburg, LGV"),
    "Thüringen": ("https://www.geoproxy.geoportal-th.de/geoproxy/services/DOP", DL_BY, "© GDI-Th"),
    "Rheinland-Pfalz": ("https://geo4.service24.rlp.de/wms/rp_dop20.fcgi", DL_BY, "© GeoBasis-DE/LVermGeoRP"),
}
STATES = tuple(ORTHOPHOTO_SERVICES) + ("Baden-Württemberg", "Bremen", "Saarland", "Sachsen-Anhalt")
ORTHOPHOTO_HOSTS = tuple(sorted({urlparse(u).hostname or "" for u, _, _ in ORTHOPHOTO_SERVICES.values()}))

