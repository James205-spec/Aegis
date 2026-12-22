"""Template „Prüfbare Aufgaben“ (roadmap T9): tasks whose answer a program can check – made for GRPO, useful for plain training too.

Four kinds, all generated without AI and invented:

- calculating in the head: a small office calculation in two or three steps, the last line is always ``Ergebnis: …``,
- calculator and dates: the right tool with the right arguments, or no tool where none is needed,
- facts with a source: three or four numbered finds, the answer names the fact and the number of the find it comes from,
- not in the sources: the same finds, but nobody says what was asked – the right answer is to say so.
"""
from __future__ import annotations

import datetime as dt
import random

from . import preset_deutsch as pd

DESCRIPTION = ("Aufgaben, bei denen ein Programm die Antwort prüfen kann: Rechnen mit Ergebniszeile, Taschenrechner und Kalender mit "
               "den richtigen Angaben, Fakten mit der richtigen Quelle und Fragen, auf die die Quellen keine Antwort geben. "
               "Gemacht für das Belohnungstraining (GRPO) mit kleinen Modellen, geht auch als normales Training. Alles erfunden.")
SYSTEM = ("Du bist {name}, der KI-Assistent von {firma}. Antworte kurz und auf Deutsch. Bei Rechnungen steht in der letzten Zeile "
          "„Ergebnis:“ mit der Zahl. Stehen in der Frage nummerierte Quellen, nenne hinter der Aussage die Nummer der Quelle in "
          "eckigen Klammern. Geben die Quellen nichts her, sag das.")
SIZES = {"kompakt": {"label": "Kompakt", "factor": 0.35, "hint": "rund 200 Aufgaben – zum Ausprobieren"},
         "mittel": {"label": "Mittel", "factor": 1.0, "hint": "rund 600 Aufgaben – Standard"},
         "gross": {"label": "Groß", "factor": 2.5, "hint": "rund 1.500 Aufgaben – für eine Nacht"}}
DEFAULT_SIZE = "mittel"
SEED = 909
BASE = {"rechnen": 180, "werkzeug": 200, "quelle": 160, "fehlt": 60}
PARTS = {"rechnen": "Rechnen", "werkzeug": "Rechner und Kalender", "quelle": "Fakten mit Quelle", "fehlt": "Nicht in den Quellen"}
TESTS_PER_KIND = {"rechnen": 8, "werkzeug": 8, "quelle": 6, "fehlt": 3}

THINGS = ["Bürostühle", "Monitore", "Headsets", "Druckerpatronen", "Tastaturen", "Schreibtischlampen", "Aktenordner", "Laptoptaschen",
          "Whiteboards", "Funkmäuse"]
FIRST = ["Mara", "Jonas", "Elif", "Tobias", "Nina", "Piotr", "Lea", "Henrik", "Samira", "Oskar"]
LAST = ["Grauwig", "Thalholt", "Birkenau", "Sommerlath", "Kestner", "Wolfram", "Öztal", "Lindqvist", "Ferner", "Dahlbeck"]
FIRMS = ["Talblick Bau GmbH", "Rabenfels Logistik e. K.", "Wasserturm Reinigung GmbH", "Nordlicht Solar GmbH", "Seeadler Catering UG",
         "Kupferkessel Brauerei KG", "Birkenhof Gartenbau GmbH", "Hafenkante Werbung GmbH"]
CITIES = ["Rostock", "Bremen", "Kassel", "Ulm", "Lübeck", "Erfurt", "Trier", "Bielefeld"]


def _euro(value: float) -> str:
    return pd.euro(value)


