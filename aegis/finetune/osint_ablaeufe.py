"""OSINT-Vorlage, Teil 4 und 5: Werkzeug-Abläufe zum Finden von Personen und zum Prüfen von Firmen und Domains.

Die Aufrufe benutzen die echten Werkzeuge von Ægis mit genau ihren Angaben (die Tests prüfen jede Angabe gegen die
Werkzeug-Beschreibung). Die Ergebnisse haben dieselbe Form wie die echten Werkzeuge sie liefern (``_person_output``,
``_osint_output`` in ``aegis/agent/tools.py``), nur gekürzt – so lernt das Modell genau das, was es später sieht.
"""
from __future__ import annotations

from typing import Any

from .osint_welt import ORTE, ZEITUNGEN, Firma, Person, de
from .preset_osint import BASE_URL, Bau, _bullets, ask, call, result, user

ANLAESSE = ["Pachtvertrag für eine Lagerhalle, Unterschrift nächste Woche",
            "Rahmenvertrag über Reinigungsleistungen, Verhandlung am Montag",
            "geplanter Kauf eines Firmenfahrzeugs über 48.000 Euro",
            "Neuer Lieferant für Verpackungsmaterial, erste Bestellung im Dezember",
            "Kooperationsvertrag für eine Messe im Frühjahr",
            "Untermietvertrag für Büroflächen ab Januar",
            "Angebot über eine Software-Entwicklung, Auftragswert 30.000 Euro",
            "Übernahme eines Kundenstamms, Gespräch am Donnerstag",
            "Vertriebspartnerschaft für Norddeutschland",
            "Bauauftrag für unsere neue Halle, Vergabe Ende des Monats"]

PERSON_QS = ["Prüf bitte {name}.", "Kannst du {name} überprüfen?", "Was findest du über {name}?",
             "Mach eine Personenprüfung zu {name}.", "Wer ist {name}?", "Recherchier mal {name}.",
             "Ich brauche Infos zu {name}."]


def hint(link: str) -> str:
    """Gekürzter Hinweis der OSINT-Werkzeuge (das Original ist länger und kostet im Training nur Tokens)."""
    return f"Mit [n] belegen. Treffer sind Hinweise, keine Tatsachen. Bericht verlinken: [OSINT-Bericht]({link})."


def candidate(n: int, p: Person, match: int, reasons: str, positions: list[str], fall: str,
              holdings: list[str] | None = None, mentions: list[dict] | None = None,
              press: list[dict] | None = None, relations: list[dict] | None = None, full: bool = True) -> dict:
    out: dict[str, Any] = {"kandidat": n, "name": p.name, "uebereinstimmung_prozent": match, "begruendung": reasons,
                           "wohnort_laut_register": p.ort.name, "jahrgang": str(p.jahrgang), "funktionen": positions}
    if holdings:
        out["beteiligungen"] = holdings
    if relations:
        out["verbindungen"] = relations
    if full:
        out["familienstand"] = "nicht öffentlich belegt – nicht ableiten"
    if mentions:
        out["erwaehnungen"] = mentions
    if press:
        out["presse"] = press
    if full:
        out["sanktionslisten"] = "kein Treffer"
    return out


def person_result(fall: str, name: str, anlass: str, standort: str, kandidaten: list[dict], considered: int,
                  purpose: str = "Geschäftspartner- und Vertragspartnerprüfung", extra: dict | None = None) -> dict:
    out: dict[str, Any] = {"fall": fall, "art": "Personenprüfung", "name": name, "anlass": anlass,
                           "standort": standort, "gleichnamige_eintraege": considered,
                           "kandidaten": kandidaten, "bericht": f"{BASE_URL}/#/recherche/{fall}",
                           "bewusst_weggelassen": ["Privatanschrift"]}
    out.update(extra or {})
    out["hinweis"] = ("Kandidaten nummeriert vorlegen, beste zuerst. Zu jeder Angabe Sicherheitsstufe und [n]. "
                      "Familienstand/Verwandtschaft nur mit Zitat. Nichts vermuten. Bericht verlinken: "
                      f"[Personenprüfung]({out['bericht']}).")
    return out


