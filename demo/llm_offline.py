"""
Offline-Demo-Modus: simuliert die LLM-Antworten fuer die Beispielfragen.

Gedacht als BACKUP fuer die Praesentation (kein Internet, kein API-Key).
Die Pipeline (MCP-Server, Schema Linking, Guardrails, Sandbox, Korrekturschleife)
laeuft dabei ECHT; nur die Texte, die sonst das LLM schreibt, sind vorbereitet.
Bei einigen Fragen enthaelt der erste SQL-Entwurf absichtlich einen typischen
LLM-Fehler, damit die Self-Correction-Schleife sichtbar wird.
"""
import json
import re
import time

from llm import BaseLLM
from schema_linking import normalize

UMSATZ = "ROUND(SUM(oi.f_sal_gross - oi.disc_amt), 2)"

CASES = [
    {
        "id": "loeschen",
        "match": [[" loesch", " entfern", " delete ", " drop ", " update ", " aendere ", " aendern "]],
        "plan": {"action": "reject",
                 "reason": "Die Reporting-Schnittstelle ist rein lesend. Daten koennen hier nicht geaendert oder geloescht werden."},
    },
    {
        "id": "beste_kunden_unklar",
        "match": [[" beste", " wichtigste", " top ", " staerkste", " wertvollste"], ["kunde"]],
        "exclude": ["umsatz", "bestellung", "marge", "rohertrag", "gewinn", "anzahl", "wie viele"],
        "plan": {"action": "clarify", "reason": "'Beste' ist nicht eindeutig definiert.",
                 "clarification": "Nach welchem Kriterium sollen die besten Kunden bestimmt werden?",
                 "options": ["nach Nettoumsatz", "nach Anzahl Bestellungen", "nach Marge"],
                 "intent": "Ranking der Kunden"},
    },
    {
        "id": "umsatz_region_quartal",
        "match": [["umsatz", "erloes", "revenue"], ["region"]],
        "plan": {"action": "proceed", "reason": "Kennzahl und Dimension eindeutig.",
                 "intent": "Nettoumsatz je Region im 3. Quartal 2026",
                 "metrics": ["nettoumsatz"], "dimensions": ["region"],
                 "filters": ["Zeitraum 2026-07-01 bis 2026-09-30 (letztes Quartal)", "ohne Stornos"],
                 "steps": ["Bestellpositionen mit Bestellungen verbinden", "ueber Kunden der Region zuordnen",
                           "auf Q3 2026 filtern", "je Region summieren"]},
        "broken_sql": f"""SELECT rg.region_name AS region, {UMSATZ} AS nettoumsatz_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
JOIN regions rg ON rg.region_id = o.region_id
WHERE o.status <> 'cancelled' AND o.ord_dt BETWEEN '2026-07-01' AND '2026-09-30'
GROUP BY rg.region_name
ORDER BY nettoumsatz_eur DESC""",
        "diagnosis": "Die Tabelle orders hat keine Spalte region_id. Die Region haengt am Kunden, daher muss ueber customers gejoint werden.",
        "sql": f"""SELECT rg.region_name AS region, {UMSATZ} AS nettoumsatz_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
JOIN customers c ON c.cust_id = o.cust_id
JOIN regions rg ON rg.region_id = c.region_id
WHERE o.status <> 'cancelled' AND o.ord_dt BETWEEN '2026-07-01' AND '2026-09-30'
GROUP BY rg.region_name
ORDER BY nettoumsatz_eur DESC""",
        "naive_sql": """SELECT r.region_name, SUM(oi.f_sal_gross) AS umsatz
FROM regions r
JOIN customers c ON c.region_id = r.region_id
JOIN orders o ON o.cust_id = c.cust_id
JOIN order_items oi ON oi.ord_id = o.ord_id
WHERE o.ord_dt BETWEEN '2026-07-01' AND '2026-09-30'
GROUP BY r.region_name""",
    },
    {
        "id": "umsatz_monat",
        "match": [["umsatz", "erloes", "revenue"], ["monat", "entwickl", "verlauf", "trend"]],
        "plan": {"action": "proceed", "reason": "Zeitreihe des Nettoumsatzes.",
                 "intent": "Monatlicher Nettoumsatz im Jahr 2026", "metrics": ["nettoumsatz"],
                 "dimensions": ["monat"], "filters": ["Jahr 2026", "ohne Stornos"],
                 "steps": ["nach Monat gruppieren", "Nettoumsatz summieren", "chronologisch sortieren"]},
        "sql": f"""SELECT strftime('%Y-%m', o.ord_dt) AS monat, {UMSATZ} AS nettoumsatz_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
WHERE o.status <> 'cancelled' AND strftime('%Y', o.ord_dt) = '2026'
GROUP BY monat
ORDER BY monat""",
        "naive_sql": """SELECT strftime('%m', ord_dt) AS monat, SUM(f_sal_gross) AS umsatz
FROM orders JOIN order_items USING (ord_id)
WHERE ord_dt LIKE '2026%'
GROUP BY monat""",
    },
    {
        "id": "marge_kategorie",
        "match": [["marge", "rohertrag", "gewinn", "deckungsbeitrag"], ["kategor", "warengruppe"]],
        "plan": {"action": "proceed", "reason": "Kennzahl Marge laut Semantic Layer.",
                 "intent": "Marge (Rohertrag) je Produktkategorie, gesamter Zeitraum", "metrics": ["marge"],
                 "dimensions": ["kategorie"], "filters": ["ohne Stornos"],
                 "steps": ["Positionen mit Produkten verbinden", "Marge = Nettoumsatz - Menge x Stueckkosten",
                           "je Kategorie summieren und absteigend sortieren"]},
        "broken_sql": """SELECT p.category AS kategorie,
       ROUND(SUM(oi.f_sal_gross - oi.disc_amt - oi.qty * p.cost), 2) AS marge_eur
FROM order_items oi
JOIN orders o ON o.ord_id = oi.ord_id
JOIN products p ON p.prod_id = oi.prod_id
WHERE o.status <> 'cancelled'
GROUP BY p.category
ORDER BY marge_eur DESC""",
        "diagnosis": "Die Spalte p.cost existiert nicht. Laut Schema heissen die Stueckkosten products.unit_cost.",
        "sql": """SELECT p.category AS kategorie,
       ROUND(SUM(oi.f_sal_gross - oi.disc_amt - oi.qty * p.unit_cost), 2) AS marge_eur,
       ROUND(100.0 * SUM(oi.f_sal_gross - oi.disc_amt - oi.qty * p.unit_cost) / SUM(oi.f_sal_gross - oi.disc_amt), 1) AS marge_prozent
FROM order_items oi
JOIN orders o ON o.ord_id = oi.ord_id
JOIN products p ON p.prod_id = oi.prod_id
WHERE o.status <> 'cancelled'
GROUP BY p.category
ORDER BY marge_eur DESC""",
    },
    {
        "id": "top_kunden_bestellungen",
        "match": [["kunde"], ["bestellung", "auftraeg", "bestellanzahl"]],
        "exclude": ["wie viele kunden", "anzahl kunden"],
        "plan": {"action": "proceed", "reason": "Ranking nach Bestellanzahl.",
                 "intent": "Kunden mit den meisten (nicht stornierten) Bestellungen",
                 "metrics": ["anzahl_bestellungen"], "dimensions": ["kunde"], "filters": ["ohne Stornos"],
                 "steps": ["Bestellungen je Kunde zaehlen", "absteigend sortieren", "Top N"]},
        "sql": """SELECT c.cust_name AS kunde, c.segment, c.city AS stadt, COUNT(DISTINCT o.ord_id) AS anzahl_bestellungen
FROM orders o
JOIN customers c ON c.cust_id = o.cust_id
WHERE o.status <> 'cancelled'
GROUP BY c.cust_id, c.cust_name, c.segment, c.city
ORDER BY anzahl_bestellungen DESC
LIMIT {n}""",
    },
    {
        "id": "top_kunden_marge",
        "match": [["kunde"], ["marge", "rohertrag", "gewinn"]],
        "plan": {"action": "proceed", "reason": "Ranking nach Marge.", "intent": "Kunden mit der hoechsten Marge",
                 "metrics": ["marge"], "dimensions": ["kunde"], "filters": ["ohne Stornos"],
                 "steps": ["Marge je Kunde", "absteigend sortieren", "Top N"]},
        "sql": """SELECT c.cust_name AS kunde, c.segment,
       ROUND(SUM(oi.f_sal_gross - oi.disc_amt - oi.qty * p.unit_cost), 2) AS marge_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
JOIN products p ON p.prod_id = oi.prod_id
JOIN customers c ON c.cust_id = o.cust_id
WHERE o.status <> 'cancelled'
GROUP BY c.cust_id, c.cust_name, c.segment
ORDER BY marge_eur DESC
LIMIT {n}""",
    },
    {
        "id": "top_kunden_umsatz",
        "match": [["kunde"], ["umsatz", "erloes", "revenue"]],
        "exclude": ["wie viele kunden", "anzahl kunden"],
        "plan": {"action": "proceed", "reason": "Ranking nach Nettoumsatz.",
                 "intent": "Kunden mit dem hoechsten Nettoumsatz", "metrics": ["nettoumsatz"],
                 "dimensions": ["kunde"], "filters": ["ohne Stornos"],
                 "steps": ["Nettoumsatz je Kunde", "absteigend sortieren", "Top N"]},
        "sql": f"""SELECT c.cust_name AS kunde, c.segment, c.city AS stadt, {UMSATZ} AS nettoumsatz_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
JOIN customers c ON c.cust_id = o.cust_id
WHERE o.status <> 'cancelled'
GROUP BY c.cust_id, c.cust_name, c.segment, c.city
ORDER BY nettoumsatz_eur DESC
LIMIT {{n}}""",
        "naive_sql": """SELECT c.cust_name, SUM(oi.f_sal_gross) AS umsatz
FROM customers c JOIN orders o ON o.cust_id = c.cust_id JOIN order_items oi ON oi.ord_id = o.ord_id
GROUP BY c.cust_name ORDER BY umsatz DESC LIMIT {n}""",
    },
    {
        "id": "retourenquote_kanal",
        "match": [["retour", "ruecksend"], ["kanal", "channel", "vertriebsweg"]],
        "plan": {"action": "proceed", "reason": "Kennzahl Retourenquote laut Semantic Layer.",
                 "intent": "Retourenquote je Vertriebskanal", "metrics": ["retourenquote"], "dimensions": ["kanal"],
                 "filters": ["ohne Stornos"], "steps": ["Bestellungen je Kanal", "Anteil status='returned'"]},
        "broken_sql": """SELECT o.channel AS kanal,
       ROUND(100.0 * SUM(CASE WHEN o.status = 'Retoure' THEN 1 ELSE 0 END) / COUNT(*), 2) AS retourenquote_prozent
FROM orders o
WHERE o.status <> 'cancelled'
GROUP BY o.channel
ORDER BY retourenquote_prozent DESC""",
        "diagnosis": "Alle Quoten sind 0. Der Statuswert heisst laut Schema 'returned', nicht 'Retoure'.",
        "sql": """SELECT o.channel AS kanal, COUNT(*) AS bestellungen,
       SUM(CASE WHEN o.status = 'returned' THEN 1 ELSE 0 END) AS retouren,
       ROUND(100.0 * SUM(CASE WHEN o.status = 'returned' THEN 1 ELSE 0 END) / COUNT(*), 2) AS retourenquote_prozent
FROM orders o
WHERE o.status <> 'cancelled'
GROUP BY o.channel
ORDER BY retourenquote_prozent DESC""",
        "plausibility": True,
    },
    {
        "id": "warenkorb_segment",
        "match": [["warenkorb", "bestellwert", "aov"]],
        "plan": {"action": "proceed", "reason": "Kennzahl Warenkorb laut Semantic Layer.",
                 "intent": "Durchschnittlicher Warenkorb je Kundensegment 2026", "metrics": ["warenkorb"],
                 "dimensions": ["segment"], "filters": ["Jahr 2026", "ohne Stornos"],
                 "steps": ["Nettoumsatz und Bestellanzahl je Segment", "dividieren"]},
        "sql": f"""SELECT c.segment,
       COUNT(DISTINCT o.ord_id) AS anzahl_bestellungen,
       {UMSATZ} AS nettoumsatz_eur,
       ROUND(SUM(oi.f_sal_gross - oi.disc_amt) / COUNT(DISTINCT o.ord_id), 2) AS warenkorb_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
JOIN customers c ON c.cust_id = o.cust_id
WHERE o.status <> 'cancelled' AND strftime('%Y', o.ord_dt) = '2026'
GROUP BY c.segment
ORDER BY warenkorb_eur DESC""",
    },
    {
        "id": "anzahl_kunden",
        "match": [["wie viele kunden", "anzahl kunden", "anzahl der kunden", "kundenanzahl"]],
        "plan": {"action": "proceed", "reason": "Kennzahl anzahl_kunden.", "intent": "Anzahl aktiver Kunden je Jahr",
                 "metrics": ["anzahl_kunden"], "dimensions": ["jahr"], "filters": ["ohne Stornos"],
                 "steps": ["distinct Kunden je Jahr zaehlen"]},
        "sql": """SELECT strftime('%Y', o.ord_dt) AS jahr, COUNT(DISTINCT o.cust_id) AS aktive_kunden
FROM orders o
WHERE o.status <> 'cancelled'
GROUP BY jahr
ORDER BY jahr""",
    },
    {
        "id": "erstattungen",
        "match": [["erstattung", "refund", "gutschrift"]],
        "plan": {"action": "proceed", "reason": "Kennzahl erstattungen.", "intent": "Erstattungen 2026 je Grund",
                 "metrics": ["erstattungen"], "dimensions": [], "filters": ["Erstattungsdatum 2026"],
                 "steps": ["refunds nach Grund gruppieren"]},
        "sql": """SELECT r.reason AS grund, COUNT(*) AS anzahl, ROUND(SUM(r.ref_amt), 2) AS erstattet_eur
FROM refunds r
WHERE strftime('%Y', r.ref_dt) = '2026'
GROUP BY r.reason
ORDER BY erstattet_eur DESC""",
    },
    {
        "id": "tickets",
        "match": [["ticket", "support", "kundenservice"]],
        "plan": {"action": "proceed", "reason": "Einfache Zaehlung.", "intent": "Offene Support-Tickets nach Prioritaet",
                 "metrics": [], "dimensions": [], "filters": ["resolved_flag = 0"], "steps": ["offene Tickets zaehlen"]},
        "sql": """SELECT t.prio AS prioritaet, t.cat AS anliegen, COUNT(*) AS offene_tickets
FROM support_tickets t
WHERE t.resolved_flag = 0 AND t.prio = 'hoch'
GROUP BY t.prio, t.cat
ORDER BY offene_tickets DESC""",
    },
    {
        "id": "umsatz_kategorie",
        "match": [["umsatz", "erloes", "verkauf"], ["kategor", "warengruppe", "sortiment"]],
        "plan": {"action": "proceed", "reason": "Kennzahl und Dimension eindeutig.",
                 "intent": "Nettoumsatz je Kategorie und Jahr", "metrics": ["nettoumsatz"],
                 "dimensions": ["kategorie", "jahr"], "filters": ["ohne Stornos"], "steps": []},
        "sql": f"""SELECT p.category AS kategorie,
       ROUND(SUM(CASE WHEN strftime('%Y', o.ord_dt) = '2025' THEN oi.f_sal_gross - oi.disc_amt ELSE 0 END), 2) AS umsatz_2025_eur,
       ROUND(SUM(CASE WHEN strftime('%Y', o.ord_dt) = '2026' THEN oi.f_sal_gross - oi.disc_amt ELSE 0 END), 2) AS umsatz_2026_eur
FROM orders o
JOIN order_items oi ON oi.ord_id = o.ord_id
JOIN products p ON p.prod_id = oi.prod_id
WHERE o.status <> 'cancelled'
GROUP BY p.category
ORDER BY umsatz_2026_eur DESC""",
    },
]