# --- Calculating without a tool ------------------------------------------------------------------------------------
def _head(rng: random.Random) -> dict:
    kind = rng.choice(["summe", "rabatt", "mwst", "anteil", "stunden", "teilen"])
    thing, n = rng.choice(THINGS), rng.randint(2, 24)
    price = rng.choice([4, 5, 8, 9, 12, 15, 18, 20, 24, 25, 30, 35, 45, 60, 75, 80, 120, 150, 240])
    total = n * price
    if kind == "summe":
        fee = rng.choice([5, 9, 12, 15, 20])
        question = f"Wir bestellen {n} {thing} zu je {price} Euro, dazu kommen {fee} Euro Versand. Was kostet das zusammen?"
        steps, result = f"{n} × {price} = {total}\n{total} + {fee} = {total + fee}", _euro(total + fee)
    elif kind == "rabatt":
        off = rng.choice([5, 10, 20, 25, 50])
        cut = total * off / 100
        question = f"{n} {thing} kosten je {price} Euro. Wir bekommen {off} % Rabatt auf alles. Wie viel zahlen wir?"
        steps, result = f"{n} × {price} = {total}\n{off} % von {total} = {_euro(cut)}", _euro(total - cut)
    elif kind == "mwst":
        net = rng.choice([100, 200, 300, 400, 500, 600, 800, 1000, 1200, 1500, 2000])
        question = f"Ein Angebot lautet auf {net} Euro netto. Wie hoch ist der Betrag mit 19 % Mehrwertsteuer?"
        steps, result = f"19 % von {net} = {_euro(net * 0.19)}", _euro(net * 1.19)
    elif kind == "anteil":
        whole = rng.choice([20, 25, 40, 50, 80, 120, 200, 400])
        pct = rng.choice([p for p in (5, 10, 15, 20, 25, 30, 40, 60, 75, 80) if whole * p % 100 == 0])
        question = f"Von {whole} Rechnungen sind {pct} % bezahlt. Wie viele sind noch offen?"
        steps, result = f"{pct} % von {whole} = {whole * pct // 100}\n{whole} − {whole * pct // 100}", str(whole - whole * pct // 100)
    elif kind == "stunden":
        people, hours, days = rng.randint(2, 9), rng.choice([4, 5, 6, 7, 8]), rng.randint(2, 5)
        question = f"{people} Leute arbeiten an {days} Tagen je {hours} Stunden. Wie viele Stunden sind das insgesamt?"
        steps, result = f"{people} × {hours} = {people * hours}\n{people * hours} × {days}", str(people * hours * days)
    else:
        parts = rng.choice([2, 3, 4, 5, 6, 8])
        each = rng.randint(6, 90) * 5
        question = f"{_euro(parts * each)} sollen in {parts} gleiche Raten geteilt werden. Wie hoch ist eine Rate?"
        steps, result = f"{parts * each} : {parts} = {each}", _euro(each)
    return {"prompt": question, "response": f"{steps}\nErgebnis: {result}", "source": PARTS["rechnen"]}


# --- Tools ---------------------------------------------------------------------------------------------------------
def _tool(rng: random.Random) -> dict:
    day = dt.date(2026, 1, 5) + dt.timedelta(days=rng.randint(0, 700))
    stamp = f"{day.isoformat()} {rng.randint(8, 17):02d}:{rng.choice([0, 10, 20, 40]):02d}"
    kind = rng.choice(["brutto", "posten", "prozent", "frist", "abstand", "arbeitstage", "ohne"])
    steps: list[dict] = []
    if kind in ("brutto", "posten", "prozent"):
        a, b = rng.randint(120, 9800) + rng.choice([0, 0.5, 0.9, 0.95]), rng.randint(3, 48)
        if kind == "brutto":
            text, expression = f"Wie viel sind {_euro(a)} netto mit 19 % Mehrwertsteuer?", f"{a:g} * 1.19"
        elif kind == "posten":
            unit = rng.randint(3, 240) + rng.choice([0.49, 0.9, 0.99, 0.5])
            text, expression = f"Rechne bitte {b} × {_euro(unit)} aus.", f"{b} * {unit:g}"
        else:
            off = rng.choice([3, 7, 12, 15, 18, 22])
            text, expression = f"Was bleibt von {_euro(a)} nach {off} % Nachlass übrig?", f"{a:g} * (1 - {off} / 100)"
        value = round(pd.calc(expression), 2)
        steps = [pd.call("calculate", expression=expression),
                 pd.result("calculate", {"ausdruck": expression, "ergebnis": value})]
        answer = f"Das sind {_euro(value)}."
    elif kind in ("frist", "arbeitstage"):
        n = rng.choice([5, 7, 10, 14, 21, 30, 45, 60, 90])
        start = day + dt.timedelta(days=rng.randint(0, 20))
        if kind == "frist":
            end = start + dt.timedelta(days=n)
            text, more = f"Die Rechnung ist vom {start:%d.%m.%Y}, zahlbar in {n} Tagen. Wann ist sie fällig?", {"add_days": n}
        else:
            n = min(n, 30)
            end = pd.add_workdays(start, n)
            text, more = f"Welches Datum ist {n} Arbeitstage nach dem {start:%d.%m.%Y}?", {"add_workdays": n}
        steps = [pd.call("date_calculate", start=start.isoformat(), **more),
                 pd.result("date_calculate", {"start": start.isoformat(), "ergebnis": end.isoformat()})]
        answer = f"Am {pd.de_date(end)}."
    elif kind == "abstand":
        start = day + dt.timedelta(days=rng.randint(0, 30))
        end = start + dt.timedelta(days=rng.randint(9, 200))
        text = f"Wie viele Tage liegen zwischen dem {start:%d.%m.%Y} und dem {end:%d.%m.%Y}?"
        steps = [pd.call("date_calculate", start=start.isoformat(), end=end.isoformat()),
                 pd.result("date_calculate", {"start": start.isoformat(), "ende": end.isoformat(), "tage": (end - start).days})]
        answer = f"Es sind {(end - start).days} Tage."
    else:
        text, answer = rng.choice([
            ("Danke, das war’s für heute.", "Gern. Bis zum nächsten Mal!"),
            ("Was heißt „netto“ auf einer Rechnung?", "Netto ist der Betrag ohne Mehrwertsteuer. Mit der Steuer heißt er brutto."),
            ("Wie schreibt man „Mit freundlichen Grüßen“ auf Englisch in einer E-Mail?", "Üblich ist „Kind regards“ oder „Best regards“."),
            ("Kannst du auch Termine ausrechnen?", "Ja. Nenn mir ein Datum und die Frist, dann rechne ich es aus."),
            ("Was ist der Unterschied zwischen Skonto und Rabatt?",
             "Rabatt gibt es auf den Preis selbst, Skonto nur, wenn früh bezahlt wird."),
            ("Guten Morgen!", "Guten Morgen! Womit kann ich helfen?")])
    names = ["calculate", "date_calculate", *rng.sample(["search_knowledge", "create_todo", "web_search"], 1)]
    rng.shuffle(names)
    return {"prompt": text, "response": answer, "source": PARTS["werkzeug"],
            "extra": {"system": pd.heute(stamp), "tools": pd._schemas(names), "steps": steps}}


# --- Facts with a source -------------------------------------------------------------------------------------------
def _finds(rng: random.Random) -> tuple[list[tuple[str, str]], dict[str, tuple[str, str]]]:
    """Finds about two companies, and what can be asked: ``{question: (answer, find)}``."""
    firm, other = rng.sample(FIRMS, 2)
    city, city2 = rng.sample(CITIES, 2)
    boss, boss2 = (f"{rng.choice(FIRST)} {name}" for name in rng.sample(LAST, 2))
    year, year2, number, staff = rng.randint(1991, 2024), rng.randint(1991, 2024), rng.randint(1200, 98000), rng.randint(6, 240)
    sales = rng.randint(2, 60) / 2
    since = dt.date(rng.randint(2015, 2026), rng.randint(1, 12), rng.randint(1, 28))
    finds = [
        ("register", f"Handelsregister {city}, HRB {number}: {firm}, Sitz {city}. Geschäftsführung: {boss}, eingetragen am "
                     f"{since:%d.%m.%Y}."),
        ("website", f"Website der {firm}: Gegründet {year}, heute {staff} Beschäftigte."),
        ("presse", f"Lokalzeitung {city}: Die {firm} meldet {sales:g}".replace(".5", ",5") + " Millionen Euro Umsatz."),
        ("fremd", f"Handelsregister {city2}: {other}, Sitz {city2}. Geschäftsführung: {boss2}. Gegründet {year2}."),
    ]
    money = f"{sales:g}".replace(".", ",")
    questions = {
        f"Wer führt die {firm}?": (f"Geschäftsführung der {firm} ist {boss}", "register"),
        f"Seit wann ist {boss} für die {firm} eingetragen?": (f"{boss} ist seit dem {since:%d.%m.%Y} eingetragen", "register"),
        f"Unter welcher Nummer steht die {firm} im Handelsregister?": (f"Die {firm} steht dort unter HRB {number}", "register"),
        f"Wie viele Beschäftigte hat die {firm}?": (f"Die {firm} hat {staff} Beschäftigte", "website"),
        f"Wann wurde die {firm} gegründet?": (f"Die {firm} wurde {year} gegründet", "website"),
        f"Wie hoch ist der Umsatz der {firm}?": (f"Gemeldet sind {money} Millionen Euro Umsatz", "presse"),
        f"Wer führt die {other}?": (f"Geschäftsführung der {other} ist {boss2}", "fremd"),
        f"Wann wurde die {other} gegründet?": (f"Die {other} wurde {year2} gegründet", "fremd"),
    }
    return finds, questions


def _ask(finds: list[tuple[str, str]], question: str) -> str:
    return question + "\n\n" + "\n".join(f"[{i}] {text}" for i, (_, text) in enumerate(finds, 1))


def _fact(rng: random.Random) -> dict:
    finds, questions = _finds(rng)
    question = rng.choice(list(questions))
    answer, where = questions[question]
    rng.shuffle(finds)
    number = [key for key, _ in finds].index(where) + 1
    return {"prompt": _ask(finds, question), "response": f"{answer} [{number}].", "source": PARTS["quelle"]}


def _missing(rng: random.Random) -> dict:
    finds, questions = _finds(rng)
    question = rng.choice(list(questions))
    finds = [f for f in finds if f[0] != questions[question][1]]
    rng.shuffle(finds)
    return {"prompt": _ask(finds, question), "response": "Das steht nicht in den Quellen.", "source": PARTS["fehlt"]}


MAKERS = {"rechnen": _head, "werkzeug": _tool, "quelle": _fact, "fehlt": _missing}


def counts(size: str = DEFAULT_SIZE) -> dict[str, int]:
    factor = SIZES.get(size, SIZES[DEFAULT_SIZE])["factor"]
    return {k: max(1, round(v * factor)) for k, v in BASE.items()}


def _make(plan: dict[str, int], seed: int) -> list[dict]:
    rng = random.Random(seed)
    out: list[dict] = []
    seen: set[str] = set()
    for part, n in plan.items():
        made = tries = 0
        while made < n and tries < n * 40:
            tries += 1
            item = MAKERS[part](rng)
            key = item["prompt"] + (item.get("extra") or {}).get("system", "")
            if key in seen or (item["prompt"] in seen and (item.get("extra") or {}).get("steps")):
                continue
            seen |= {key, item["prompt"]}
            out.append(item)
            made += 1
    rng.shuffle(out)
    return out


def build(size: str = DEFAULT_SIZE, seed: int = SEED, total: int | None = None) -> list[dict]:
    plan = counts(size)
    if total:
        whole = sum(plan.values())
        plan = {k: max(1, round(total * v / whole)) for k, v in plan.items()}
    return _make(plan, seed)


def tests(seed: int = 31) -> list[dict]:
    known = {i["prompt"] for i in build("gross")}
    spare = _make({k: 3 * v for k, v in TESTS_PER_KIND.items()}, seed)
    out = []
    for part, n in TESTS_PER_KIND.items():
        out += [i for i in spare if i["source"] == PARTS[part] and i["prompt"] not in known][:n]
    return out
