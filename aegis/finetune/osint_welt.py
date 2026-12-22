"""Erfundene Welt für die OSINT-Vorlage: Personen, Firmen, Websites, Orte – alles synthetisch.

Grundsatz: Keine echten Privatpersonen, keine echten Firmen. Nachnamen werden aus Silben gebaut („Wendelholt“,
„Kalbquist“), Firmen heißen nach erfundenen Stämmen („Hafenlicht Logistik GmbH“), Websites und E-Mails liegen unter
der reservierten Endung ``.example``. Echte Orte, Registergerichte und Vorwahlen kommen vor, weil das Erkennen
regionaler Hinweise (Vorwahl, Postleitzahl, Gericht) zum Handwerk gehört – Straßen, Hausnummern und Personen dazu sind
erfunden. Telefonnummern stammen nur aus den Rufnummernblöcken, die die Bundesnetzagentur für Film und Fernsehen
freihält (Berlin, Hamburg, Köln, Frankfurt, München) – andere Städte bekommen keine Telefonnummer.

Alles hängt an einem ``random.Random`` mit festem Startwert: Dieselbe Vorlage ergibt immer denselben Datensatz,
ein anderer Startwert eine neue, ebenso stimmige Welt („Mehr erzeugen“).
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

VORNAMEN_W = ["Marie", "Hanna", "Lea", "Sophie", "Elke", "Birte", "Katrin", "Jana", "Svenja", "Ines", "Frauke",
              "Carla", "Mira", "Nele", "Ronja", "Tanja", "Sabine", "Anke", "Greta", "Ida", "Lotta", "Merle", "Paula",
              "Theresa", "Wiebke", "Yasemin", "Aylin", "Natalia", "Dorothea", "Henrike", "Juliane", "Kerstin"]
VORNAMEN_M = ["Jonas", "Lukas", "Malte", "Hauke", "Sören", "Jürgen", "Thorsten", "Ole", "Finn", "Henrik", "Matthias",
              "Bernd", "Frank", "Karsten", "Niklas", "Rasmus", "Till", "Uwe", "Volker", "Arne", "Bastian", "Cem",
              "David", "Emil", "Fabian", "Gregor", "Jannik", "Konrad", "Levin", "Mirko", "Piotr", "Tobias"]
_SILBE_A = ["Wendel", "Kalb", "Brak", "Hollers", "Lind", "Sten", "Eschen", "Tann", "Wester", "Grau", "Kron", "Lauen",
            "Mühlen", "Sieb", "Thal", "Bühr", "Dorn", "Falk", "Gries", "Haber", "Iser", "Jork", "Kessel", "Lohm",
            "Marsch", "Nord", "Quell", "Rhod", "Schilf", "Torf", "Ulmen", "Varn", "Wiesel", "Zarn"]
_SILBE_B = ["holt", "quist", "moor", "brecht", "kamp", "wig", "rath", "horst", "winkel", "bruch", "hove", "sand",
            "berg", "hagen", "stedt", "ling", "mann", "beck", "feldt", "lund"]
STAEMME = ["Hafenlicht", "Nordwind", "Lindenhof", "Falkenstein", "Bernsteinküste", "Talblick", "Silberweide",
           "Eichengrund", "Seeblick", "Morgenrot", "Kranich", "Wellenreiter", "Ackerland", "Sternwarte", "Brückenwerk",
           "Polarstern", "Kompass", "Leuchtturm", "Grünfeld", "Wasserturm", "Fuchsbau", "Sonnentau", "Heideland",
           "Kieselstein", "Rabenfels", "Möwenschrei", "Lerchenberg", "Uferweg", "Zugvogel", "Weidenkorb"]
BRANCHEN = [("Logistik", "Transport und Lagerlogistik"), ("Bau", "Hoch- und Tiefbau"),
            ("Software", "Softwareentwicklung"), ("Metallbau", "Stahl- und Metallbau"),
            ("Gartenbau", "Garten- und Landschaftsbau"), ("Immobilien", "Verwaltung von Wohnimmobilien"),
            ("Handel", "Großhandel mit Werkzeugen"), ("Medizintechnik", "Vertrieb von Praxisbedarf"),
            ("Druck", "Druck und Weiterverarbeitung"), ("Energie", "Planung von Solaranlagen"),
            ("Elektro", "Elektroinstallation"), ("Catering", "Catering und Veranstaltungen"),
            ("Spedition", "Speditionsleistungen"), ("Consulting", "Unternehmensberatung"),
            ("Tischlerei", "Möbel- und Innenausbau"), ("Reinigung", "Gebäudereinigung"),
            ("Sicherheitstechnik", "Alarm- und Videotechnik"), ("Agrar", "Landhandel und Futtermittel")]
RECHTSFORMEN = ["GmbH", "GmbH", "GmbH", "UG (haftungsbeschränkt)", "GmbH & Co. KG", "AG", "e. K.", "KG"]
STRASSEN = ["Kaistraße", "Am Speicher", "Lindenallee", "Mühlenweg", "Industriestraße", "Gewerbering", "Hafenstraße",
            "Bahnhofstraße", "Am Markt", "Schulstraße", "Ringstraße", "Kirchweg", "Werftstraße", "Feldstraße",
            "Brunnenstraße", "Wiesengrund", "Zum Deich", "Alte Landstraße", "Gartenweg", "Querstraße"]
VEREINE = ["Ruderclub", "Turnverein", "Schützenverein", "Segelclub", "Heimatverein", "Förderverein der Grundschule",
           "Kulturverein", "Tennisclub", "Imkerverein", "Freiwillige Feuerwehr (Förderverein)", "Chorgemeinschaft",
           "Gewerbeverein"]
VEREINSAEMTER = ["Vorsitzende(r)", "stellvertretende(r) Vorsitzende(r)", "Kassenwart(in)", "Schriftführer(in)",
                 "Beisitzer(in)"]
ZEITUNGEN = ["Elbe-Kurier", "Nordsee-Bote", "Weser-Rundschau", "Isar-Anzeiger", "Spree-Echo", "Rhein-Blatt",
             "Main-Post am Abend", "Fördebote", "Neckar-Nachrichten", "Saale-Tageblatt", "Ostsee-Morgen", "Heide-Echo"]


@dataclass(frozen=True)
class Ort:
    name: str
    land: str          # Bundesland
    plz: str           # Postleitzahl-Bereich (erste drei Ziffern)
    gericht: str       # Registergericht
    code: str          # erfundener Gerichts-Code für Registerkennungen
    lat: float
    lon: float
    vorwahl: str = ""
    telefon: str = ""  # freigehaltener Rufnummernblock (nur fünf Städte)


ORTE = [
    Ort("Hamburg", "Hamburg", "204", "Amtsgericht Hamburg", "K1101", 53.5511, 9.9937, "040", "040 66969"),
    Ort("Berlin", "Berlin", "101", "Amtsgericht Charlottenburg", "F1103", 52.5200, 13.4050, "030", "030 23125"),
    Ort("Köln", "Nordrhein-Westfalen", "506", "Amtsgericht Köln", "R2101", 50.9375, 6.9603, "0221", "0221 4710"),
    Ort("Frankfurt am Main", "Hessen", "603", "Amtsgericht Frankfurt am Main", "M1201", 50.1109, 8.6821, "069",
        "069 90009"),
    Ort("München", "Bayern", "803", "Amtsgericht München", "D2601", 48.1351, 11.5820, "089", "089 99998"),
    Ort("Kiel", "Schleswig-Holstein", "241", "Amtsgericht Kiel", "S2201", 54.3233, 10.1228, "0431"),
    Ort("Schleswig", "Schleswig-Holstein", "248", "Amtsgericht Flensburg", "S2203", 54.5153, 9.5697, "04621"),
    Ort("Hannover", "Niedersachsen", "301", "Amtsgericht Hannover", "P3101", 52.3759, 9.7320, "0511"),
    Ort("Bremen", "Bremen", "281", "Amtsgericht Bremen", "H1001", 53.0793, 8.8017, "0421"),
    Ort("Leipzig", "Sachsen", "041", "Amtsgericht Leipzig", "U1206", 51.3397, 12.3731, "0341"),
    Ort("Dresden", "Sachsen", "011", "Amtsgericht Dresden", "U1104", 51.0504, 13.7373, "0351"),
    Ort("Rostock", "Mecklenburg-Vorpommern", "180", "Amtsgericht Rostock", "V1104", 54.0924, 12.0991, "0381"),
    Ort("Stuttgart", "Baden-Württemberg", "701", "Amtsgericht Stuttgart", "B7101", 48.7758, 9.1829, "0711"),
    Ort("Freiburg im Breisgau", "Baden-Württemberg", "790", "Amtsgericht Freiburg", "B2601", 47.9990, 7.8421, "0761"),
    Ort("Nürnberg", "Bayern", "904", "Amtsgericht Nürnberg", "D3310", 49.4521, 11.0767, "0911"),
    Ort("Münster", "Nordrhein-Westfalen", "481", "Amtsgericht Münster", "R1206", 51.9607, 7.6261, "0251"),
    Ort("Lüneburg", "Niedersachsen", "213", "Amtsgericht Lüneburg", "P2204", 53.2464, 10.4115, "04131"),
    Ort("Erfurt", "Thüringen", "990", "Amtsgericht Jena", "T0602", 50.9848, 11.0299, "0361"),
]
ORTE_MIT_TELEFON = [o for o in ORTE if o.telefon]
KAMERAS = [("Apple", "iPhone 13"), ("Apple", "iPhone 15 Pro"), ("Samsung", "Galaxy S23"), ("Google", "Pixel 8"),
           ("Fujifilm", "X-T30"), ("Canon", "EOS R6"), ("Sony", "ILCE-7M3"), ("Xiaomi", "Redmi Note 12")]

_UMLAUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "é": "e"})


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.translate(_UMLAUT).lower()).strip("-")


@dataclass
class Person:
    vorname: str
    nachname: str
    weiblich: bool
    jahrgang: int
    ort: Ort

    @property
    def name(self) -> str:
        return f"{self.vorname} {self.nachname}"

    def rolle(self, mann: str, frau: str) -> str:
        return frau if self.weiblich else mann

    @property
    def gf(self) -> str:
        return self.rolle("Geschäftsführer", "Geschäftsführerin")

    @property
    def sie(self) -> str:
        return "sie" if self.weiblich else "er"

    @property
    def ihr(self) -> str:
        return "ihr" if self.weiblich else "sein"

    @property
    def herr_frau(self) -> str:
        return f"{'Frau' if self.weiblich else 'Herr'} {self.nachname}"


@dataclass
class Firma:
    stamm: str
    branche: str
    taetigkeit: str
    rechtsform: str
    ort: Ort
    strasse: str
    hausnummer: int
    plz: str
    hrb: int
    seit: int
    kapital: int
    gf: Person
    ust: str
    telefon: str = ""
    gesellschafter: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return f"{self.stamm} {self.branche} {self.rechtsform}"

    @property
    def kurz(self) -> str:
        return f"{self.stamm} {self.branche}"

    @property
    def register(self) -> str:
        art = "HRA" if self.rechtsform in ("e. K.", "KG", "GmbH & Co. KG") else "HRB"
        return f"{art} {self.hrb}"

    @property
    def register_id(self) -> str:
        art = self.register.split()[0]
        return f"DE-{art}-{self.ort.code}-{self.hrb}"

    @property
    def domain(self) -> str:
        return f"{slug(self.kurz)}.example"

    @property
    def email(self) -> str:
        return f"info@{self.domain}"

    @property
    def anschrift(self) -> str:
        return f"{self.strasse} {self.hausnummer}, {self.plz} {self.ort.name}"


class Welt:
    """Zieht stimmige, erfundene Personen und Firmen aus einem Zufallsgenerator mit festem Startwert."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self._namen: set[str] = set()
        self._hrb: set[int] = set()

    # --- Grundbausteine ----------------------------------------------------------------------------------------
    def pick(self, items):
        return self.rng.choice(items)

    def chance(self, p: float) -> bool:
        return self.rng.random() < p

    def nachname(self) -> str:
        return self.pick(_SILBE_A) + self.pick(_SILBE_B)

    def ort(self, telefon: bool = False) -> Ort:
        return self.pick(ORTE_MIT_TELEFON if telefon else ORTE)

    def person(self, ort: Ort | None = None, nachname: str | None = None, weiblich: bool | None = None,
               jahrgang: int | None = None) -> Person:
        for _ in range(50):
            w = self.chance(0.5) if weiblich is None else weiblich
            p = Person(self.pick(VORNAMEN_W if w else VORNAMEN_M), nachname or self.nachname(), w,
                       jahrgang or self.rng.randint(1956, 1996), ort or self.ort())
            if p.name not in self._namen or nachname:
                self._namen.add(p.name)
                return p
        return p

    def namensvetter(self, p: Person) -> Person:
        """Gleicher Name, andere Person: anderer Ort, deutlich anderer Jahrgang."""
        ort = self.pick([o for o in ORTE if o.name != p.ort.name])
        jahr = p.jahrgang + self.pick([-1, 1]) * self.rng.randint(9, 24)
        return Person(p.vorname, p.nachname, p.weiblich, max(1940, min(2000, jahr)), ort)

    def hrb(self) -> int:
        while True:
            n = self.rng.randint(10_000, 99_999)
            if n not in self._hrb:
                self._hrb.add(n)
                return n

    def ust(self) -> str:
        return "DE" + "".join(str(self.rng.randint(0, 9)) for _ in range(9))

    def telefon(self, ort: Ort) -> str:
        return f"{ort.telefon} {self.rng.randint(100, 999)}" if ort.telefon else ""

    def plz(self, ort: Ort) -> str:
        return f"{ort.plz}{self.rng.randint(10, 99)}"

    def firma(self, gf: Person | None = None, ort: Ort | None = None, stamm: str | None = None,
              rechtsform: str | None = None, telefon: bool = False) -> Firma:
        ort = ort or (gf.ort if gf else self.ort(telefon))
        gf = gf or self.person(ort)
        branche, taetigkeit = self.pick(BRANCHEN)
        return Firma(stamm or self.pick(STAEMME), branche, taetigkeit, rechtsform or self.pick(RECHTSFORMEN), ort,
                     self.pick(STRASSEN), self.rng.randint(1, 120), self.plz(ort), self.hrb(),
                     self.rng.randint(min(2023, max(1994, gf.jahrgang + 24)), 2024), self.pick([25_000, 25_000, 50_000, 100_000, 250_000]), gf,
                     self.ust(), self.telefon(ort))

    def datum(self, jahr_von: int = 2019, jahr_bis: int = 2026) -> tuple[int, int, int]:
        """Ein Datum in der Vergangenheit (die Vorlage spielt im November 2026)."""
        jahr = self.rng.randint(jahr_von, jahr_bis)
        return jahr, self.rng.randint(1, 10 if jahr >= 2026 else 12), self.rng.randint(1, 28)

    def gps(self, ort: Ort, streuung: float = 0.02) -> tuple[float, float]:
        return (exif_rund(ort.lat + self.rng.uniform(-streuung, streuung)),
                exif_rund(ort.lon + self.rng.uniform(-streuung, streuung)))


def exif_rund(value: float) -> float:
    """Koordinate so gerundet, wie sie aus den EXIF-Daten (Grad, Minuten, Sekunden mit zwei Stellen) zurückkommt –
    damit die Zahl im Beispiel genau die ist, die Ægis beim Lesen des Bildes anzeigt."""
    a = abs(float(value))
    d = int(a)
    m = int((a - d) * 60)
    s = round(((a - d) * 60 - m) * 60, 2)
    r = round(d + m / 60 + s / 3600, 6)
    return -r if value < 0 else r


def de(d: tuple[int, int, int]) -> str:
    return f"{d[2]:02d}.{d[1]:02d}.{d[0]}"


def km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Entfernung in km (Haversine) – für „Aufnahmeort x km vom Standort“."""
    import math

    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(6371 * 2 * math.asin(math.sqrt(h)), 1)
