"""
Agenten-Pipeline (Kap. 3.3, 5.1, 5.2).

    Nutzerfrage
       |
    [1] Planner-Agent      Intention verstehen, Kennzahlen zuordnen, ggf. RUECKFRAGE (Disambiguation)
       |
    [2] Retriever-Agent    Schema Linking ueber MCP (search_schema) -> S_sub + Semantic Layer
       |
    [3] Coder-Agent        SQL aus Plan + S_sub + verbindlichen Kennzahl-Formeln
       |
    [4] Sandbox            MCP validate_sql: Guardrails, Syntax, Spalten (ohne Ausfuehrung)
       |   Fehler? ---> [5] Reflector-Agent: SQL_{k+1} = LLM_Correct(SQL_k, ErrorTrace_k, S_sub)
       |                     (max. T2S_MAX_CORRECTIONS Runden)
    [6] Ausfuehrung        MCP run_query: read-only, RLS/CLS, Zeit- und Zeilenlimit
       |
    [7] Summarizer         kurze Antwort in Fachsprache

Zum Vergleich gibt es den Modus "naive": EIN Prompt mit dem kompletten Schema,
ohne Semantic Layer, ohne Rueckfrage und ohne Korrekturschleife (Kap. 3.2).
"""
import json
import re
import threading
import time

import config
from llm import BaseLLM, LLMError, get_llm
from mcp_client import MCPClient

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------
PLANNER_SYSTEM = """Du bist der Planner-Agent einer natuerlichsprachlichen Reporting-Schnittstelle.
Du schreibst KEIN SQL. Du analysierst die Frage und erstellst einen Plan.

Entscheide:
- "clarify": NUR wenn ein entscheidendes Kriterium fehlt und mehrere Deutungen zu klar unterschiedlichen
  Ergebnissen fuehren (z. B. "beste Kunden" ohne Angabe, ob nach Umsatz, Marge oder Bestellanzahl).
  Zeitraeume, die nicht genannt sind, sind KEIN Grund fuer eine Rueckfrage (dann gesamter Zeitraum).
  Wenn der Nutzer bereits praezisiert hat, NICHT erneut nachfragen.
- "reject": wenn Daten geaendert/geloescht werden sollen oder die Frage nichts mit den Unternehmensdaten zu tun hat.
- "proceed": sonst.

Antworte ausschliesslich mit einem JSON-Objekt:
{"action": "proceed|clarify|reject",
 "reason": "kurze Begruendung",
 "clarification": "Rueckfrage (nur bei clarify)",
 "options": ["2-4 kurze, konkrete Antwortoptionen (nur bei clarify)"],
 "intent": "was genau berechnet werden soll, ein Satz",
 "metrics": ["Kennzahl-Namen aus dem Katalog"],
 "dimensions": ["Dimensions-Namen aus dem Katalog"],
 "filters": ["z. B. Zeitraum 2026-07-01 bis 2026-09-30"],
 "steps": ["logische Teilschritte"]}"""

CODER_SYSTEM = """Du bist der Coder-Agent einer Reporting-Schnittstelle. Schreibe GENAU EINE lesende SQLite-Abfrage.
Regeln:
- Verwende nur Tabellen und Spalten aus dem gegebenen Schema.
- Verwende fuer Kennzahlen EXAKT die Formeln und Pflichtfilter aus dem Semantic Layer. Erfinde keine eigenen Formeln.
- Halte dich an die Geschaeftsregeln (Datum als TEXT 'YYYY-MM-DD', Stornos ausschliessen, ROUND(...,2)).
- Sprechende deutsche Spaltenaliase, sinnvolle Sortierung, LIMIT nur bei Top-N-Fragen.
- Nur SELECT oder WITH ... SELECT. Keine Kommentare, keine Erklaerung.
Antworte nur mit der Abfrage in einem ```sql Codeblock."""

REFLECTOR_SYSTEM = """Du bist der Reflector-Agent. Eine SQL-Abfrage ist in der Sandbox fehlgeschlagen oder lieferte ein
verdaechtiges Ergebnis. Finde die Ursache anhand der Fehlermeldung und des Schemas und korrigiere die Abfrage.
Halte dich weiterhin an Semantic Layer und Geschaeftsregeln.
Antworte im Format:
Diagnose: <ein Satz zur Ursache>
```sql
<korrigierte Abfrage>
```"""

SUMMARIZER_SYSTEM = """Du fasst Abfrageergebnisse fuer Fachanwender zusammen. 1 bis 3 Saetze auf Deutsch.
Nenne die wichtigsten Zahlen (deutsches Zahlenformat). Nenne nur, was in den Daten steht. Keine Spekulation.
Wenn relevant, nenne kurz die verwendete Definition (z. B. "Nettoumsatz ohne Stornos")."""

NAIVE_SYSTEM = """Uebersetze die Frage in eine SQLite-Abfrage fuer das gegebene Schema.
Antworte nur mit der Abfrage in einem ```sql Codeblock."""


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------
def extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Keine JSON-Antwort erhalten")
    return json.loads(m.group(0))


def extract_sql(text: str) -> str:
    m = re.search(r"```(?:sql|sqlite)?\s*(.*?)```", text, re.S | re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"\b(WITH|SELECT)\b.*", text, re.S | re.I)
    return (m.group(0) if m else text).strip().rstrip(";")


def extract_diagnosis(text: str) -> str:
    m = re.search(r"Diagnose\s*:\s*(.+)", text)
    return m.group(1).strip() if m else ""


def history_block(history) -> str:
    if not history:
        return ""
    lines = ["Bisheriger Dialog (fuer Anschlussfragen):"]
    for h in history[-3:]:
        lines.append(f"- Frage: {h.get('question')}\n  SQL: {h.get('sql', '')}")
    return "\n".join(lines) + "\n\n"


def plausibility_issue(r: dict) -> str:
    """Einfache semantische Pruefung des Ergebnisses (leer oder Kennzahl ueberall 0)."""
    rows, cols = r.get("rows", []), r.get("columns", [])
    if not rows:
        return "Die Abfrage lieferte 0 Zeilen."
    if len(rows) >= 2:
        for i, c in enumerate(cols):
            vals = [row[i] for row in rows]
            if all(isinstance(v, (int, float)) for v in vals) and all(v == 0 for v in vals):
                return f"Die Spalte '{c}' ist in allen {len(rows)} Zeilen 0."
    return ""


class Trace:
    """Sammelt die Schritte der Pipeline fuer die Anzeige in der Oberflaeche."""

    def __init__(self):
        self.steps = []

    def add(self, agent, title, status="ok", detail="", data=None, ms=0):
        self.steps.append({"agent": agent, "title": title, "status": status, "detail": detail,
                           "data": data or {}, "ms": ms})


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------