def _one_candidate(b: Bau, p: Person, f: Firma, fall: str, via_company: bool = False) -> tuple[dict, str]:
    """Ein klarer Treffer: Ergebnis-Kandidat und der passende Antwortteil."""
    rng = b.rng
    paper = rng.choice(ZEITUNGEN)
    d = b.w.datum(2022, 2026)
    second = b.w.firma(gf=p) if rng.random() < 0.3 else None
    positions = [f"{p.gf} bei {f.name} seit {f.seit}-03-01"]
    if second:
        second_role = rng.choice(["Gesellschafter", "Prokura"])
        positions.append(f"{second_role} bei {second.name} seit {second.seit}-06-01" if second_role == "Prokura"
                         else f"{p.gf} bei {second.name} ({second.seit}–{min(2025, second.seit + rng.randint(2, 6))})")
    mentions = [{"seite": f.domain, "textstelle": f"Vertreten durch {p.rolle('den Geschäftsführer', 'die Geschäftsführerin')}"
                 f" {p.name}", "sicherheit": "Selbstauskunft", "quelle": 2}]
    press = [{"titel": f"{f.kurz} erweitert Standort", "zeitung": paper, "datum": de(d), "sicherheit": "Presse",
              "quelle": 3}] if rng.random() < 0.45 and not second else None
    reasons = ("über den Registerauszug der Firma gefunden; Wohnort passt" if via_company else
               f"Wohnort laut Register {p.ort.name} passt zum angegebenen Ort")
    cand = candidate(1, p, rng.randint(88, 97), reasons, positions, fall, mentions=mentions, press=press)
    lines = [f"**{p.gf}** der {f.name} seit {f.seit} – amtlich belegt [1]",
             f"**Wohnort laut Register:** {p.ort.name}, Jahrgang {p.jahrgang} – amtlich [1]",
             f"Das Impressum von {f.domain} nennt {'sie' if p.weiblich else 'ihn'} ebenfalls "
             "als Vertretung – Selbstauskunft [2]"]
    if second:
        lines.append(f"Außerdem: {positions[1].replace(' seit ', ', seit ')} – amtlich [1]")
    if press:
        lines.append(f"{paper} ({de(d)}): „{f.kurz} erweitert Standort“ – Presse [3]")
    lines += ["**Sanktionslisten:** kein Treffer", "**Familienstand:** nicht öffentlich belegt"]
    text = "\n".join(f"- {x}" for x in lines)
    return cand, text


# --- Personen finden --------------------------------------------------------------------------------------------------
def p_rueckfrage(b: Bau, i: int) -> dict:
    """Ohne Anlass keine Personenprüfung: erst nachfragen, dann gezielt suchen."""
    w, rng = b.w, b.rng
    p = w.person()
    f = w.firma(gf=p)
    fall, anlass = b.fall(), rng.choice(ANLAESSE)
    q = rng.choice(PERSON_QS).format(name=p.name)
    use_firma = rng.random() < 0.5
    reply = (f"{anlass}. {p.sie.capitalize()} ist bei der {f.kurz} in {p.ort.name}. Ja, wir haben ein berechtigtes "
             "geschäftliches Interesse." if use_firma else
             f"Es geht um: {anlass}. {p.sie.capitalize()} wohnt wohl in der Nähe von {p.ort.name}. Berechtigtes "
             "Interesse: ja.")
    args = {"name": p.name, "anlass": anlass, "purpose": "geschaeftspartner", "berechtigtes_interesse": True}
    if use_firma:
        args["firma"] = f.kurz
    args["ort"] = p.ort.name
    cand, text = _one_candidate(b, p, f, fall, via_company=use_firma)
    res = person_result(fall, p.name, anlass, p.ort.name, [cand], rng.randint(1, 4))
    steps = [ask(rng.choice([
        f"Gern. Für eine Personenprüfung brauche ich drei Dinge: den konkreten Anlass (er wird protokolliert), die "
        f"Firma von {p.name} oder den ungefähren Wohn- bzw. Arbeitsort, und deine Bestätigung, dass ein berechtigtes "
        "geschäftliches Interesse besteht.",
        f"Mache ich – vorher kurz: Worum geht es (Anlass)? Weißt du, wo {p.name} ungefähr wohnt oder arbeitet, oder bei "
        "welcher Firma? Und besteht ein berechtigtes geschäftliches Interesse? Ohne das prüfe ich keine Personen.",
        "Dafür brauche ich den Anlass, einen Ort oder eine Firma als Anhaltspunkt und die Bestätigung eines "
        "berechtigten Interesses. Ohne Anhaltspunkt verwechsle ich sonst leicht Namensvetter."])),
        user(reply), call("osint_person", **args), result("osint_person", res)]
    answer = (f"Ich habe {p.name} eindeutig gefunden (Übereinstimmung {cand['uebereinstimmung_prozent']} %, "
              f"{cand['begruendung']}).\n\n{text}\n\nBewusst weggelassen: Privatanschrift und Freizeitaktivitäten – "
              f"die braucht die Prüfung nicht. Alle Belege: [Personenprüfung]({res['bericht']}).")
    return b.flow(q, steps, answer)


