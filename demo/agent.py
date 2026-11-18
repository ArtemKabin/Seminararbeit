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
class Text2SQLAgent:
    def __init__(self, llm: BaseLLM = None):
        config.ensure_db()
        self.llm = llm or get_llm()
        self.sem = config.load_semantic_layer()
        self._clients = {}
        self._lock = threading.Lock()

    def mcp(self, role: str) -> MCPClient:
        with self._lock:
            c = self._clients.get(role)
            if c is None or c.proc.poll() is not None:
                c = MCPClient(role)
                self._clients[role] = c
            return c

    def close(self):
        for c in self._clients.values():
            c.close()

    # -- Kataloge fuer den Planner ------------------------------------------
    def _catalog(self) -> str:
        m = "\n".join(f"- {k}: {v['label']} - {v['description']}" for k, v in self.sem["metrics"].items())
        d = ", ".join(self.sem["dimensions"].keys())
        t = "\n".join(f"- {k}: {v['description']}" for k, v in self.sem["tables"].items())
        r = "\n".join(f"- {x}" for x in self.sem["rules"])
        return f"Kennzahl-Katalog:\n{m}\n\nDimensionen: {d}\n\nTabellen:\n{t}\n\nRegeln:\n{r}"

    # -----------------------------------------------------------------------
    def ask(self, question: str, role: str = "admin", mode: str = "agent", history=None, clarified=False) -> dict:
        t_start = time.perf_counter()
        n_calls_before = len(self.llm.calls)
        trace = Trace()
        res = {"question": question, "role": role, "mode": mode, "status": "ok", "answer": "",
               "sql": None, "columns": [], "rows": [], "row_count": 0, "truncated": False,
               "attempts": [], "schema": None, "policies": [], "clarification": None}
        try:
            mcp = self.mcp(role)
            if mode == "naive":
                self._run_naive(question, mcp, trace, res)
            else:
                self._run_agent(question, mcp, trace, res, history, clarified)
        except LLMError as e:
            res["status"] = "error"
            res["answer"] = f"LLM nicht erreichbar: {e}"
            trace.add("system", "Fehler bei der LLM-Anfrage", "error", str(e))
        except Exception as e:  # robuste Demo: Fehler anzeigen statt abstuerzen
            res["status"] = "error"
            res["answer"] = f"Interner Fehler: {type(e).__name__}: {e}"
            trace.add("system", "Interner Fehler", "error", str(e))
        calls = self.llm.calls[n_calls_before:]
        res["steps"] = trace.steps
        res["llm"] = {"provider": self.llm.describe(), "calls": len(calls),
                      "tokens_in": sum(c["tokens_in"] for c in calls),
                      "tokens_out": sum(c["tokens_out"] for c in calls),
                      "llm_ms": sum(c["ms"] for c in calls)}
        res["total_ms"] = round((time.perf_counter() - t_start) * 1000)
        return res

    # -- Volle Agenten-Pipeline ---------------------------------------------
    def _run_agent(self, question, mcp, trace, res, history, clarified):
        meta = {"question": question, "clarified": clarified}

        # [1] Planner
        t0 = time.perf_counter()
        prompt = (f"{self._catalog()}\n\n{history_block(history)}"
                  f"{'Der Nutzer hat seine Frage bereits praezisiert. Nicht erneut nachfragen.' if clarified else ''}\n"
                  f"Frage: {question}")
        raw = self.llm.complete("planner", PLANNER_SYSTEM, prompt, meta)
        try:
            plan = extract_json(raw)
        except (ValueError, json.JSONDecodeError):
            plan = {"action": "proceed", "intent": question, "metrics": [], "dimensions": [], "filters": [], "steps": []}
        action = plan.get("action", "proceed")
        if clarified and action == "clarify":
            action = "proceed"
        res["plan"] = plan
        ms = round((time.perf_counter() - t0) * 1000)
        if action == "clarify":
            trace.add("planner", "Planner: Frage ist mehrdeutig, Rueckfrage", "warn", plan.get("reason", ""), plan, ms)
            res["status"] = "clarify"
            res["clarification"] = {"question": plan.get("clarification") or "Bitte praezisieren Sie die Frage.",
                                    "options": plan.get("options") or []}
            res["answer"] = res["clarification"]["question"]
            return
        if action == "reject":
            trace.add("planner", "Planner: Anfrage abgelehnt", "error", plan.get("reason", ""), plan, ms)
            res["status"] = "rejected"
            res["answer"] = plan.get("reason") or "Diese Anfrage kann nicht bearbeitet werden."
            return
        trace.add("planner", "Planner: Intention und Kennzahlen bestimmt", "ok", plan.get("intent", ""), plan, ms)

        # [2] Retriever (Schema Linking ueber MCP)
        t0 = time.perf_counter()
        terms = " ".join(plan.get("metrics", []) + plan.get("dimensions", []))
        link = mcp.call("search_schema", question=f"{question} {terms}".strip())
        selected = [t["name"] for t in link["tables"]]
        res["schema"] = {"selected": link["tables"], "total": link["total_tables"], "joins": link["joins"],
                         "metrics": link["metrics"], "dimensions": link["dimensions"]}
        trace.add("retriever", f"Retriever: {len(selected)} von {link['total_tables']} Tabellen ausgewaehlt (MCP search_schema)",
                  "ok", ", ".join(selected),
                  {"tables": link["tables"], "joins": link["joins"], "metrics": link["metrics"],
                   "dimensions": link["dimensions"], "ddl": link["ddl"], "semantic_context": link["semantic_context"]},
                  round((time.perf_counter() - t0) * 1000))

        context = (f"Schema (nur relevante Tabellen):\n{link['ddl']}\n\n"
                   f"Join-Bedingungen: {'; '.join(link['joins']) or '-'}\n\n"
                   f"Semantic Layer:\n{link['semantic_context']}\n\n")

        # [3] Coder
        t0 = time.perf_counter()
        prompt = (f"{context}{history_block(history)}Plan:\n{json.dumps(plan, ensure_ascii=False)}\n\n"
                  f"Frage: {question}")
        sql = extract_sql(self.llm.complete("coder", CODER_SYSTEM, prompt, meta))
        trace.add("coder", "Coder: SQL-Entwurf erzeugt", "ok", "", {"sql": sql}, round((time.perf_counter() - t0) * 1000))

        # [4]-[6] Sandbox + Self-Correction + Ausfuehrung
        result = None
        empty_checked = False
        for attempt in range(1, config.MAX_CORRECTIONS + 2):
            t0 = time.perf_counter()
            v = mcp.call("validate_sql", sql=sql)
            if v.get("ok"):
                r = mcp.call("run_query", sql=sql, max_rows=config.MAX_ROWS)
            else:
                r = v
            ms = round((time.perf_counter() - t0) * 1000)
            rec = {"attempt": attempt, "sql": sql, "ok": r.get("ok", False), "stage": r.get("stage"),
                   "error": r.get("error")}
            res["attempts"].append(rec)
            problem = None
            if not r.get("ok"):
                problem = f"[{r.get('stage')}] {r.get('error')}"
                trace.add("sandbox", f"Sandbox: Versuch {attempt} fehlgeschlagen", "error", problem,
                          {"sql": sql, "stage": r.get("stage")}, ms)
            elif not empty_checked and plausibility_issue(r):
                empty_checked = True
                problem = "[result] " + plausibility_issue(r) + (
                    " Pruefe Filterwerte (Schreibweise laut Schema, Datumsformat, Zeitraum). "
                    "Wenn das Ergebnis korrekt ist, gib dieselbe Abfrage unveraendert zurueck.")
                trace.add("sandbox", f"Sandbox: Versuch {attempt} ausgefuehrt, Ergebnis unplausibel", "warn",
                          problem, {"sql": sql}, ms)
            else:
                trace.add("sandbox", f"Sandbox: Versuch {attempt} erfolgreich ({r['row_count']} Zeilen, {r['elapsed_ms']} ms)",
                          "ok", "; ".join(r.get("warnings", [])), {"sql": r["sql"], "plan": r.get("plan", [])}, ms)
                result = r
                break

            if attempt > config.MAX_CORRECTIONS:
                if r.get("ok"):
                    result = r
                break
            # [5] Reflector
            t0 = time.perf_counter()
            prompt = (f"{context}Frage: {question}\n\nPlan: {json.dumps(plan, ensure_ascii=False)}\n\n"
                      f"Fehlgeschlagene Abfrage (Versuch {attempt}):\n```sql\n{sql}\n```\n\nFehlermeldung:\n{problem}")
            raw = self.llm.complete("reflector", REFLECTOR_SYSTEM, prompt,
                                    dict(meta, attempt=attempt, error=problem, sql=sql))
            new_sql = extract_sql(raw)
            diag = extract_diagnosis(raw)
            rec["diagnosis"] = diag
            trace.add("reflector", f"Reflector: Korrektur {attempt}", "ok", diag, {"sql": new_sql},
                      round((time.perf_counter() - t0) * 1000))
            if r.get("ok") and new_sql.strip() == sql.strip():
                result = r  # leeres Ergebnis ist plausibel
                break
            sql = new_sql

        if result is None:
            res["status"] = "error"
            res["sql"] = sql
            res["answer"] = ("Die Abfrage konnte auch nach mehreren Korrekturversuchen nicht erfolgreich ausgefuehrt werden. "
                             "Bitte formulieren Sie die Frage anders.")
            return
        self._finish(question, plan.get("intent", ""), result, trace, res)

    # -- Naiver Einzelprompt (Baseline) ---------------------------------------
    def _run_naive(self, question, mcp, trace, res):
        t0 = time.perf_counter()
        full = mcp.call("list_tables")
        schema = mcp.read_resource("schema://full")
        # bewusst: komplettes Schema, OHNE Beschreibungen und OHNE Semantic Layer
        plain = "\n".join(l for l in schema.splitlines() if not l.startswith("--"))
        plain = re.sub(r"\s+--.*", "", plain)
        sql = extract_sql(self.llm.complete("naive", NAIVE_SYSTEM, f"Schema:\n{plain}\n\nFrage: {question}",
                                            {"question": question}))
        res["schema"] = {"selected": [{"name": t["name"], "score": 0, "reason": "komplettes Schema"} for t in full],
                         "total": len(full), "joins": [], "metrics": [], "dimensions": []}
        trace.add("coder", f"Einzelprompt: komplettes Schema ({len(full)} Tabellen), kein Semantic Layer", "ok", "",
                  {"sql": sql}, round((time.perf_counter() - t0) * 1000))
        t0 = time.perf_counter()
        r = mcp.call("run_query", sql=sql, max_rows=config.MAX_ROWS)
        res["attempts"].append({"attempt": 1, "sql": sql, "ok": r.get("ok", False), "stage": r.get("stage"), "error": r.get("error")})
        if not r.get("ok"):
            trace.add("sandbox", "Ausfuehrung fehlgeschlagen (keine Korrekturschleife)", "error",
                      f"[{r.get('stage')}] {r.get('error')}", {"sql": sql}, round((time.perf_counter() - t0) * 1000))
            res["status"] = "error"
            res["sql"] = sql
            res["answer"] = f"Fehler: {r.get('error')}"
            return
        trace.add("sandbox", f"Ausfuehrung: {r['row_count']} Zeilen", "ok", "", {"sql": r["sql"]},
                  round((time.perf_counter() - t0) * 1000))
        self._finish(question, "", r, trace, res, summarize=False)

    # -- Ergebnis + Zusammenfassung -----------------------------------------
    def _finish(self, question, intent, r, trace, res, summarize=True):
        res.update({"sql": r["sql"], "columns": r["columns"], "rows": r["rows"], "row_count": r["row_count"],
                    "truncated": r["truncated"], "policies": r.get("applied_policies", [])})
        trace.add("guardrails", "Guardrails angewendet (MCP-Server)", "ok", "; ".join(res["policies"]), {})
        if not summarize:
            res["answer"] = f"{r['row_count']} Zeilen (ohne Zusammenfassung)."
            return
        t0 = time.perf_counter()
        preview = [r["columns"]] + r["rows"][:30]
        prompt = (f"Frage: {question}\nIntention: {intent}\nSQL: {r['sql']}\n"
                  f"Ergebnis ({r['row_count']} Zeilen{', gekuerzt' if r['truncated'] else ''}):\n"
                  + "\n".join(" | ".join(str(x) for x in row) for row in preview))
        res["answer"] = self.llm.complete("summarizer", SUMMARIZER_SYSTEM, prompt,
                                          {"question": question, "columns": r["columns"], "rows": r["rows"]}).strip()
        trace.add("summarizer", "Summarizer: Antwort formuliert", "ok", "", {}, round((time.perf_counter() - t0) * 1000))

    # -- Direkte SQL-Eingabe (Guardrail-Demo) ---------------------------------
    def run_sql(self, sql: str, role: str = "admin") -> dict:
        r = self.mcp(role).call("run_query", sql=sql, max_rows=config.MAX_ROWS)
        return r


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "Wie hoch war der Umsatz pro Region im letzten Quartal?"
    a = Text2SQLAgent()
    out = a.ask(q)
    for s in out["steps"]:
        print(f"[{s['status']:>5}] {s['title']}  {s['detail'][:100]}")
    print("\nSQL:\n" + (out["sql"] or "-"))
    print("\n" + " | ".join(out["columns"]))
    for row in out["rows"][:15]:
        print(" | ".join(str(x) for x in row))
    print("\nAntwort:", out["answer"])
    a.close()
