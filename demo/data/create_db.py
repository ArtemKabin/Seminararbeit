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
