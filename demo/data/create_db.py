"""
Erzeugt die Demo-Datenbank `shop.db` (SQLite) fuer die Text2SQL-Demo.

Szenario: ein fiktiver Online-Haendler ("Nordlicht Handel GmbH") mit 13 Tabellen.
Nur 6 davon sind fuer typische Umsatzfragen relevant; die anderen 7 sind
"Ablenkung" und zeigen, warum Schema Linking (Kap. 4.1) noetig ist.

Einige Spalten sind absichtlich kryptisch benannt (z. B. `f_sal_gross`,
`disc_amt`). Ohne Semantic Layer (Kap. 4.3) muss das LLM raten, was sie bedeuten.

Aufruf:  python data/create_db.py
"""
import os
import random
import sqlite3
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "shop.db")

rnd = random.Random(42)  # deterministisch -> reproduzierbarer Benchmark

REGIONS = [(1, "Nord"), (2, "Süd"), (3, "West"), (4, "Ost")]
CITIES = {
    1: ["Hamburg", "Bremen", "Kiel", "Hannover"],
    2: ["München", "Stuttgart", "Karlsruhe", "Nürnberg", "Freiburg"],
    3: ["Köln", "Düsseldorf", "Dortmund", "Essen"],
    4: ["Berlin", "Leipzig", "Dresden", "Rostock"],
}
FIRST = ["Anna", "Ben", "Clara", "David", "Emma", "Felix", "Greta", "Hannes", "Ida", "Jonas",
         "Klara", "Lukas", "Mia", "Noah", "Olivia", "Paul", "Quirin", "Rosa", "Simon", "Tina",
         "Uwe", "Vera", "Werner", "Xenia", "Yusuf", "Zoe"]
LAST = ["Müller", "Schmidt", "Schneider", "Fischer", "Weber", "Meyer", "Wagner", "Becker",
        "Schulz", "Hoffmann", "Koch", "Richter", "Klein", "Wolf", "Neumann", "Schwarz"]
COMPANIES = ["Alpha", "Bergmann", "Contor", "Delta", "Elbe", "Falke", "Genius", "Hanse",
             "Isar", "Jade", "Kraft", "Lindner", "Merkur", "Nova", "Optima", "Polaris"]
COMPANY_SUFFIX = ["GmbH", "AG", "KG", "OHG", "UG"]

PRODUCTS = {
    "Elektronik": [("Kopfhörer Pro X", 89), ("Bluetooth-Lautsprecher", 49), ("Smartwatch S3", 159),
                   ("USB-C Ladegerät", 15), ("E-Reader Lumen", 99), ("Webcam HD", 39),
                   ("Powerbank 20k", 25), ("Tablet Tab 10", 219)],
    "Haushalt":   [("Kaffeemaschine Barista", 129), ("Wasserkocher", 22), ("Mixer Turbo", 45),
                   ("Staubsauger-Roboter", 199), ("Pfannenset 3-tlg.", 59), ("Messerblock", 35),
                   ("Toaster Retro", 28), ("Luftreiniger", 110)],
    "Garten":     [("Akku-Rasenmäher", 249), ("Gartenschlauch 25m", 19), ("Hochbeet Holz", 79),
                   ("Heckenschere", 65), ("Gartenstuhl", 30), ("Grill Kugel 57", 139),
                   ("Pflanzenerde 50L", 6), ("Solarleuchte 4er", 18)],
    "Sport":      [("Yogamatte", 14), ("Hantelset 20kg", 55), ("Laufschuhe Swift", 69),
                   ("Fahrradhelm", 35), ("Fitnesstracker", 45), ("Trinkflasche", 8),
                   ("Springseil", 5), ("Sporttasche", 22)],
    "Bücher":     [("Kochbuch Saisonal", 12), ("Roman Nordwind", 9), ("Reiseführer Alpen", 11),
                   ("SQL für Einsteiger", 18), ("Kinderbuch Mond", 7), ("Bildband Meer", 21),
                   ("Ratgeber Garten", 10), ("Krimi Hafen", 8)],
}
MARKUP = {"Elektronik": 1.35, "Haushalt": 1.55, "Garten": 1.6, "Sport": 1.8, "Bücher": 1.45}
# Saisonalitaet je Kategorie (Monat -> Faktor)
SEASON = {
    "Garten": {3: 1.6, 4: 2.2, 5: 2.4, 6: 2.0, 7: 1.6, 8: 1.2, 11: 0.4, 12: 0.4, 1: 0.3, 2: 0.5},
    "Elektronik": {11: 2.0, 12: 2.6},
    "Bücher": {12: 1.9, 7: 1.2},
    "Sport": {1: 2.0, 2: 1.4, 9: 1.2},
}