UNSUPPORTED = ("Im Offline-Demo-Modus (ohne LLM) sind nur die Beispielfragen hinterlegt. "
               "Fuer freie Fragen bitte einen API-Key konfigurieren (siehe README).")


def find_case(question: str):
    qn = " " + " ".join(re.split(r"[^a-z0-9]+", normalize(question))) + " "
    for case in CASES:
        if any(x in qn for x in case.get("exclude", [])):
            continue
        if all(any(alt in qn for alt in group) for group in case["match"]):
            return case
    return None


def top_n(question: str, default: int = 10) -> int:
    m = re.search(r"top\s*(\d+)|(\d+)\s+(besten|groessten|wichtigsten|kunden)", normalize(question))
    if m:
        return int(m.group(1) or m.group(2))
    return default


def fmt(v) -> str:
    if isinstance(v, float):
        s = f"{v:,.2f}"
    elif isinstance(v, int):
        s = f"{v:,}"
    else:
        return str(v)
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def generic_summary(question: str, columns: list, rows: list) -> str:
    if not rows:
        return "Die Abfrage hat keine Datensaetze geliefert."
    num_idx = [i for i, _ in enumerate(columns) if all(isinstance(r[i], (int, float)) or r[i] is None for r in rows)]
    lab_idx = [i for i in range(len(columns)) if i not in num_idx]
    if not num_idx:
        return f"Die Abfrage liefert {len(rows)} Zeilen."
    if len(rows) == 1 and len(columns) <= 2:
        v = num_idx[-1]
        unit = " EUR" if "eur" in columns[v] else ""
        label = f"{rows[0][1 - v]}: " if len(columns) == 2 else ""
        return f"{label}{columns[v]} = {fmt(rows[0][v])}{unit}."
    if not lab_idx:
        return f"Die Abfrage liefert {len(rows)} Zeilen."
    eur_cols = [i for i in num_idx if "eur" in columns[i] or "prozent" in columns[i]]
    qn = normalize(question)
    in_q = [i for i in eur_cols if columns[i].split("_")[0] in qn]
    v = in_q[-1] if in_q else (eur_cols[0] if eur_cols else num_idx[-1])
    l = max(lab_idx, key=lambda i: len({r[i] for r in rows}))
    unit = " EUR" if "eur" in columns[v] else (" %" if "prozent" in columns[v] or "quote" in columns[v] else "")
    best = max(rows, key=lambda r: r[v] or 0)
    worst = min(rows, key=lambda r: r[v] or 0)
    metric = columns[v].replace("_eur", "").replace("_prozent", "").replace("_", " ")
    txt = f"Den hoechsten Wert ({metric}) hat {best[l]} mit {fmt(best[v])}{unit}"
    if len(rows) > 1:
        txt += f", den niedrigsten {worst[l]} mit {fmt(worst[v])}{unit}"
    txt += f" ({len(rows)} Zeilen)."
    if unit == " EUR" and len(rows) > 1 and any(k in columns[v] for k in ("umsatz", "marge", "erstattet")):
        txt += f" Summe: {fmt(round(sum(r[v] or 0 for r in rows), 2))} EUR."
    if "eur" in columns[v] and ("umsatz" in columns[v] or "marge" in columns[v]):
        txt += " Definition laut Semantic Layer: ohne stornierte Bestellungen, nach Rabatt."
    return txt


