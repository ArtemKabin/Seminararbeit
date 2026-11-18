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


class GuardedDatabase:
    """Read-only-Zugriff auf die Datenbank mit Rollenrechten (RLS/CLS) und Limits."""

    def __init__(self, db_path: str, role: str, semantic: dict, max_rows: int = 200, timeout_s: float = 5.0):
        roles = semantic.get("roles", {})
        if role not in roles:
            raise ValueError(f"Unbekannte Rolle '{role}'. Verfuegbar: {', '.join(roles)}")
        self.role = role
        self.role_cfg = roles[role]
        self.max_rows = max_rows
        self.timeout_s = timeout_s
        self.db_path = db_path
        self._deadline = None
        self._masked = {tuple(c.lower().split(".", 1)) for c in self.role_cfg.get("masked_columns", [])}

        uri = f"file:{db_path}?mode=ro"
        # Metadaten-Verbindung (nur intern, fuer Schema-Informationen)
        self.meta = sqlite3.connect(uri, uri=True, check_same_thread=False)
        # Abfrage-Verbindung mit allen Guardrails
        self.conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._install_row_level_security()
        self.conn.execute("PRAGMA query_only = ON")
        self.conn.set_authorizer(self._authorizer)
        self.conn.set_progress_handler(self._progress, 5000)

    # -- Schutzschichten ------------------------------------------------------
    def _install_row_level_security(self):
        for table, where in self.role_cfg.get("row_filters", {}).items():
            self.conn.execute(f'CREATE TEMP VIEW "{table}" AS SELECT * FROM main."{table}" WHERE {where}')

    def _authorizer(self, action, arg1, arg2, dbname, source):
        if action not in _ALLOWED_ACTIONS:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ:
            if arg1 and arg1.lower().startswith("sqlite_"):
                return sqlite3.SQLITE_DENY
            if arg1 and arg2 and (arg1.lower(), arg2.lower()) in self._masked:
                return sqlite3.SQLITE_IGNORE  # Column-Level Security: Wert wird NULL
        return sqlite3.SQLITE_OK

    def _progress(self):
        if self._deadline is not None and time.perf_counter() > self._deadline:
            return 1  # bricht die Abfrage ab ("interrupted")
        return 0

    # -- Oeffentliche Methoden -----------------------------------------------
    def validate(self, sql: str) -> dict:
        """Prueft Policy + Syntax + Schema-Bezug, ohne die Abfrage auszufuehren."""
        try:
            clean = check_policy(sql)
        except GuardrailViolation as e:
            return {"ok": False, "stage": "guardrail", "error": str(e)}
        try:
            plan_rows = self.conn.execute("EXPLAIN QUERY PLAN " + clean).fetchall()
        except sqlite3.DatabaseError as e:
            return {"ok": False, "stage": "syntax", "error": f"{type(e).__name__}: {e}"}
        plan = [r[-1] for r in plan_rows]
        full_scans = [p for p in plan if p.startswith("SCAN") and "USING" not in p]
        warnings = []
        if len(full_scans) >= 4:
            warnings.append(f"Kostenhinweis: {len(full_scans)} Full Table Scans im Ausfuehrungsplan.")
        return {"ok": True, "stage": "validated", "sql": clean, "plan": plan, "warnings": warnings}

    def execute(self, sql: str, max_rows: int = None) -> dict:
        """Fuehrt eine (validierte) Abfrage read-only mit Zeit- und Zeilenlimit aus."""
        max_rows = min(max_rows or self.max_rows, self.max_rows)
        v = self.validate(sql)
        if not v["ok"]:
            return v
        t0 = time.perf_counter()
        self._deadline = t0 + self.timeout_s
        try:
            cur = self.conn.execute(v["sql"])
            rows = cur.fetchmany(max_rows + 1)
            cols = [d[0] for d in cur.description or []]
            cur.close()
        except sqlite3.OperationalError as e:
            msg = str(e)
            if "interrupted" in msg:
                msg = f"Abfrage nach {self.timeout_s:g}s abgebrochen (Ausfuehrungslimit). Abfrage vereinfachen oder filtern."
            return {"ok": False, "stage": "execution", "error": msg}
        except sqlite3.DatabaseError as e:
            return {"ok": False, "stage": "execution", "error": f"{type(e).__name__}: {e}"}
        finally:
            self._deadline = None
        truncated = len(rows) > max_rows
        rows = [list(r) for r in rows[:max_rows]]
        return {
            "ok": True, "stage": "executed", "sql": v["sql"], "columns": cols, "rows": rows,
            "row_count": len(rows), "truncated": truncated,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "plan": v.get("plan", []), "warnings": v.get("warnings", []),
            "applied_policies": self.policy_summary(),
        }

    def policy_summary(self) -> list:
        s = ["Read-only-Verbindung (mode=ro, query_only)", "Nur ein SELECT pro Anfrage",
             f"Max. {self.max_rows} Zeilen", f"Zeitlimit {self.timeout_s:g}s"]
        if self.role_cfg.get("row_filters"):
            s.append("Row-Level Security: " + self.role_cfg.get("description", ""))
        if self.role_cfg.get("masked_columns"):
            s.append("Maskiert: " + ", ".join(self.role_cfg["masked_columns"]))
        return s

    # -- Schema-Informationen (fuer Schema Linking / MCP) ---------------------
    def table_names(self) -> list:
        return [r[0] for r in self.meta.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]

    def columns(self, table: str) -> list:
        return [{"name": r[1], "type": r[2], "pk": bool(r[5])}
                for r in self.meta.execute(f'PRAGMA table_info("{table}")')]

    def foreign_keys(self, table: str) -> list:
        return [{"column": r[3], "ref_table": r[2], "ref_column": r[4]}
                for r in self.meta.execute(f'PRAGMA foreign_key_list("{table}")')]

    def sample_values(self, table: str, column: str, limit: int = 6) -> list:
        """Kleine Werteliste fuer Textspalten mit wenigen Auspraegungen (hilft dem LLM, vgl. BIRD)."""
        if (table.lower(), column.lower()) in self._masked:
            return []
        try:
            n = self.conn.execute(f'SELECT COUNT(DISTINCT "{column}") FROM "{table}"').fetchone()[0]
            if n == 0 or n > 12:
                return []
            return [r[0] for r in self.conn.execute(
                f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL ORDER BY 1 LIMIT {limit}')]
        except sqlite3.DatabaseError:
            return []

    def close(self):
        self.conn.close()
        self.meta.close()