SCHEMA = """
CREATE TABLE regions (
    region_id   INTEGER PRIMARY KEY,
    region_name TEXT NOT NULL
);
CREATE TABLE customers (
    cust_id    INTEGER PRIMARY KEY,
    cust_name  TEXT NOT NULL,
    email      TEXT,
    city       TEXT,
    region_id  INTEGER REFERENCES regions(region_id),
    segment    TEXT,
    signup_dt  TEXT
);
CREATE TABLE suppliers (
    sup_id   INTEGER PRIMARY KEY,
    sup_name TEXT,
    country  TEXT
);
CREATE TABLE products (
    prod_id   INTEGER PRIMARY KEY,
    prod_name TEXT NOT NULL,
    category  TEXT,
    unit_cost REAL,
    list_prc  REAL,
    sup_id    INTEGER REFERENCES suppliers(sup_id)
);
CREATE TABLE orders (
    ord_id  INTEGER PRIMARY KEY,
    cust_id INTEGER REFERENCES customers(cust_id),
    ord_dt  TEXT,
    status  TEXT,
    channel TEXT
);
CREATE TABLE order_items (
    item_id     INTEGER PRIMARY KEY,
    ord_id      INTEGER REFERENCES orders(ord_id),
    prod_id     INTEGER REFERENCES products(prod_id),
    qty         INTEGER,
    f_sal_gross REAL,
    disc_amt    REAL
);
CREATE TABLE refunds (
    ref_id  INTEGER PRIMARY KEY,
    ord_id  INTEGER REFERENCES orders(ord_id),
    ref_amt REAL,
    ref_dt  TEXT,
    reason  TEXT
);
CREATE TABLE employees (
    emp_id    INTEGER PRIMARY KEY,
    emp_name  TEXT,
    dept      TEXT,
    hire_dt   TEXT,
    region_id INTEGER REFERENCES regions(region_id)
);
CREATE TABLE warehouses (
    wh_id     INTEGER PRIMARY KEY,
    wh_name   TEXT,
    region_id INTEGER REFERENCES regions(region_id)
);
CREATE TABLE stock_levels (
    wh_id       INTEGER REFERENCES warehouses(wh_id),
    prod_id     INTEGER REFERENCES products(prod_id),
    qty_on_hand INTEGER,
    last_upd    TEXT,
    PRIMARY KEY (wh_id, prod_id)
);
CREATE TABLE mkt_campaigns (
    camp_id    INTEGER PRIMARY KEY,
    camp_name  TEXT,
    channel    TEXT,
    start_dt   TEXT,
    end_dt     TEXT,
    budget_eur REAL
);
CREATE TABLE web_sessions (
    sess_id    INTEGER PRIMARY KEY,
    cust_id    INTEGER REFERENCES customers(cust_id),
    sess_dt    TEXT,
    device     TEXT,
    page_views INTEGER
);
CREATE TABLE support_tickets (
    tkt_id        INTEGER PRIMARY KEY,
    cust_id       INTEGER REFERENCES customers(cust_id),
    opened_dt     TEXT,
    prio          TEXT,
    cat           TEXT,
    resolved_flag INTEGER
);
CREATE INDEX ix_orders_cust ON orders(cust_id);
CREATE INDEX ix_orders_dt ON orders(ord_dt);
CREATE INDEX ix_items_ord ON order_items(ord_id);
CREATE INDEX ix_items_prod ON order_items(prod_id);
CREATE INDEX ix_refunds_ord ON refunds(ord_id);
CREATE INDEX ix_cust_region ON customers(region_id);
"""

START = date(2025, 1, 1)
END = date(2026, 10, 31)


def rand_date(a: date, b: date) -> date:
    return a + timedelta(days=rnd.randint(0, (b - a).days))


def umlaut_free(s: str) -> str:
    return (s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
            .replace("ß", "ss").replace(" ", "."))