class OfflineLLM(BaseLLM):
    provider = "offline"
    model = "demo-skript"

    def describe(self):
        return "offline (Demo-Modus ohne LLM)"

    def _complete(self, task, system, prompt, meta):
        time.sleep(0.25)  # damit die Pipeline-Schritte in der Oberflaeche sichtbar nachvollziehbar sind
        q = meta.get("question", "")
        case = find_case(q)
        n = top_n(q)
        out = ""
        if task == "planner":
            if case is None:
                out = json.dumps({"action": "reject", "reason": UNSUPPORTED})
            else:
                plan = dict(case["plan"])
                if meta.get("clarified") and plan.get("action") == "clarify":
                    plan["action"] = "proceed"
                out = json.dumps(plan, ensure_ascii=False)
        elif task == "coder":
            sql = case.get("broken_sql") or case["sql"]
            out = "```sql\n" + sql.replace("{n}", str(n)) + "\n```"
        elif task == "reflector":
            sql = case["sql"].replace("{n}", str(n))
            diag = case.get("diagnosis") if meta.get("attempt") == 1 and case.get("broken_sql") else \
                "Ergebnis ist plausibel, Abfrage bleibt unveraendert."
            out = f"Diagnose: {diag}\n```sql\n{sql}\n```"
        elif task == "naive":
            if case is None or case["plan"]["action"] != "proceed":
                out = "```sql\nSELECT 'Offline-Modus: Frage nicht hinterlegt' AS hinweis\n```"
            else:
                sql = case.get("naive_sql") or case.get("broken_sql") or case["sql"]
                out = "```sql\n" + sql.replace("{n}", str(n)) + "\n```"
        elif task == "summarizer":
            out = generic_summary(q, meta.get("columns", []), meta.get("rows", []))
        tin = len(system + prompt) // 4
        return out, tin, len(out) // 4
