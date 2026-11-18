"""
Enterprise Guardrails (Kap. 5.3) und Sandbox-Ausfuehrung (Kap. 5.2).

Mehrere unabhaengige Schutzschichten ("defense in depth"):

  1. Statische Pruefung (Policy-Check): genau EIN Statement, nur SELECT/WITH,
     keine schreibenden oder administrativen Schluesselwoerter.
  2. Read-only-Verbindung: SQLite wird mit `mode=ro` geoeffnet und
     `PRAGMA query_only = ON` gesetzt. Selbst wenn Schritt 1 umgangen wuerde,
     kann die Datenbank nicht veraendert werden.
  3. Authorizer: SQLite fragt bei jedem Zugriff nach. Erlaubt sind nur Lese-
     operationen. Maskierte Spalten (Column-Level Security) liefern NULL.
  4. Row-Level Security: Fuer eingeschraenkte Rollen werden TEMP-Views angelegt,
     die die Originaltabellen gleichen Namens ueberdecken (SQLite sucht
     unqualifizierte Namen zuerst im temp-Schema). Jede Abfrage sieht dadurch
     automatisch nur die erlaubten Zeilen, z. B. WHERE region_id = 2.
  5. Kosten-/Ausfuehrungslimits: Zeitlimit ueber einen Progress-Handler,
     Zeilenlimit (Auto-LIMIT), Hinweis auf Full Table Scans aus dem Query-Plan.
"""
import re
import sqlite3
import time

FORBIDDEN = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "REPLACE", "TRUNCATE",
    "ATTACH", "DETACH", "PRAGMA", "VACUUM", "REINDEX", "ANALYZE", "GRANT", "REVOKE",
    "UPSERT", "MERGE", "SAVEPOINT", "RELEASE", "BEGIN", "COMMIT", "ROLLBACK",
}
ALLOWED_START = {"SELECT", "WITH"}

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    _ALLOWED_ACTIONS.add(sqlite3.SQLITE_RECURSIVE)
else:  # aeltere Python-Versionen
    _ALLOWED_ACTIONS.add(33)


class GuardrailViolation(Exception):
    """SQL verletzt eine Sicherheitsregel und wird gar nicht erst ausgefuehrt."""


def _strip_comments_and_strings(sql: str):
    """Gibt (sql_ohne_kommentare, sql_mit_platzhaltern_fuer_strings) zurueck."""
    out_clean, out_masked = [], []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            out_clean.append(" ")
            out_masked.append(" ")
            continue
        if ch in ("'", '"', "`", "["):
            close = "]" if ch == "[" else ch
            j = i + 1
            while j < n:
                if sql[j] == close:
                    if close in ("'", '"') and j + 1 < n and sql[j + 1] == close:
                        j += 2  # escaped quote
                        continue
                    break
                j += 1
            lit = sql[i:j + 1]
            out_clean.append(lit)
            # String-Literale maskieren, Bezeichner (") behalten
            out_masked.append("''" if ch == "'" else lit)
            i = j + 1
            continue
        out_clean.append(ch)
        out_masked.append(ch)
        i += 1
    return "".join(out_clean), "".join(out_masked)


def check_policy(sql: str) -> str:
    """Statische Guardrail-Pruefung. Gibt bereinigtes SQL zurueck oder wirft GuardrailViolation."""
    if not sql or not sql.strip():
        raise GuardrailViolation("Leere Abfrage.")
    clean, masked = _strip_comments_and_strings(sql)
    clean = clean.strip().rstrip(";").strip()
    masked = masked.strip().rstrip(";").strip()
    if ";" in masked:
        raise GuardrailViolation("Mehrere SQL-Anweisungen sind nicht erlaubt (nur genau ein SELECT).")
    tokens = re.findall(r"[A-Za-z_][A-Za-z_0-9]*", masked)
    if not tokens or tokens[0].upper() not in ALLOWED_START:
        raise GuardrailViolation("Nur lesende Abfragen (SELECT / WITH ... SELECT) sind erlaubt.")
    bad = sorted({t.upper() for t in tokens if t.upper() in FORBIDDEN})
    if bad:
        raise GuardrailViolation(f"Verbotene Schluesselwoerter: {', '.join(bad)} (Read-only-Guardrail).")
    if re.search(r"\b(main|temp)\s*\.", masked, re.I) or re.search(r"sqlite_(master|schema|temp)", masked, re.I):
        raise GuardrailViolation("Direkter Zugriff auf Systemtabellen oder Schema-Praefixe (main./temp.) ist nicht erlaubt.")
    return clean