def build(path: str = DB_PATH) -> str:
    # Erst im Arbeitsspeicher aufbauen, dann in einem Schritt in die Datei kopieren.
    # So entsteht nie eine halb geschriebene Datenbank (wichtig z. B. auf Netz- oder Cloud-Laufwerken).
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA)

    con.executemany("INSERT INTO regions VALUES (?,?)", REGIONS)

    # Lieferanten
    sups = [(1, "Shenzhen Tech Ltd.", "China"), (2, "Haushaltswaren Krause", "Deutschland"),
            (3, "GreenGarden B.V.", "Niederlande"), (4, "FitGear s.r.o.", "Tschechien"),
            (5, "Verlagshaus Lindenbaum", "Deutschland")]
    con.executemany("INSERT INTO suppliers VALUES (?,?,?)", sups)
    sup_by_cat = {"Elektronik": 1, "Haushalt": 2, "Garten": 3, "Sport": 4, "Bücher": 5}

    # Produkte
    prods = []
    pid = 1
    for cat, items in PRODUCTS.items():
        for name, cost in items:
            list_prc = round(cost * MARKUP[cat] + 0.99, 2) - 0.0
            prods.append((pid, name, cat, float(cost), round(list_prc, 2), sup_by_cat[cat]))
            pid += 1
    con.executemany("INSERT INTO products VALUES (?,?,?,?,?,?)", prods)

    # Kunden (Sued ist absichtlich die groesste Region)
    region_weights = [0.22, 0.34, 0.26, 0.18]
    custs = []
    for cid in range(1, 401):
        reg = rnd.choices([1, 2, 3, 4], weights=region_weights)[0]
        if rnd.random() < 0.25:
            seg = "B2B"
            name = f"{rnd.choice(COMPANIES)} {rnd.choice(['Logistik', 'Technik', 'Bau', 'Service', 'Handel'])} {rnd.choice(COMPANY_SUFFIX)}"
            mail = f"einkauf@{umlaut_free(name.split()[0])}{cid}.de"
        else:
            seg = "B2C"
            fn, ln = rnd.choice(FIRST), rnd.choice(LAST)
            name = f"{fn} {ln}"
            mail = f"{umlaut_free(fn)}.{umlaut_free(ln)}{cid}@mail.de"
        custs.append((cid, name, mail, rnd.choice(CITIES[reg]), reg, seg,
                      rand_date(date(2023, 1, 1), date(2026, 9, 30)).isoformat()))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?)", custs)
    cust_seg = {c[0]: c[5] for c in custs}
    cust_signup = {c[0]: c[6] for c in custs}
    cust_ids = [c[0] for c in custs]
    # Manche Kunden kaufen deutlich mehr (Pareto)
    cust_w = [min(rnd.paretovariate(1.6), 6.0) * (3 if cust_seg[c] == "B2B" else 1) for c in cust_ids]

    prods_by_cat = {}
    for p in prods:
        prods_by_cat.setdefault(p[2], []).append(p)
    cats = list(PRODUCTS.keys())

    orders, items, refunds = [], [], []
    oid, iid, rid = 1, 1, 1
    d = START
    while d <= END:
        # Wachstum ueber die Zeit + Wochenendeffekt
        months = (d.year - START.year) * 12 + d.month - 1
        base = 4.0 + months * 0.12 + (1.5 if d.weekday() >= 5 else 0)
        if d.month in (11, 12):
            base *= 1.5
        n = max(0, int(rnd.gauss(base, 1.5)))
        for _ in range(n):
            cid = rnd.choices(cust_ids, weights=cust_w)[0]
            if cust_signup[cid] > d.isoformat():
                continue
            r = rnd.random()
            status = "cancelled" if r < 0.07 else ("returned" if r < 0.12 else "delivered")
            channel = rnd.choices(["web", "app", "shop"], weights=[0.55, 0.3, 0.15])[0]
            orders.append((oid, cid, d.isoformat(), status, channel))
            total = 0.0
            n_items = rnd.choices([1, 2, 3, 4], weights=[0.5, 0.28, 0.15, 0.07])[0]
            cat_w = [SEASON.get(c, {}).get(d.month, 1.0) for c in cats]
            for _ in range(n_items):
                cat = rnd.choices(cats, weights=cat_w)[0]
                p = rnd.choice(prods_by_cat[cat])
                qty = rnd.choices([1, 2, 3, 5, 10], weights=[0.7, 0.17, 0.07, 0.04, 0.02])[0]
                if cust_seg[cid] == "B2B" and rnd.random() < 0.4:
                    qty *= 3
                gross = round(p[4] * qty, 2)
                disc = round(gross * rnd.choice([0, 0, 0, 0.05, 0.1, 0.15]), 2)
                items.append((iid, oid, p[0], qty, gross, disc))
                total += gross - disc
                iid += 1
            if status == "returned":
                refunds.append((rid, oid, round(total, 2),
                                (d + timedelta(days=rnd.randint(5, 20))).isoformat(), "Retoure"))
                rid += 1
            elif status == "delivered" and rnd.random() < 0.03:
                refunds.append((rid, oid, round(total * rnd.choice([0.1, 0.2, 0.3]), 2),
                                (d + timedelta(days=rnd.randint(3, 30))).isoformat(), "Kulanz"))
                rid += 1
            oid += 1
        d += timedelta(days=1)

    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)
    con.executemany("INSERT INTO order_items VALUES (?,?,?,?,?,?)", items)
    con.executemany("INSERT INTO refunds VALUES (?,?,?,?,?)", refunds)

    # --- "Ablenkungs"-Tabellen ---------------------------------------------
    depts = ["Vertrieb", "Logistik", "Kundenservice", "Marketing", "IT", "Controlling"]
    emps = [(e, f"{rnd.choice(FIRST)} {rnd.choice(LAST)}", rnd.choice(depts),
             rand_date(date(2015, 1, 1), date(2026, 6, 1)).isoformat(), rnd.randint(1, 4))
            for e in range(1, 61)]
    con.executemany("INSERT INTO employees VALUES (?,?,?,?,?)", emps)

    whs = [(1, "Lager Hamburg", 1), (2, "Lager München", 2), (3, "Lager Dortmund", 3), (4, "Lager Leipzig", 4)]
    con.executemany("INSERT INTO warehouses VALUES (?,?,?)", whs)
    stock = [(w[0], p[0], rnd.randint(0, 400), "2026-10-31") for w in whs for p in prods]
    con.executemany("INSERT INTO stock_levels VALUES (?,?,?,?)", stock)

    camps = []
    cdt = date(2025, 1, 15)
    for c in range(1, 25):
        camps.append((c, f"Kampagne {c:02d}", rnd.choice(["Newsletter", "Social Media", "Suchmaschine", "Print"]),
                      cdt.isoformat(), (cdt + timedelta(days=21)).isoformat(), float(rnd.randint(2, 30) * 500)))
        cdt += timedelta(days=27)
    con.executemany("INSERT INTO mkt_campaigns VALUES (?,?,?,?,?,?)", camps)

    sess = [(s, rnd.choice(cust_ids), rand_date(START, END).isoformat(),
             rnd.choice(["desktop", "mobile", "tablet"]), rnd.randint(1, 30)) for s in range(1, 6001)]
    con.executemany("INSERT INTO web_sessions VALUES (?,?,?,?,?)", sess)

    tks = [(t, rnd.choice(cust_ids), rand_date(START, END).isoformat(),
            rnd.choice(["niedrig", "mittel", "hoch"]),
            rnd.choice(["Lieferung", "Rechnung", "Defekt", "Rücksendung", "Sonstiges"]),
            1 if rnd.random() < 0.85 else 0) for t in range(1, 701)]
    con.executemany("INSERT INTO support_tickets VALUES (?,?,?,?,?,?)", tks)

    con.commit()
    tmp = path + ".tmp"
    for f in (tmp, path + "-journal", tmp + "-journal"):
        if os.path.exists(f):
            os.remove(f)
    dest = sqlite3.connect(tmp)
    dest.execute("PRAGMA journal_mode = OFF")
    con.backup(dest)
    dest.close()
    con.close()
    os.replace(tmp, path)
    return path


if __name__ == "__main__":
    p = build()
    con = sqlite3.connect(p)
    tabs = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    print(f"Datenbank erstellt: {p}")
    for t in tabs:
        print(f"  {t:<16} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:>6} Zeilen")
