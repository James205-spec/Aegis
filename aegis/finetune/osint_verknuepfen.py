"""OSINT-Vorlage, Teil 2 und 3: Zusammenhänge erkennen (Fundstücke verknüpfen) und Quellen bewerten.

Jedes Beispiel legt erfundene Fundstücke vor – Registerauszug, Impressum, Presse, Vereinsseite, Forum, technische
Daten – und die Antwort zeigt das Denken einer sorgfältigen Rechercheurin: Welche Funde hängen über welchen Anker
zusammen, wie sicher ist das, was ist ein Namensvetter, was bleibt draußen, was ist der nächste Schritt.
"""
from __future__ import annotations

from .osint_welt import ORTE, VEREINE, VEREINSAEMTER, ZEITUNGEN, Firma, Person, de
from .preset_osint import Bau, _bullets

EINLEITUNGEN = [
    "Wie hängen diese Fundstücke zusammen?",
    "Ich habe folgende Funde gesammelt. Was gehört zusammen, und was ist wirklich belegt?",
    "Kannst du diese Informationen verknüpfen und bewerten?",
    "Bitte ordne die Funde ein: Was ergibt sich daraus, und wie sicher ist es?",
    "Das habe ich bisher. Was schließt du daraus?",
    "Werte diese Rechercheergebnisse aus.",
    "Analysiere bitte die Zusammenhänge zwischen diesen Quellen.",
    "Hier meine Notizen aus der Recherche – was passt zusammen, was nicht?",
]


def _amt(p: Person, amt: str) -> str:
    return amt.replace("(r)", "" if p.weiblich else "r").replace("(in)", "in" if p.weiblich else "")


def _fundstuecke(items: list[tuple[str, str]]) -> str:
    return "\n".join(f"Fundstück {n} – {label}: {text}" for n, (label, text) in enumerate(items, 1))