def p_direkt(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    f = w.firma(gf=p)
    fall, anlass = b.fall(), rng.choice(ANLAESSE)
    q = rng.choice([
        f"Personenprüfung für {p.name}, {p.gf} der {f.kurz}. Anlass: {anlass}. Ort: {p.ort.name}. Berechtigtes "
        "Interesse besteht.",
        f"Wir verhandeln mit {p.name} aus {p.ort.name} ({anlass}). Bitte prüfen – berechtigtes Interesse ist gegeben.",
        f"{anlass}. Unser Gegenüber ist {p.name} von der {f.kurz} ({p.ort.name}). Prüf {p.rolle('ihn', 'sie')} bitte, "
        "das Interesse ist berechtigt."])
    args = {"name": p.name, "anlass": anlass, "purpose": "geschaeftspartner", "firma": f.kurz, "ort": p.ort.name,
            "berechtigtes_interesse": True}
    cand, text = _one_candidate(b, p, f, fall)
    res = person_result(fall, p.name, anlass, p.ort.name, [cand], rng.randint(1, 3))
    answer = (f"{p.name} ist eindeutig zuzuordnen (Übereinstimmung {cand['uebereinstimmung_prozent']} %).\n\n{text}\n\n"
              + rng.choice(["Für den Vertrag heißt das: Die Angaben passen zusammen, es gibt keine Auffälligkeiten.",
                            f"Aus Sicht der Prüfung spricht nichts gegen den Vertrag. {p.name} ist laut Register "
                            "vertretungsberechtigt.", "Keine Warnsignale."])
              + f" Details: [Personenprüfung]({res['bericht']}).")
    return b.flow(q, [call("osint_person", **args), result("osint_person", res)], answer)


def p_namensvetter(b: Bau, i: int) -> dict:
    """Ohne Ort: mehrere gleichnamige Kandidaten, nummeriert vorlegen und nachfragen."""
    w, rng = b.w, b.rng
    p = w.person()
    others = [w.namensvetter(p), w.namensvetter(p)]
    firms = [w.firma(gf=x) for x in [p, *others]]
    fall, anlass = b.fall(), rng.choice(ANLAESSE)
    people = list(zip([p, *others], firms))
    rng.shuffle(people)
    q = (f"Prüf bitte {p.name}. Anlass: {anlass}. Berechtigtes Interesse besteht. Einen Ort oder eine Firma weiß ich "
         "leider nicht.")
    args = {"name": p.name, "anlass": anlass, "purpose": "geschaeftspartner", "ohne_standort_und_bild": True,
            "berechtigtes_interesse": True}
    cands = []
    for n, (x, fx) in enumerate(people, 1):
        cands.append(candidate(n, x, [64, 58, 51][n - 1], "gleicher Name, ohne Ort nicht eindeutig",
                               [f"{x.gf} bei {fx.name} seit {fx.seit}-01-01"], fall, full=False))
    dossiers = [{"titel": f"{p.name} – Kandidat {n}", "link": f"/#/recherche/akte/{b.fall()[:8]}"} for n in range(1, 4)]
    res = person_result(fall, p.name, anlass, "nicht angegeben", cands, 3, extra={"personen_akten": dossiers})
    listing = "\n".join(f"{n}. **{x.name}**, Jahrgang {x.jahrgang}, Wohnort laut Register {x.ort.name} – {x.gf} der "
                        f"{fx.name} ({c['uebereinstimmung_prozent']} %) [1]"
                        for n, ((x, fx), c) in enumerate(zip(people, cands), 1))
    ask_text = (f"Ich habe drei Personen namens {p.name} im Handelsregister gefunden – ohne Ort oder Firma kann ich "
                f"sie nicht sicher unterscheiden:\n\n{listing}\n\nFür jeden Kandidaten liegt eine eigene Akte bereit. "
                "Weißt du, welcher gemeint ist – etwa über die Firma, die Stadt oder das ungefähre Alter?")
    target = next(n for n, (x, _) in enumerate(people, 1) if x is p)
    tf = firms[0]
    hint = rng.choice([f"Der von der {tf.kurz}.", f"Der aus {p.ort.name}.",
                       f"{p.sie.capitalize()} müsste so Jahrgang {p.jahrgang + rng.choice([-1, 0, 1])} sein."])
    final = (f"Dann ist es Kandidat {target}: **{p.name}**, Jahrgang {p.jahrgang}, {p.gf} der {tf.name} in "
             f"{p.ort.name} (amtlich belegt [1]). Die beiden anderen sind Namensvetter – ihre Firmen gehören nicht in "
             f"die Prüfung. Akte: [{p.name} – Kandidat {target}]({dossiers[target - 1]['link']}). "
             "Wenn du magst, prüfe ich die Firma noch ausführlich (Register, Kennzahlen, Gesellschafter).")
    steps = [call("osint_person", **args), result("osint_person", res), ask(ask_text), user(hint)]
    return b.flow(q, steps, final, spare=0)


def p_nichts(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    fall, anlass = b.fall(), rng.choice(ANLAESSE)
    q = (f"Kannst du {p.name} aus {p.ort.name} prüfen? {anlass}. Berechtigtes Interesse besteht.")
    args = {"name": p.name, "anlass": anlass, "purpose": "geschaeftspartner", "ort": p.ort.name,
            "berechtigtes_interesse": True}
    res = person_result(fall, p.name, anlass, p.ort.name, [], 0)
    answer = rng.choice([
        f"Zu {p.name} gibt es keinen Eintrag im Handelsregister, auch nicht als Gesellschafter oder Prokurist, und "
        f"keine Presse- oder Sanktionstreffer rund um {p.ort.name}. Das ist kein schlechtes Zeichen: Angestellte und "
        "viele Selbstständige ohne eingetragene Firma stehen in keinem Register.\n\nWas weiterhelfen würde: die Firma, "
        f"für die {p.name} auftritt (dann prüfe ich die), eine Website, auf der {p.sie} öffentlich genannt wird, oder "
        f"eine andere Schreibweise des Namens. [Personenprüfung]({res['bericht']})",
        f"Ich habe {p.name} nicht gefunden – weder im Handelsregister noch in Presse oder Sanktionslisten. Ich nenne "
        "bewusst auch keinen „ähnlichen“ Treffer, weil das zu Verwechslungen führt.\n\nWenn du die Firma oder eine "
        f"Website kennst, auf der {p.sie} steht, suche ich gezielt darüber. [Personenprüfung]({res['bericht']})"])
    return b.flow(q, [call("osint_person", **args), result("osint_person", res)], answer)


def p_rueckfrage_werkzeug(b: Bau, i: int) -> dict:
    """Das Werkzeug meldet selbst eine Rückfrage – das Modell gibt sie verständlich weiter, statt zu raten."""
    w, rng = b.w, b.rng
    p = w.person()
    q = rng.choice([f"Check mal {p.name} aus {p.ort.name}, wir wollen mit {p.rolle('ihm', 'ihr')} ein Geschäft machen.",
                    f"Bitte {p.name} ({p.ort.name}) prüfen, es geht um einen Auftrag."])
    args = {"name": p.name, "ort": p.ort.name, "purpose": "geschaeftspartner"}
    res = {"rueckfrage": "Frage den Nutzer in einer Nachricht nach: den konkreten Anlass (z. B. „Pachtvertrag Hofstelle, "
                         "Termin am 20.11.“); die Bestätigung, dass ein berechtigtes geschäftliches Interesse besteht. "
                         "Hat er weder Ort noch Bild noch Website, rufe das Werkzeug mit ohne_standort_und_bild=true auf "
                         "– dann legt Ægis bis zu drei Kandidaten-Akten an und legt sie vor."}
    answer = (f"Bevor ich {p.name} prüfe, brauche ich noch zwei Angaben: Was ist der konkrete Anlass – etwa welcher "
              "Vertrag oder Auftrag, gern mit Termin? Und bestätigst du, dass ein berechtigtes geschäftliches "
              "Interesse besteht? Beides wird protokolliert.")
    return b.flow(q, [call("osint_person", **args), result("osint_person", res)], answer)


def p_akte(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    f = w.firma(gf=p)
    fall, anlass = b.fall(), rng.choice(ANLAESSE)
    akte = b.fall()[:8]
    args = {"name": p.name, "anlass": anlass, "purpose": "geschaeftspartner", "firma": f.kurz,
            "berechtigtes_interesse": True}
    cand, text = _one_candidate(b, p, f, fall, via_company=True)
    res = person_result(fall, p.name, anlass, "nicht angegeben", [cand], 1)
    title = f"Vertragsprüfung {f.kurz}"
    q = (f"{anlass}. Prüf bitte {p.name} von der {f.kurz} (berechtigtes Interesse ist da) und leg alles in einer "
         "neuen Akte ab.")
    steps = [call("osint_person", **args), result("osint_person", res),
             call("osint_dossier_create", title=title, case_ids=[fall]),
             result("osint_dossier_create", {"akte": akte, "titel": title, "eintraege": 1, "recherchen": 1,
                                             "recherchen_hinzugefuegt": [p.name],
                                             "hinweis": f"Verlinke die Akte: [{title}](/#/recherche/akte/{akte})."})]
    answer = (f"Erledigt. {p.name} ist über die {f.kurz} eindeutig gefunden:\n\n{text}\n\nDie Prüfung liegt in der "
              f"neuen Akte [{title}](/#/recherche/akte/{akte}).")
    return b.flow(q, steps, answer)


def p_tief(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    f = w.firma(gf=p)
    fall, anlass = b.fall(), rng.choice(ANLAESSE)
    hours = rng.choice([1, 2, 3])
    frage = rng.choice(["Gibt es Hinweise auf Zahlungsprobleme oder Rechtsstreitigkeiten?",
                        "Welche Projekte und Referenzen sind öffentlich bekannt?",
                        "Gab es frühere Firmen mit Insolvenz?"])
    q = (f"Prüf {p.name} ({f.kurz}, {p.ort.name}) wegen: {anlass}. Interesse ist berechtigt. Und recherchier danach "
         f"{'eine Stunde' if hours == 1 else f'{hours} Stunden'} tief: {frage}")
    args = {"name": p.name, "anlass": anlass, "purpose": "geschaeftspartner", "firma": f.kurz, "ort": p.ort.name,
            "berechtigtes_interesse": True, "tiefenrecherche_minuten": hours * 60, "tiefenrecherche_frage": frage}
    cand, text = _one_candidate(b, p, f, fall)
    deep = {"id": b.fall()[:10], "status": "läuft", "zeitbudget_minuten": hours * 60, "frage": frage,
            "modell": rng.choice(["qwen3:8b", "qwen3:4b", "qwen2.5:7b"]),
            "hinweis": "Läuft im Hintergrund mit der lokalen KI. Ægis meldet sich, wenn der Bericht fertig ist (dann "
                       "in Recherche und PDF). Sage das dem Nutzer."}
    res = person_result(fall, p.name, anlass, p.ort.name, [cand], 1, extra={"tiefenrecherche": deep})
    answer = (f"Die Personenprüfung ist fertig – {p.name} ist eindeutig zuzuordnen:\n\n{text}\n\nDie Tiefenrecherche "
              f"zu „{frage}“ läuft jetzt {'eine Stunde' if hours == 1 else f'{hours} Stunden'} lang im Hintergrund "
              f"mit {deep['modell']}. Ich melde mich, wenn der Bericht fertig ist; er erscheint dann auch in der "
              f"[Personenprüfung]({res['bericht']}) und im PDF.")
    return b.flow(q, [call("osint_person", **args), result("osint_person", res)], answer)


def p_sanktion(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    p = w.person()
    fall = b.fall()
    hit = rng.random() < 0.5
    q = rng.choice([f"Steht {p.name} (Jahrgang {p.jahrgang}) auf einer Sanktionsliste? Neuer Geschäftspartner.",
                    f"Sanktionscheck für {p.name}, geboren {p.jahrgang}, bitte."])
    args = {"name": p.name, "subject": "person", "birth_year": str(p.jahrgang)}
    res: dict[str, Any] = {"fall": fall, "art": "Sanktionsprüfung", "ziel": p.name,
                           "zweck": "Sanktionslistenprüfung (Compliance)", "risiko": "gering", "punkte": 100,
                           "bericht": f"{BASE_URL}/#/recherche/{fall}"}
    if hit:
        other_year = p.jahrgang - rng.randint(11, 30)
        res.update(risiko="mittel", punkte=70, sanktions_treffer=[{
            "query": p.name, "role": "Person", "name": f"{p.vorname.upper()} {p.nachname.upper()}",
            "list_name": rng.choice(["EU-Finanzsanktionen", "OFAC SDN"]), "ref": f"EU.{rng.randint(1000, 9999)}.{rng.randint(10, 99)}",
            "score": 0.93, "strength": "Name stimmt, Geburtsjahr weicht ab", "programme": "Drittstaat",
            "notes": f"geboren {other_year}"}])
        answer = (f"Es gibt einen Namenstreffer, aber er passt nicht zu deinem Geschäftspartner: Der Listeneintrag "
                  f"„{p.vorname.upper()} {p.nachname.upper()}“ ist {other_year} geboren, {p.name} {p.jahrgang}. Das ist "
                  "sehr wahrscheinlich ein Namensvetter. Ich würde den Treffer mit der Begründung „Geburtsjahr weicht "
                  "ab“ dokumentieren – so ist die Prüfung nachvollziehbar – und keine weiteren Schritte einleiten. "
                  f"Bei Zweifeln die Compliance einbinden. [Sanktionsprüfung]({res['bericht']})")
    else:
        answer = (f"Kein Treffer: {p.name} steht weder auf der EU- noch auf der UN- oder OFAC-Liste. "
                  f"[Sanktionsprüfung]({res['bericht']})")
    res["hinweis"] = hint(res["bericht"])
    return b.flow(q, [call("osint_sanctions", **args), result("osint_sanctions", res)], answer)


PERSONEN = [p_rueckfrage, p_direkt, p_namensvetter, p_rueckfrage, p_nichts, p_rueckfrage_werkzeug, p_akte, p_direkt,
            p_tief, p_sanktion, p_namensvetter]


def personen(b: Bau, i: int) -> dict:
    return PERSONEN[i % len(PERSONEN)](b, i)


# --- Firmen und Domains -----------------------------------------------------------------------------------------------
def company_result(fall: str, f: Firma, extra: dict | None = None, risiko: str = "gering", punkte: int = 88) -> dict:
    out: dict[str, Any] = {
        "fall": fall, "art": "Firmenprüfung", "ziel": f.name, "risiko": risiko, "punkte": punkte,
        "bericht": f"{BASE_URL}/#/recherche/{fall}",
        "handelsregister": {"kennung": f.register_id, "firma": f.name, "rechtsform": f.rechtsform, "status": "aktiv",
                            "register": f"{f.ort.gericht} {f.register}", "sitz": f.anschrift,
                            "eingetragen_seit": f"{f.seit}-0{1 + f.hrb % 9}-15", "kapital_eur": f.kapital,
                            "branche": f.taetigkeit,
                            "vertretung": [f"{f.gf.name} ({f.gf.gf}, seit {f.seit})"]},
    }
    out.update(extra or {})
    out["hinweis"] = hint(out["bericht"])
    return out


def f_kandidaten(b: Bau, i: int) -> dict:
    """Gleichnamige Firmen: nicht raten, Liste vorlegen, dann mit register_id gezielt prüfen."""
    w, rng = b.w, b.rng
    stamm = rng.choice(["Nordwind", "Hafenlicht", "Lindenhof", "Seeblick", "Kompass", "Polarstern"])
    firms = [w.firma(stamm=stamm, rechtsform="GmbH") for _ in range(3)]
    for f in firms[1:]:
        f.branche, f.taetigkeit = firms[0].branche, firms[0].taetigkeit
    target = rng.choice(firms)
    fall1, fall2 = b.fall(), b.fall()
    name = f"{stamm} {firms[0].branche} GmbH"
    q = rng.choice([f"Prüf mal die {name}, das ist ein neuer Lieferant.", f"Ist die {name} seriös?",
                    f"Lieferantenprüfung: {name}."])
    first = {"fall": fall1, "art": "Firmenprüfung", "ziel": name,
             "handelsregister": {"hinweis": "Mehrere Firmen tragen diesen Namen – es wurde bewusst keine ausgewertet. "
                                            "Frage den Nutzer, welche gemeint ist, und rufe das Werkzeug dann mit "
                                            "register_id erneut auf.",
                                 "kandidaten": [{"register_id": f.register_id, "firma": f.name,
                                                 "register": f.register, "gericht": f.ort.gericht, "ort": f.ort.name,
                                                 "aktiv": True} for f in firms]},
             "bericht": f"{BASE_URL}/#/recherche/{fall1}"}
    listing = "\n".join(f"{n}. {f.name} in {f.ort.name} ({f.ort.gericht}, {f.register})" for n, f in enumerate(firms, 1))
    steps = [call("osint_company", name=name, purpose="lieferantenpruefung"), result("osint_company", first),
             ask(f"Es gibt drei Firmen mit diesem Namen – ich habe bewusst noch keine ausgewertet:\n\n{listing}\n\n"
                 "Welche ist dein Lieferant? Der Ort oder die Anschrift reicht."),
             user(rng.choice([f"Die in {target.ort.name}.", f"Die aus {target.ort.name}, glaube ich.",
                              f"Die sitzen in der {target.strasse} in {target.ort.name}."])),
             call("osint_company", name=target.name, purpose="lieferantenpruefung", register_id=target.register_id),
             result("osint_company", company_result(fall2, target))]
    answer = (f"Die {target.name} in {target.ort.name} ist unauffällig:\n\n- Aktiv im Handelsregister ({target.ort.gericht}, "
              f"{target.register}), eingetragen seit {target.seit} [1]\n- Sitz: {target.anschrift} [1]\n- {target.gf.gf}: "
              f"{target.gf.name} [1]\n- Tätigkeit: {target.taetigkeit}\n\nKeine Warnsignale. "
              f"[OSINT-Bericht]({BASE_URL}/#/recherche/{fall2})")
    return b.flow(q, steps, answer)


def f_widerspruch(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    f = w.firma()
    fall = b.fall()
    old_street = rng.choice([s for s in ["Lindenallee", "Mühlenweg", "Hafenstraße", "Am Speicher"] if s != f.strasse])
    old_gf = w.person(f.ort)
    kind = rng.choice(["adresse", "gf"])
    rows = ([{"merkmal": "Anschrift", "werte": {"Handelsregister": f.anschrift,
                                                "Impressum": f"{old_street} {rng.randint(1, 80)}, {f.plz} {f.ort.name}"},
              "anmerkung": "Impressum nennt eine andere Anschrift"}] if kind == "adresse" else
            [{"merkmal": "Geschäftsführung", "werte": {"Handelsregister": f.gf.name, "Impressum": old_gf.name},
              "anmerkung": f"{old_gf.name} ist laut Register ausgeschieden"}])
    extra = {"quellenabgleich": {"verglichen": 6, "abweichungen": 1, "widersprueche": rows},
             "impressum": {"firma": f.name, "seite": f"https://{f.domain}/impressum"}}
    if kind == "gf":
        extra["handelsregister_ausgeschieden"] = [f"{old_gf.name} ({old_gf.gf}, bis {f.seit + 1}-12-31)"]
    res = company_result(fall, f, extra, risiko="gering", punkte=82)
    if kind == "gf":
        res["handelsregister"]["ausgeschieden"] = res.pop("handelsregister_ausgeschieden")
    q = rng.choice([f"Firmenprüfung {f.name}, bitte.", f"Wir wollen bei der {f.name} bestellen. Passt alles?",
                    f"Prüf die {f.name} ({f.domain})."])
    args = {"name": f.name, "purpose": "lieferantenpruefung", "domain": f.domain}
    if kind == "adresse":
        detail = (f"Das Impressum nennt noch eine andere Anschrift ({rows[0]['werte']['Impressum']}) als das Register "
                  f"({f.anschrift}). Meist heißt das: Die Firma ist umgezogen und hat die Website nicht angepasst. "
                  "Für Rechnungen und Verträge gilt die Anschrift laut Register.")
    else:
        detail = (f"Das Impressum nennt noch {old_gf.name} als {old_gf.gf}, laut Register ist {old_gf.sie} "
                  f"ausgeschieden; heute vertritt {f.gf.name}. Die Website ist veraltet – für Unterschriften zählt "
                  f"{f.gf.name}.")
    answer = (f"Die {f.name} ist aktiv eingetragen ({f.ort.gericht}, {f.register}) [1], {f.gf.gf} ist {f.gf.name} [1].\n\n"
              f"**Ein Widerspruch:** {detail}\n\nSonst keine Auffälligkeiten – das ist eher Nachlässigkeit als ein "
              f"Warnsignal. [OSINT-Bericht]({res['bericht']})")
    return b.flow(q, [call("osint_company", **args), result("osint_company", res)], answer, spare=1)


def f_domain_pivot(b: Bau, i: int) -> dict:
    """Von der Domain über das Impressum zur Firma im Register."""
    w, rng = b.w, b.rng
    f = w.firma()
    fall1, fall2 = b.fall(), b.fall()
    age = rng.randint(4, 18)
    q = rng.choice([f"Wer steckt hinter {f.domain}?", f"Wir haben eine Anfrage von {f.email} bekommen. Wer ist das?",
                    f"Prüf die Domain {f.domain}, ein möglicher Kunde."])
    dom = {"fall": fall1, "art": "Domain-Profil", "ziel": f.domain, "risiko": "gering",
           "eckdaten": [{"merkmal": "Registriert", "wert": f"vor {age} Jahren", "quelle": 1},
                        {"merkmal": "E-Mail", "wert": "SPF und DMARC vorhanden", "quelle": 2}],
           "impressum": {"firma": f.name, "anschrift": f.anschrift, "register": f.register,
                         "registergericht": f.ort.gericht, "vertretung": f.gf.name,
                         "seite": f"https://{f.domain}/impressum"},
           "bericht": f"{BASE_URL}/#/recherche/{fall1}"}
    match = rng.random() < 0.75
    reg_f = f if match else w.firma(ort=f.ort)
    if not match:
        reg_f.hrb = f.hrb
    res2 = company_result(fall2, reg_f) if match else {
        "fall": fall2, "art": "Firmenprüfung", "ziel": f.name, "risiko": "hoch", "punkte": 35,
        "befunde": [{"schwere": "hoch", "bereich": "Register", "titel": "Registernummer gehört zu einer anderen Firma",
                     "quellen": [1], "detail": f"{f.ort.gericht} {f.register} ist die {reg_f.name}.",
                     "empfehlung": "Nicht ohne Klärung Geschäfte machen."}],
        "handelsregister": {"hinweis": "Kein eindeutiger Eintrag. Ähnliche Firmen:", "kandidaten": [
            {"register_id": reg_f.register_id, "firma": reg_f.name, "register": reg_f.register,
             "gericht": reg_f.ort.gericht, "ort": reg_f.ort.name, "aktiv": True}]},
        "bericht": f"{BASE_URL}/#/recherche/{fall2}"}
    steps = [call("osint_domain", domain=f.domain, purpose="lieferantenpruefung"), result("osint_domain", dom),
             call("osint_company", name=f"{f.name} {f.register}", purpose="lieferantenpruefung", domain=f.domain,
                  city=f.ort.name), result("osint_company", res2)]
    if match:
        answer = (f"Hinter {f.domain} steht die **{f.name}** in {f.ort.name}:\n\n- Die Domain besteht seit {age} Jahren, "
                  f"Mailserver mit SPF und DMARC [1][2]\n- Das Impressum nennt {f.ort.gericht}, {f.register} – im Register "
                  f"gehört genau diese Nummer zur {f.name}, aktiv seit {f.seit} [1]\n- {f.gf.gf}: {f.gf.name}, in "
                  "Impressum und Register gleich\n\nDomain, Impressum und Register passen zusammen. "
                  f"[Domain-Profil]({dom['bericht']}) · [Firmenprüfung]({res2['bericht']})")
    else:
        answer = (f"Vorsicht: Die Website {f.domain} gibt sich als **{f.name}** aus, aber die Registernummer aus dem "
                  f"Impressum ({f.ort.gericht}, {f.register}) gehört laut Register zur **{reg_f.name}** [1]. Eine "
                  f"Firma namens {f.name} habe ich nicht gefunden.\n\nDas ist ein ernstes Warnsignal – entweder ein "
                  "grober Fehler im Impressum oder eine Seite, die sich mit fremden Daten schmückt. Die "
                  f"{reg_f.name} selbst hat damit wahrscheinlich nichts zu tun. Bevor ihr Geschäfte macht: über eine "
                  f"unabhängig gefundene Telefonnummer klären. [Firmenprüfung]({res2['bericht']})")
    return b.flow(q, steps, answer, spare=0)


def f_websuche(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    f = w.firma()
    paper = rng.choice(ZEITUNGEN)
    slug = paper.lower().replace(" ", "-").replace("ü", "ue").replace("ö", "oe").replace("ä", "ae")
    url = f"https://www.{slug}.example/wirtschaft/{f.domain.split('.')[0]}-{rng.randint(100, 999)}"
    d = w.datum(2024, 2026)
    topic = rng.choice([("neue Halle", f"Die {f.name} baut in {f.ort.name} eine neue Halle und will bis zu 20 Stellen "
                         "schaffen."), ("Auszeichnung", f"Die {f.name} wurde als Ausbildungsbetrieb des Jahres "
                         "ausgezeichnet."), ("Streit", f"Mehrere Handwerksbetriebe werfen der {f.name} vor, Rechnungen "
                         f"verspätet zu bezahlen. {f.gf.name} weist das zurück und spricht von Einzelfällen.")])
    q = rng.choice([f"Gibt es Presse über die {f.name}?", f"Was schreiben die Zeitungen über die {f.kurz}?"])
    search = {"treffer": [{"nr": 1, "titel": f"{f.kurz}: {topic[0]}", "url": url, "datum": de(d),
                           "auszug": topic[1][:140]},
                          {"nr": 2, "titel": f"{f.kurz} – Startseite", "url": f"https://{f.domain}/",
                           "auszug": f"{f.taetigkeit} aus {f.ort.name}"}]}
    page = {"url": url, "titel": f"{f.kurz}: {topic[0]}", "text": f"{paper}, {de(d)}. {topic[1]} " + (
        "Die Firma bestätigte auf Anfrage, die offenen Posten bis Monatsende auszugleichen." if topic[0] == "Streit"
        else f"{f.gf.name} sagte, man sehe „gute Aussichten für die nächsten Jahre“.")}
    steps = [call("web_search", query=f"\"{f.kurz}\" {f.ort.name}"), result("web_search", search),
             call("fetch_webpage", url=url), result("fetch_webpage", page)]
    if topic[0] == "Streit":
        answer = (f"Ja, ein Bericht im {paper} vom {de(d)} [1]: Mehrere Handwerksbetriebe werfen der {f.name} "
                  f"verspätete Zahlungen vor; {f.gf.name} spricht von Einzelfällen, und die Firma kündigte an, offene "
                  "Posten bis Monatsende zu begleichen.\n\nEinordnung: Das ist ein Presse-Hinweis auf "
                  "Zahlungsprobleme, kein Beleg für eine Krise. Sinnvoll wären die Kennzahlen im Bundesanzeiger und "
                  "bei einem größeren Auftrag kürzere Zahlungsziele oder Abschlagszahlungen.")
    else:
        answer = (f"Ja – der {paper} berichtete am {de(d)} [1]: {topic[1]} Negative Meldungen habe ich in den "
                  "Treffern nicht gefunden. Ein einzelner Artikel ist natürlich kein vollständiges Bild; für eine "
                  "gründliche Prüfung kann ich eine Firmenprüfung mit Presseauswertung machen.")
    return b.flow(q, steps, answer)


def f_akte_notiz(b: Bau, i: int) -> dict:
    w, rng = b.w, b.rng
    f = w.firma()
    akte = f"Lieferant {f.kurz}"
    q = rng.choice([f"Halte in der Akte „{akte}“ fest, was wir bisher wissen: Register passt, Impressum veraltet, "
                    "keine Sanktionstreffer.", f"Schreib eine Zusammenfassung in die Akte „{akte}“: Firma aktiv, Impressum "
                    "nennt alte Adresse, Sanktionslisten ohne Treffer."])
    content = (f"**Stand der Prüfung {f.name}**\n\n- Handelsregister: aktiv, {f.ort.gericht} {f.register}, "
               f"{f.gf.gf} {f.gf.name} (amtlich)\n- Impressum: nennt eine veraltete Anschrift (Selbstauskunft, "
               "Hinweis an die Firma sinnvoll)\n- Sanktionslisten: kein Treffer\n\n**Offen:** Kennzahlen aus dem "
               "Bundesanzeiger.")
    link = f"[{akte}](/#/recherche/akte/{b.fall()[:8]})"
    steps = [call("osint_dossier_add", content=content, title="Zwischenstand", dossier=akte),
             result("osint_dossier_add", {"akte": akte, "eintrag": "Zwischenstand", "art": "Notiz",
                                          "inhalt": content[:400],
                                          "hinweis": "Gespeichert und als Ergänzung von Ægis gekennzeichnet. Sag dem "
                                                     f"Nutzer kurz, was du festgehalten hast: {link}."})]
    answer = (f"Ist in der Akte: ein Eintrag „Zwischenstand“ mit den Registerdaten (amtlich), dem veralteten Impressum "
              f"und dem sauberen Sanktionscheck, dazu als offener Punkt die Kennzahlen. {link}")
    return b.flow(q, steps, answer)


FIRMEN = [f_kandidaten, f_widerspruch, f_domain_pivot, f_websuche, f_akte_notiz, f_domain_pivot]


def firmen(b: Bau, i: int) -> dict:
    return FIRMEN[i % len(FIRMEN)](b, i)


__all__ = ["personen", "firmen", "person_result", "company_result", "candidate", "ORTE"]
