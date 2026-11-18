"""
MCP-Server (Kap. 4.2): kapselt die Datenbank hinter dem Model Context Protocol.

Der Agent (MCP-Client) kennt weder SQLite noch Dateipfade. Er sieht nur
standardisierte Tools und Resources:

  Tools                         Resources
  -----                         ---------
  list_tables                   semantic://layer   (Semantic Layer, JSON)
  search_schema  (Retrieval)    schema://full      (komplettes Schema)
  get_schema
  get_semantic_layer
  validate_sql   (Sandbox)
  run_query      (read-only)

Alle Sicherheitsregeln (Read-only, RLS, Limits) werden HIER im Server
durchgesetzt, nicht im LLM. Jeder Tool-Aufruf wird im Audit-Log protokolliert.

Transport: JSON-RPC 2.0 ueber stdio (zeilenweise), wie in der MCP-Spezifikation.
Implementiert ohne externe Abhaengigkeiten, damit die Demo ohne pip laeuft.

Start (z. B. fuer Claude Desktop, siehe README):
    python mcp_server.py --role admin
"""
import argparse
import datetime as _dt
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
from guardrails import GuardedDatabase  # noqa: E402
from schema_linking import SchemaIndex  # noqa: E402

SERVER_INFO = {"name": "text2sql-reporting-demo", "version": "1.0.0"}
SUPPORTED_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
AUDIT_LOG = os.path.join(config.BASE_DIR, "data", "audit.log")


def _schema(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required}


TOOLS = [
    {"name": "list_tables",
     "description": "Listet alle Tabellen der Reporting-Datenbank mit Kurzbeschreibung.",
     "inputSchema": _schema({}, [])},
    {"name": "search_schema",
     "description": "Schema Linking: findet zu einer Frage die relevanten Tabellen, Join-Pfade, "
                    "passende Kennzahlen/Dimensionen aus dem Semantic Layer und liefert das kommentierte DDL.",
     "inputSchema": _schema({"question": {"type": "string"}, "top_k": {"type": "integer", "default": 3}}, ["question"])},
    {"name": "get_schema",
     "description": "Kommentiertes DDL fuer die angegebenen Tabellen.",
     "inputSchema": _schema({"tables": {"type": "array", "items": {"type": "string"}}}, ["tables"])},
    {"name": "get_semantic_layer",
     "description": "Verbindliche Kennzahl-Definitionen, Dimensionen und Geschaeftsregeln.",
     "inputSchema": _schema({}, [])},
    {"name": "validate_sql",
     "description": "Prueft eine SQL-Abfrage in der Sandbox (Guardrails, Syntax, Spalten), ohne sie auszufuehren.",
     "inputSchema": _schema({"sql": {"type": "string"}}, ["sql"])},
    {"name": "run_query",
     "description": "Fuehrt eine lesende SQL-Abfrage (SQLite) aus. Nur SELECT, Ergebnis begrenzt, "
                    "Zeilen- und Spaltenrechte der Rolle werden automatisch angewendet.",
     "inputSchema": _schema({"sql": {"type": "string"}, "max_rows": {"type": "integer", "default": 50}}, ["sql"])},
]

RESOURCES = [
    {"uri": "semantic://layer", "name": "Semantic Layer", "mimeType": "application/json",
     "description": "Kennzahlen, Dimensionen, Regeln"},
    {"uri": "schema://full", "name": "Datenbankschema", "mimeType": "text/plain",
     "description": "Komplettes kommentiertes Schema"},
]


class Text2SQLServer:
    def __init__(self, role: str):
        config.ensure_db()
        self.role = role
        self.sem = config.load_semantic_layer()
        self.db = GuardedDatabase(config.DB_PATH, role, self.sem, config.MAX_ROWS, config.QUERY_TIMEOUT_S)
        self.index = SchemaIndex(self.db, self.sem)

    # -- Tool-Implementierungen ---------------------------------------------
    def list_tables(self):
        return [{"name": t, "description": self.sem["tables"].get(t, {}).get("description", "")}
                for t in self.index.tables]

    def search_schema(self, question, top_k=3):
        link = self.index.link(question, top_k=top_k)
        names = [t["name"] for t in link["tables"]]
        link["ddl"] = self.index.ddl(names)
        link["semantic_context"] = self.index.semantic_context(link["metrics"], link["dimensions"])
        link.pop("ranking", None)
        return link

    def get_schema(self, tables):
        valid = [t for t in tables if t in self.index.tables]
        return {"tables": valid, "ddl": self.index.ddl(valid)}

    def get_semantic_layer(self):
        return {k: self.sem[k] for k in ("rules", "metrics", "dimensions", "aliases", "reference_date")}

    def validate_sql(self, sql):
        return self.db.validate(sql)

    def run_query(self, sql, max_rows=50):
        return self.db.execute(sql, max_rows=max_rows)

    # -- Protokoll -------------------------------------------------------------
    def _audit(self, tool, args, result):
        try:
            entry = {"ts": _dt.datetime.now().isoformat(timespec="seconds"), "role": self.role, "tool": tool,
                     "args": args, "ok": result.get("ok", True) if isinstance(result, dict) else True,
                     "error": result.get("error") if isinstance(result, dict) else None}
            with open(AUDIT_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def call_tool(self, name, args):
        fn = getattr(self, name, None)
        if name not in {t["name"] for t in TOOLS} or fn is None:
            raise KeyError(f"Unbekanntes Tool: {name}")
        result = fn(**(args or {}))
        self._audit(name, args, result)
        return result