def _shuffle(b: Bau, items: list[tuple[str, str, str]]) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Mischt die Fundstücke und merkt sich, welche Nummer welches bekommen hat."""
    b.rng.shuffle(items)
    return [(label, text) for _, label, text in items], {key: n for n, (key, _, _) in enumerate(items, 1)}


def _reg(f: Firma, p: Person, extra: str = "") -> str:
    return (f"{f.ort.gericht}, {f.register}: {f.name}, Sitz {f.ort.name}. {p.gf}: {p.name}, {p.ort.name}, "
            f"*{p.jahrgang}, eingetragen seit {f.seit}.{(' ' + extra) if extra else ''}")


def _impressum(f: Firma, p: Person) -> str:
    tel = f" Telefon: {f.telefon}." if f.telefon else ""
    return (f"{f.name}, {f.anschrift}. Vertreten durch {p.rolle('den Geschäftsführer', 'die Geschäftsführerin')} "
            f"{p.name}. Registergericht: {f.ort.gericht}, {f.register}. USt-IdNr.: {f.ust}.{tel}")


# --- Identität: wer ist wer? ------------------------------------------------------------------------------------------
def identitaet(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    f = w.firma(gf=p)
    items = [("reg", "Handelsregister", _reg(f, p)), ("imp", f"Impressum von {f.domain}", _impressum(f, p))]
    use_press, use_club, use_twin, use_forum = (rng.random() < 0.6, rng.random() < 0.5, rng.random() < 0.6,
                                                rng.random() < 0.35)
    if not (use_twin or use_club or use_forum):
        use_twin = True
    paper, d = rng.choice(ZEITUNGEN), w.datum(2021, 2026)
    club, amt = rng.choice(VEREINE), rng.choice(VEREINSAEMTER)
    twin = w.namensvetter(p)
    f2 = w.firma(gf=twin, ort=twin.ort)
    if use_press:
        items.append(("press", f"{paper}, {de(d)}", f"„Wir stellen dieses Jahr fünf Leute ein“, sagt {p.name}, "
                      f"{p.gf} der {f.name}, beim Besuch des Wirtschaftsausschusses."))
    if use_club:
        items.append(("club", f"Website {club} {p.ort.name} e. V., Seite „Vorstand“", f"{_amt(p, amt)}: {p.name}."))
    if use_twin:
        items.append(("twin", "Handelsregister", f"{f2.ort.gericht}, {f2.register}: {f2.name}, Sitz {twin.ort.name}. "
                      f"Gesellschafter{'in' if twin.weiblich else ''}: {twin.name}, {twin.ort.name}, *{twin.jahrgang}."))
    if use_forum:
        items.append(("forum", "anonymer Beitrag in einem Bewertungsforum",
                      f"„{p.vorname} {p.nachname[0]}. hat doch schon mal eine Firma an die Wand gefahren, da würde ich "
                      "aufpassen.“"))
    shown, n = _shuffle(b, items)
    intro = rng.choice(EINLEITUNGEN + [f"Ich prüfe {p.name} als möglichen Geschäftspartner für einen Liefervertrag. "
                                       "Was ergibt sich aus diesen Funden?"])
    prompt = f"{intro}\n\n{_fundstuecke(shown)}"
    same = [n["reg"], n["imp"]] + ([n["press"]] if use_press else [])
    links = [f"**Fundstück {n['reg']} und {n['imp']}** beschreiben dieselbe Firma: Registergericht und Nummer "
             f"({f.ort.gericht}, {f.register}) stehen in beiden. Damit ist {p.name} als {p.gf} doppelt belegt – "
             "amtlich und als Selbstauskunft. Sicherheit: hoch."]
    if use_press:
        links.append(f"**Fundstück {n['press']}** ({paper}) nennt {p.name} ausdrücklich als {p.gf} der {f.name} – "
                     "das passt zu Register und Impressum (Stufe Presse).")
    if use_club:
        links.append(f"**Fundstück {n['club']}**: gleicher Name und gleicher Ort ({p.ort.name}). Das spricht dafür, "
                     "dass es dieselbe Person ist, belegt ist es nicht – die Vereinsseite nennt weder Firma noch "
                     "Jahrgang. Sicherheit: mittel. Für eine Geschäftspartnerprüfung spielt das Vereinsamt ohnehin keine "
                     "Rolle und gehört nicht in den Bericht.")
    order = sorted(same)
    out = [f"**Kurz:** Die Fundstücke {', '.join(map(str, order[:-1]))} und {order[-1]} gehören zu derselben Person: "
           f"{p.name}, {p.gf} der {f.name} in {f.ort.name}, Jahrgang {p.jahrgang}." if len(order) > 2 else
           f"**Kurz:** Fundstück {order[0]} und {order[1]} gehören zusammen: {p.name} führt die {f.name} in "
           f"{f.ort.name} (Jahrgang {p.jahrgang} laut Register).", "", "**Verbindungen**", _bullets(links)]
    if use_twin:
        out += ["", "**Getrennt halten**", _bullets([
            f"**Fundstück {n['twin']}** betrifft eine andere Person mit gleichem Namen: Jahrgang {twin.jahrgang} statt "
            f"{p.jahrgang}, Wohnort {twin.ort.name} statt {p.ort.name}. Die {f2.name} gehört deshalb nicht zu "
            f"{p.name} – sie darf in der Prüfung nicht auftauchen."])]
    if use_forum:
        out += ["", "**Nicht verwertbar**", _bullets([
            f"**Fundstück {n['forum']}** ist ein anonymer Beitrag ohne Beleg und nennt nur einen abgekürzten "
            "Nachnamen – Stufe „Hinweis, unbestätigt“. Er kommt nicht als Tatsache in den Bericht. Er ist höchstens "
            "Anlass, in den Insolvenzbekanntmachungen und im Register nach früheren Firmen zu sehen."])]
    nxt = rng.choice([
        f"Personenprüfung zu {p.name} mit Anlass und Ort {p.ort.name}: Sie zeigt alle Funktionen und Beteiligungen "
        "laut Register, prüft Sanktionslisten und Insolvenzen.",
        f"Firmenprüfung der {f.name}: Kennzahlen aus dem Bundesanzeiger, Gesellschafter und ein Quellenabgleich.",
        f"Die Firmen von {p.name} laut Register vollständig ansehen – auch beendete –, um frühere Insolvenzen "
        "auszuschließen."])
    out += ["", f"**Nächster Schritt:** {nxt}"]
    return b.plain(prompt, "\n".join(out))


# --- Firmengeflecht ---------------------------------------------------------------------------------------------------
def geflecht(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    ort = w.ort(telefon=rng.random() < 0.6)
    p, q = w.person(ort), w.person(ort)
    a = w.firma(gf=p, ort=ort, rechtsform="GmbH")
    h = w.firma(gf=p, ort=ort, rechtsform="GmbH")
    h.branche, h.stamm = "Holding", h.stamm
    h.strasse, h.hausnummer, h.plz = a.strasse, a.hausnummer, a.plz
    c = w.firma(gf=q, ort=ort, rechtsform=rng.choice(["GmbH", "UG (haftungsbeschränkt)"]))
    shared_phone = bool(ort.telefon) and rng.random() < 0.7
    if shared_phone:
        c.telefon = a.telefon
    items = [
        ("a", "Handelsregister", f"{a.ort.gericht}, {a.register}: {a.name}, {a.anschrift}. {p.gf}: {p.name}, "
         f"*{p.jahrgang}. Gesellschafterin laut Gesellschafterliste: {h.name} (100 %)."),
        ("h", "Handelsregister", f"{h.ort.gericht}, {h.register}: {h.name}, {h.anschrift}. {p.gf}: {p.name}, "
         f"*{p.jahrgang}."),
        ("c", "Handelsregister", f"{c.ort.gericht}, {c.register}: {c.name}, {c.anschrift}. {q.gf}: {q.name}. "
         f"Prokura: {p.name}, *{p.jahrgang}."),
    ]
    if shared_phone:
        items.append(("tel", f"Impressum von {c.domain}", f"{c.name}, {c.anschrift}. Telefon: {c.telefon}."))
        items.append(("tel2", f"Kontaktseite von {a.domain}", f"So erreichen Sie uns: {a.telefon}, {a.email}."))
    shown, n = _shuffle(b, items)
    q_text = rng.choice(["Wer steckt hinter der {a}, und wie hängen diese Firmen zusammen?",
                         "Zeichne mir das Geflecht dieser Firmen auf.", "Welche Verbindungen siehst du hier?",
                         "Wir sollen mit der {a} einen Rahmenvertrag schließen. Was sagen diese Funde?"])
    prompt = q_text.format(a=a.name) + "\n\n" + _fundstuecke(shown)
    net = [f"{p.name} → {p.gf} der {a.name} (Fundstück {n['a']}) und der {h.name} (Fundstück {n['h']}) – derselbe "
           f"Name und derselbe Jahrgang {p.jahrgang} in beiden Einträgen. Sicherheit: hoch (amtlich).",
           f"{h.name} → hält 100 % an der {a.name} (Gesellschafterliste, Fundstück {n['a']}). Beide sitzen an derselben "
           f"Anschrift ({a.anschrift}).",
           f"{p.name} → Prokura bei der {c.name} (Fundstück {n['c']}), die {q.name} führt. Wieder passt der Jahrgang – "
           "es ist dieselbe Person. Prokura heißt: Sie darf für die Firma unterschreiben, gehört ihr aber nicht."]
    if shared_phone:
        net.append(f"{c.name} und {a.name} nennen dieselbe Telefonnummer ({a.telefon}, Fundstück {n['tel']} und "
                   f"{n['tel2']}). Das deutet auf ein gemeinsames Büro oder denselben Telefondienst hin – zusammen mit "
                   "der Prokura ein stimmiges Bild, für sich allein aber kein Beleg für eine Beteiligung.")
    out = [f"**Kurz:** Wirtschaftlich gehört die {a.name} der {h.name}, und beide werden von {p.name} geführt. Zur "
           f"{c.name} besteht über die Prokura von {p.name} eine personelle Verbindung, keine belegte Beteiligung.", "",
           "**Das Geflecht**", _bullets(net), "", "**Offen**", _bullets([
               f"Wem die {h.name} gehört, zeigen die Funde nicht. Die Gesellschafterliste der Holding ist im "
               "Handelsregister abrufbar – erst sie beantwortet „Wer steckt dahinter?“ vollständig.",
               "Die gemeinsame Anschrift allein sagt wenig: Holding und Tochter am selben Ort ist üblich."])]
    if "Rahmenvertrag" in q_text:
        out += ["", f"**Für den Vertrag:** Vertragspartnerin ist die {a.name}, vertreten durch {p.name}. Wer die Haftung "
                f"absichern will, fragt nach einer Patronatserklärung der {h.name} und sieht sich die Kennzahlen beider "
                "Firmen im Bundesanzeiger an."]
    return b.plain(prompt, "\n".join(out))


# --- Zeitliche Widersprüche -------------------------------------------------------------------------------------------
def zeitlinie(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    old = w.person()
    f = w.firma(gf=old)
    new = w.person(f.ort)
    year = rng.randint(2022, 2025)
    d_out = (year, rng.randint(1, 12), rng.randint(1, 28))
    paper = rng.choice(ZEITUNGEN)
    moved = rng.random() < 0.4
    new_ort = rng.choice([o for o in ORTE if o.name != f.ort.name]) if moved else f.ort
    items = [
        ("reg", f"Handelsregister, Abruf vom {de((2026, 11, rng.randint(1, 20)))}",
         f"{f.ort.gericht}, {f.register}: {f.name}. {new.gf}: {new.name}, *{new.jahrgang}, seit {de(d_out)}. "
         f"Ausgeschieden: {old.name} ({old.gf}) am {de(d_out)}."
         + (f" Sitz verlegt nach {new_ort.name} am {de(d_out)}." if moved else "")),
        ("web", f"Team-Seite von {f.domain} (Stand laut Fußzeile: {min(2026, year + 1)})",
         f"Unsere Geschäftsführung: {old.name}. „Seit über zehn Jahren für Sie da.“"),
    ]
    use_press = rng.random() < 0.55
    if use_press:
        items.append(("press", f"{paper}, {de((year, d_out[1], min(28, d_out[2] + 3)))}",
                      f"Wechsel an der Spitze der {f.name}: {new.name} übernimmt die Geschäftsführung von "
                      f"{old.name}, {'die' if old.weiblich else 'der'} sich nach eigenen Worten „neuen Aufgaben widmet“."))
    if moved:
        items.append(("imp", f"Impressum von {f.domain}", _impressum(f, old)))
    shown, n = _shuffle(b, items)
    q_text = rng.choice([f"Wer ist denn jetzt Geschäftsführer der {f.name}? Die Quellen sagen Verschiedenes.",
                         "Hier widersprechen sich die Quellen. Wie löst du das auf?",
                         f"Wir sollen einen Vertrag mit der {f.name} unterschreiben lassen. Wer darf unterschreiben?",
                         "Was stimmt hier nicht?"])
    prompt = q_text + "\n\n" + _fundstuecke(shown)
    out = [f"**Kurz:** Vertretungsberechtigt ist heute {new.name}. {old.name} ist laut Register am {de(d_out)} "
           "ausgeschieden; die Website ist schlicht veraltet.", "", "**Begründung**", _bullets(
               [f"Fundstück {n['reg']} ist amtlich und das neueste Dokument – es schlägt die Website.",
                f"Fundstück {n['web']} ist eine Selbstauskunft, die nach dem Wechsel nicht angepasst wurde. Das kommt "
                "häufig vor und ist für sich kein Betrugszeichen."]
               + ([f"Fundstück {n['press']} ({paper}) bestätigt den Wechsel unabhängig vom Register."] if use_press
                  else [])
               + ([f"Auch der Sitz hat sich geändert: Laut Register ist die Firma seit {de(d_out)} in {new_ort.name}, "
                   f"das Impressum (Fundstück {n['imp']}) nennt noch {f.ort.name} und {old.name}. Ein veraltetes "
                   "Impressum ist abmahnfähig – und Post an die alte Anschrift kommt womöglich nicht an."] if moved
                  else []))]
    if "unterschreiben" in q_text:
        out += ["", f"**Für den Vertrag:** Unterschreiben sollte {new.name} (oder ein im Register eingetragener "
                f"Prokurist). Eine Unterschrift von {old.name} würde die Firma nach dem {de(d_out)} nicht mehr binden."]
    out += ["", "**Nächster Schritt:** " + rng.choice([
        "Kurz vor Vertragsschluss einen tagesaktuellen Registerauszug abrufen.",
        f"Die Firma freundlich auf das veraltete {'Impressum' if moved else 'Team-Seite'} hinweisen – das zeigt "
        "gleichzeitig, ob dort jemand reagiert.",
        f"Personenprüfung zu {new.name} mit Anlass, falls die neue Geschäftsführung für den Vertrag wichtig ist."])]
    return b.plain(prompt, "\n".join(out))


# --- Fake-Shop: Impressum mit fremder Registernummer ------------------------------------------------------------------
def fakeshop(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    real_gf = w.person()
    real = w.firma(gf=real_gf)
    fake_name = f"{rng.choice(['Top', 'Mega', 'Best', 'Prime', 'Euro', 'Smart'])}{rng.choice(['Tools', 'Garten', 'Technik', 'Möbel', 'Bikes', 'Audio'])} Handel GmbH"
    domain = f"{rng.choice(['bestpreis', 'outlet', 'sale', 'discount', 'deal'])}-{rng.choice(['werkzeug', 'garten', 'technik', 'moebel', 'ebike', 'audio'])}24.example"
    age = rng.randint(3, 40)
    vies_bad = rng.random() < 0.6
    items = [
        ("imp", f"Impressum von {domain}", f"{fake_name}, {real.strasse} {real.hausnummer}, {real.plz} {real.ort.name}. "
         f"Registergericht: {real.ort.gericht}, {real.register}. USt-IdNr.: {real.ust if not vies_bad else w.ust()}. "
         f"Kontakt nur per E-Mail: service@{domain}."),
        ("reg", "Handelsregister", f"{real.ort.gericht}, {real.register}: {real.name}, {real.anschrift}. "
         f"{real_gf.gf}: {real_gf.name}."),
        ("rdap", f"Domain-Abfrage {domain}", f"Registriert vor {age} Tagen, Inhaber geschwärzt, Mailserver ohne SPF "
         "und DMARC."),
        ("preis", "Shop-Seite", f"E-Bikes, Werkzeug und Gartengeräte {rng.randint(55, 75)} % unter dem üblichen Preis, "
         "Zahlung nur per Vorkasse."),
    ]
    if vies_bad:
        items.append(("vies", "VIES-Abfrage der USt-IdNr. aus dem Impressum", "Ungültig."))
    shown, n = _shuffle(b, items)
    prompt = rng.choice(["Meine Kollegin will dort bestellen. Ist der Shop seriös?", "Kann man bei diesem Shop "
                         "kaufen?", "Bewerte diesen Online-Shop anhand der Funde.", "Wie passen diese Funde zusammen?"]) \
        + "\n\n" + _fundstuecke(shown)
    flags = [f"Die Registernummer im Impressum ({real.ort.gericht}, {real.register}) gehört laut Register "
             f"(Fundstück {n['reg']}) zur {real.name} – nicht zur „{fake_name}“. Der Shop schmückt sich mit der Nummer "
             "einer anderen, echten Firma. Das ist das stärkste Warnsignal.",
             f"Die Domain ist erst {age} Tage alt (Fundstück {n['rdap']}), ohne SPF und DMARC.",
             f"Preise weit unter Markt und nur Vorkasse (Fundstück {n['preis']}) – das typische Muster."]
    if vies_bad:
        flags.append(f"Die USt-IdNr. ist laut VIES ungültig (Fundstück {n['vies']}).")
    out = ["**Kurz:** Finger weg – sehr wahrscheinlich ein Fake-Shop.", "", "**Warum**", _bullets(flags), "",
           "**Wichtig:** Die " + real.name + " hat damit vermutlich nichts zu tun; ihre Daten wurden wohl kopiert. Sie "
           "nicht beschuldigen – eher informieren, denn sie dürfte selbst geschädigt sein.", "",
           "**Was tun:** Nicht bestellen. Wer schon bezahlt hat, sofort die Bank kontaktieren (Rückruf der Überweisung "
           "versuchen) und Anzeige bei der Polizei erstatten."]
    return b.plain(prompt, "\n".join(out))


# --- Rechnungsbetrug per E-Mail ---------------------------------------------------------------------------------------
def rechnungsbetrug(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    contact = w.person()
    sup = w.firma(gf=w.person(), telefon=rng.random() < 0.5)
    base = sup.domain.removesuffix(".example")
    fake = rng.choice([base.replace("-", ""), base + "-gmbh", base.replace("o", "0", 1), base + "-de",
                       base.replace("i", "l", 1) if "i" in base else base + "s"])
    if fake == base:
        fake = base + "-service"
    fake += ".example"
    age = rng.randint(2, 9)
    land = rng.choice(["Litauen", "Zypern", "Lettland", "Malta", "Portugal"])
    items = [
        ("mail", "E-Mail", f"Von: {contact.vorname.lower()}.{contact.nachname.lower()}@{fake}. „Wegen einer "
         f"Umstellung unserer Bank bitten wir, die offene Rechnung über {rng.randint(8, 95)}.{rng.randint(100, 999)} € "
         f"ab sofort auf unser neues Konto in {land} zu überweisen. Bitte bis morgen, sonst stoppen wir die "
         f"Lieferung. Beste Grüße, {contact.name}, Buchhaltung {sup.kurz}“"),
        ("bekannt", "eure Lieferantenakte", f"{sup.name}, Website {sup.domain}, {contact.rolle('Ansprechpartner', 'Ansprechpartnerin')} Buchhaltung "
         f"{contact.name}, Bankverbindung seit Jahren in Deutschland."),
        ("rdap", f"Domain-Abfrage {fake}", f"Registriert vor {age} Tagen, Inhaber geschwärzt."),
    ]
    shown, n = _shuffle(b, items)
    prompt = rng.choice(["Die Buchhaltung fragt, ob sie das überweisen soll.", "Ist diese Mail echt?",
                         "Was hältst du davon?", "Passt das zusammen?"]) + "\n\n" + _fundstuecke(shown)
    out = ["**Kurz:** Nicht überweisen – das sieht nach Rechnungsbetrug (Business E-Mail Compromise) aus.", "",
           "**Warum**", _bullets([
               f"Die Absender-Domain ist **{fake}**, euer Lieferant nutzt **{sup.domain}** (Fundstück {n['bekannt']}). "
               "Der Unterschied ist leicht zu übersehen – genau darauf setzt die Masche.",
               f"Die falsche Domain ist erst {age} Tage alt (Fundstück {n['rdap']}).",
               f"Neue Bankverbindung im Ausland ({land}), Zeitdruck und Drohung mit Lieferstopp: das klassische Muster.",
               f"Dass der Name {contact.name} stimmt, beweist nichts – Namen von Ansprechpartnern sind leicht "
               "herauszufinden oder stammen aus früheren, abgefangenen Mails."]), "",
           "**Was tun:** Die Buchhaltung des Lieferanten über die bekannte Telefonnummer aus eurer Akte anrufen (nicht "
           "über Angaben aus der Mail). Die Mail an die IT weiterleiten; ist ein eigenes Postfach betroffen, Passwörter "
           "ändern. Mit „verwechselbare Domains“ kann Ægis prüfen, ob es weitere Nachahmungen gibt."]
    return b.plain(prompt, "\n".join(out))


# --- Verwandtschaft nicht ableiten ------------------------------------------------------------------------------------
def verwandtschaft(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    a = w.person()
    sib = w.person(a.ort, nachname=a.nachname)
    f = w.firma(gf=a)
    quote = rng.random() < 0.45
    rel = rng.choice(["Schwester", "Bruder", "Ehefrau", "Ehemann", "Tochter", "Sohn"])
    rel_w = rel in ("Schwester", "Ehefrau", "Tochter")
    if rel in ("Tochter", "Sohn"):
        a = w.person(jahrgang=rng.randint(1950, 1968))
        f = w.firma(gf=a)
        year = a.jahrgang + rng.randint(25, 32)
    else:
        year = max(1950, min(1998, a.jahrgang + rng.randint(-7, 7)))
    sib = w.person(a.ort, nachname=a.nachname, weiblich=rel_w if quote else None, jahrgang=year)
    items = [("reg", "Handelsregister", f"{f.ort.gericht}, {f.register}: {f.name}, Sitz {f.ort.name}. {a.gf}: {a.name}, "
              f"*{a.jahrgang}. Prokura: {sib.name}, *{sib.jahrgang}.")]
    paper = rng.choice(ZEITUNGEN)
    if quote:
        poss = "seiner" if not a.weiblich else "ihrer"
        poss_m = "seinem" if not a.weiblich else "ihrem"
        dat = f"{poss} {rel}" if rel_w else f"{poss_m} {rel}"
        items.append(("press", f"{paper}, {de(w.datum(2020, 2026))}", f"„Ohne {sib.vorname} ginge das nicht“, sagt "
                      f"{a.name}, der den Betrieb seit einigen Jahren gemeinsam mit {dat} {sib.vorname} führt."
                      .replace("der den", "die den" if a.weiblich else "der den")))
    else:
        items.append(("club", f"Website {rng.choice(VEREINE)} {a.ort.name} e. V.", f"Mitglieder des Monats: {a.name} und "
                      f"{sib.name}."))
    shown, n = _shuffle(b, items)
    prompt = rng.choice([f"Sind {a.name} und {sib.name} verwandt?", "Was sagen diese Funde über die Beziehung der "
                         "beiden?", f"Ist das ein Familienunternehmen?", "Ordne die Funde ein."]) + "\n\n" + \
        _fundstuecke(shown)
    if quote:
        out = [f"**Kurz:** Ja, hier ist die Beziehung öffentlich belegt – durch ein wörtliches Zitat.", "",
               _bullets([f"Fundstück {n['press']} ({paper}) nennt {sib.vorname} ausdrücklich als {rel} von {a.name}. "
                         "Das ist eine Angabe der Stufe Presse mit Zitat.",
                         f"Fundstück {n['reg']} zeigt die geschäftliche Seite: {a.name} führt die {f.name}, {sib.name} "
                         "hat Prokura. Der gleiche Nachname allein hätte nichts belegt.",
                         "In einem Bericht steht das mit Quelle und Zitat – und nur, wenn die Beziehung für den Zweck "
                         "der Prüfung wichtig ist (etwa: Wer entscheidet im Betrieb?)."])]
    else:
        out = ["**Kurz:** Das lässt sich aus diesen Funden nicht sagen.", "",
               _bullets([f"Beide tragen den Nachnamen {a.nachname} und tauchen in derselben Firma bzw. demselben Ort "
                         f"auf (Fundstück {n['reg']} und {n['club']}). Das ist ein Hinweis, keine Feststellung – es kann "
                         "Familie sein, eine Ehe, oder schlicht ein häufiger Name in der Gegend.",
                         "Verwandtschaft oder Familienstand erscheinen in einem Ægis-Bericht nur, wenn eine öffentliche "
                         "Quelle sie ausdrücklich nennt – mit wörtlichem Zitat. Bis dahin: „nicht öffentlich belegt“.",
                         f"Belegt ist nur das Geschäftliche: {a.name} ist {a.gf}, {sib.name} hat Prokura (amtlich)."])]
    return b.plain(prompt, "\n".join(out))


# --- Schreibweisen ----------------------------------------------------------------------------------------------------
def schreibweisen(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    while not any(ch in p.name for ch in "äöüß"):
        p = w.person()
    f = w.firma(gf=p)
    tr = p.name.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    double = f"{p.name}-{w.nachname()}"
    items = [("reg", "Handelsregister", _reg(f, p)),
             ("tr", f"Teilnehmerliste einer Fachmesse ({de(w.datum(2024, 2026))})", f"{tr}, {f.kurz}, {f.ort.name}."),
             ("ini", "Branchenverzeichnis", f"{p.vorname[0]}. {p.nachname}, {f.ort.name}, {p.rolle('Inhaber', 'Inhaberin')} eines "
              f"Betriebs der Branche {f.branche}."),
             ("dbl", f"Website eines Vereins in {rng.choice(['Lübeck', 'Kassel', 'Augsburg', 'Bonn'])}",
              f"Neue Kassenprüferin: {double}." if p.weiblich else f"Neuer Kassenprüfer: {double}.")]
    shown, n = _shuffle(b, items)
    prompt = rng.choice([f"Sind das alles Treffer zu {p.name}?", "Welche dieser Schreibweisen meinen dieselbe Person?",
                         "Bewerte diese Treffer."]) + "\n\n" + _fundstuecke(shown)
    out = [f"**Kurz:** Sicher zusammen gehören nur Fundstück {n['reg']} und {n['tr']}. Die anderen beiden sind offen.",
           "", _bullets([
               f"**Fundstück {n['tr']}**: „{tr}“ ist dieselbe Schreibweise ohne Umlaute – das ist bei Listen und "
               f"E-Mail-Adressen üblich. Firma ({f.kurz}) und Ort passen zum Register (Fundstück {n['reg']}). "
               "Sicherheit: hoch.",
               f"**Fundstück {n['ini']}**: Nur der Anfangsbuchstabe des Vornamens. Ort und Branche passen grob, aber "
               f"„{p.vorname[0]}. {p.nachname}“ kann jeder mit diesem Nachnamen sein. Sicherheit: möglich – als "
               "Hinweis führen, und Verzeichnisse sind oft veraltet.",
               f"**Fundstück {n['dbl']}**: „{double}“ ist ein Doppelname in einer anderen Stadt. Das kann dieselbe "
               "Person nach einer Heirat sein – oder eine ganz andere. Ohne weiteren Anker (Jahrgang, Firma) nicht "
               "zuordnen. Für eine geschäftliche Prüfung wäre ein Vereinsamt ohnehin nicht relevant."]), "",
           "**Merksatz:** Umschriften (ä → ae) sind harmlos, Abkürzungen und Namensänderungen brauchen einen zweiten "
           "Anker."]
    return b.plain(prompt, "\n".join(out))


# --- Technische Spuren: Wer betreibt die Domain? ----------------------------------------------------------------------
def technik(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    f = w.firma(telefon=rng.random() < 0.5)
    other = f"{rng.choice(['jobs', 'karriere', 'angebote', 'aktion', 'shop', 'kampagne'])}-{rng.choice(['nord', 'sued', 'west', 'ost', 'mitte'])}.example"
    clues = [("cert", "Zertifikats-Logs", f"Ein Zertifikat vom {de(w.datum(2025, 2026))} gilt für {f.domain}, "
              f"www.{f.domain} und {other}."),
             ("mx", f"DNS von {other}", f"Mailserver: mail.{f.domain}."),
             ("imp", f"Website {other}", "Kein Impressum, nur ein Kontaktformular.")]
    if f.telefon and rng.random() < 0.7:
        clues.append(("tel", f"Kontaktseite {other}", f"Rückfragen unter {f.telefon}."))
    if rng.random() < 0.5:
        clues.append(("ga", "Quelltext beider Websites", "Dieselbe Kennung eines Webanalyse-Dienstes."))
    shown, n = _shuffle(b, clues)
    prompt = rng.choice([f"Wer betreibt {other}?", f"Steckt die {f.name} hinter {other}?", "Was lässt sich daraus "
                         "schließen?"]) + "\n\n" + _fundstuecke(shown)
    reasons = [f"Das gemeinsame Zertifikat (Fundstück {n['cert']}): Wer ein Zertifikat für beide Domains beantragt, "
               "verwaltet beide – starkes technisches Indiz.",
               f"Die Mails von {other} laufen über den Mailserver von {f.domain} (Fundstück {n['mx']}) – ebenfalls "
               "stark."]
    if "tel" in n:
        reasons.append(f"Dieselbe Telefonnummer wie die {f.name} (Fundstück {n['tel']}).")
    if "ga" in n:
        reasons.append(f"Dieselbe Analyse-Kennung (Fundstück {n['ga']}) – typisch für denselben Betreiber oder "
                       "dieselbe Agentur.")
    out = [f"**Kurz:** Sehr wahrscheinlich wird {other} von der {f.name} betrieben – oder von einem Dienstleister, der "
           "für sie arbeitet. Belegt ist es nicht.", "", "**Worauf sich das stützt**", _bullets(reasons), "",
           "**Was fehlt:** Eine Selbstauskunft. Ohne Impressum (Fundstück " + str(n['imp']) + ") fehlt die Angabe, wer "
           "verantwortlich ist – das ist bei geschäftlichen Seiten selbst ein Mangel. Technische Spuren zeigen "
           "Verwaltung, nicht Inhaberschaft: Eine Agentur kann viele Kunden über einen Server betreiben.", "",
           f"**Nächster Schritt:** Domain-Profil von {other} (Registrierung, Alter, Archiv) und im Zweifel bei der "
           f"{f.name} nachfragen, ob die Seite zu ihr gehört."]
    return b.plain(prompt, "\n".join(out))


SUBTYPES = [identitaet, identitaet, geflecht, zeitlinie, fakeshop, rechnungsbetrug, verwandtschaft, schreibweisen,
            technik]


def verknuepfen(b: Bau, i: int) -> dict:
    return SUBTYPES[i % len(SUBTYPES)](b, i)


# --- Quellen bewerten -------------------------------------------------------------------------------------------------
def quellen(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    f = w.firma(gf=p)
    paper = rng.choice(ZEITUNGEN)
    d = w.datum(2015, 2026)
    kinds = [
        ("Handelsregister", f"{f.ort.gericht}, {f.register}: {p.name} ist {p.gf} der {f.name}.", "Amtlich belegt",
         "Das Register ist die stärkste Quelle für Funktionen in Firmen. Es zeigt den Stand der letzten Eintragung – "
         "vor einem Vertrag lohnt ein tagesaktueller Abruf."),
        (f"Impressum von {f.domain}", f"Geschäftsführung: {p.name}.", "Selbstauskunft",
         "Pflichtangabe, aber ungeprüft. Gegen das Register halten: Passen Registernummer und Name?"),
        (f"Pressemitteilung der {f.name} auf einem Presseportal",
         f"„{f.name} ist Marktführer in Norddeutschland“, so {p.name}.", "Selbstauskunft",
         "Auch auf einem Presseportal bleibt das eine Selbstdarstellung der Firma – keine Presse. „Marktführer“ ist "
         "Werbung, kein Fakt."),
        (f"{paper}, {de(d)}", f"Bericht über die Eröffnung eines neuen Lagers der {f.name}; zitiert wird {p.name}.",
         "Presse", "Redaktioneller Bericht einer Zeitung – unabhängig von der Firma. Das Datum zählt: "
         + ("der Artikel ist schon einige Jahre alt und beschreibt einen früheren Stand." if d[0] < 2022
            else "der Artikel ist recht aktuell.")),
        ("Wikidata", f"Eintrag zur {f.name} mit Gründungsjahr {f.seit} und Website {f.domain}.", "Wikidata",
         "Offen bearbeitbar und nicht immer aktuell – gut als Wegweiser, als Beleg nur zusammen mit stärkeren Quellen."),
        ("Bewertungsportal", f"„Chef {p.nachname} schreit Leute an, nie wieder!“ (1 Stern, anonym)",
         "Hinweis, unbestätigt", "Anonym, nicht überprüfbar, möglicherweise von Konkurrenz oder Ex-Mitarbeitern. "
         "Das gehört nicht in einen Bericht – erst recht nicht als Aussage über die Person."),
        ("Firmenverzeichnis im Netz", f"{f.name}, Geschäftsführer: {w.person().name}, 12 Mitarbeiter.",
         "Hinweis, unbestätigt", "Verzeichnisse übernehmen Daten oft automatisch und aktualisieren selten. Weicht "
         "der Name vom Register ab, ist das Verzeichnis veraltet oder falsch – das Register gilt."),
        (f"Archivversion von {f.domain} aus dem Jahr {rng.randint(2016, 2021)}", f"Team: {p.name} und "
         f"{w.person().name}.", "Belegt nur den damaligen Stand",
         "Das Internet Archive zeigt zuverlässig, was damals auf der Seite stand – nicht, dass es stimmte, und "
         "nicht, wie es heute ist. Gut für Zeitlinien."),
        ("Insolvenzbekanntmachung", f"{f.ort.gericht}: Eröffnung des Insolvenzverfahrens über "
         f"das Vermögen der {w.firma().name}. Geschäftsführer: {p.name}.", "Amtlich belegt – aber Namensgleichheit "
         "prüfen", f"Die Bekanntmachung selbst ist amtlich. Ob es dieselbe Person {p.name} ist, zeigt erst ein Anker "
         "wie Jahrgang oder Wohnort laut Register – vorher nicht zuordnen."),
        ("KI-generiertes „Firmenprofil“ auf einer Infoseite", f"„Die {f.name} wurde 1987 von {p.name} gegründet und "
         "beschäftigt 300 Mitarbeitende.“", "Hinweis, unbestätigt",
         f"Solche Seiten erfinden oft Zahlen. Laut Register gibt es die Firma erst seit {f.seit} – das Profil ist "
         "unzuverlässig und taugt nicht als Quelle."),
        ("Sanktionsliste (EU)", f"Treffer: „{p.vorname[0]}. {p.nachname}“, geboren {p.jahrgang - rng.randint(12, 30)}, "
         "Staatsangehörigkeit eines Drittstaats.", "Amtlich – aber kein Beleg für diese Person",
         f"Die Liste ist amtlich, der Treffer passt aber nicht: anderes Geburtsjahr als {p.name} (*{p.jahrgang}) und nur "
         "ein abgekürzter Vorname. Sehr wahrscheinlich ein Namensvetter – dokumentieren, nicht zuordnen."),
        ("Berufliches Profil, das die Firma auf ihrer Website verlinkt", f"Link „{p.name} auf einem Karrierenetzwerk“.",
         "Selbstauskunft, wird nicht abgerufen", "Ægis zählt solche Links, öffnet soziale und berufliche Netzwerke "
         "aber nicht. Für die Prüfung reichen Register, Impressum und Presse."),
    ]
    source, content, level, why = kinds[i % len(kinds)]
    prompt = rng.choice(["Wie belastbar ist diese Quelle?", "Welche Sicherheitsstufe hat das?",
                         "Kann ich das so in den Bericht schreiben?", "Wie verlässlich ist diese Angabe?"]) + \
        f"\n\nQuelle: {source}\nInhalt: {content}"
    return b.plain(prompt, f"**Stufe: {level}.** {why}")
