"""
Mini-Benchmark im Stil von Spider/BIRD (Kap. 6.1): Execution Accuracy (EX).

Vergleicht zwei Architekturen auf denselben Fragen:
  * naive : ein Prompt, komplettes Schema, kein Semantic Layer, keine Korrektur (Kap. 3.2)
  * agent : volle Agenten-Pipeline mit Schema Linking, Semantic Layer und Self-Correction (Kap. 4-5)

Metriken je Modus:
  EX            Anteil der Fragen, deren Ergebnis dem Gold-Ergebnis entspricht
  Versuche      durchschnittliche Anzahl SQL-Versuche (Korrekturschleife)
  LLM-Aufrufe   Kosten-Treiber C_total
  Tokens        Summe Kontext (C_total ~ Sum |Context_k|)
  Latenz        T_total = Sum (T_LLM + T_DB + T_Schema)

Vergleichsregel (relaxed EX, ueblich bei Text2SQL-Evaluationen): Reihenfolge der Zeilen und
zusaetzliche Spalten im Ergebnis sind egal; jede Gold-Spalte muss mit identischen
(auf 2 Nachkommastellen gerundeten) Werten im Ergebnis vorkommen.

Aufruf:
    python eval/run_eval.py                  # nutzt das konfigurierte LLM (.env)
    python eval/run_eval.py --modes agent    # nur ein Modus
    python eval/run_eval.py --offline-ok     # auch im Offline-Modus (nur Funktionstest!)
"""
import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import config  # noqa: E402
from agent import Text2SQLAgent  # noqa: E402
from llm import get_llm  # noqa: E402


def norm(v):
    if isinstance(v, float):
        return round(v, 2)
    if isinstance(v, int):
        return round(float(v), 2)
    return v


def results_match(gold_rows, pred_cols, pred_rows) -> bool:
    if not gold_rows:
        return not pred_rows
    if len(gold_rows) != len(pred_rows):
        return False
    g_cols = list(zip(*gold_rows))
    p_cols = list(zip(*pred_rows)) if pred_rows else []
    used, mapping = set(), []
    for gc in g_cols:
        g_sorted = sorted(map(norm, gc), key=str)
        cand = [k for k, pc in enumerate(p_cols) if k not in used and sorted(map(norm, pc), key=str) == g_sorted]
        if not cand:
            return False
        used.add(cand[0])
        mapping.append(cand[0])
    g = Counter(tuple(norm(v) for v in r) for r in gold_rows)
    p = Counter(tuple(norm(r[k]) for k in mapping) for r in pred_rows)
    return g == p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="naive,agent")
    ap.add_argument("--provider", default=None)
    ap.add_argument("--offline-ok", action="store_true")
    ap.add_argument("--only", default="", help="z. B. q01,q05")
    args = ap.parse_args()

    llm = get_llm(args.provider)
    if llm.provider == "offline" and not args.offline_ok:
        print("Kein LLM konfiguriert (Offline-Modus). Ein Benchmark mit vorbereiteten Antworten ist nicht aussagekraeftig.\n"
              "Bitte API-Key in .env eintragen oder mit --offline-ok nur als Funktionstest starten.")
        sys.exit(1)

    config.ensure_db()
    with open(os.path.join(HERE, "questions.json"), encoding="utf-8") as f:
        questions = json.load(f)
    if args.only:
        keep = set(args.only.split(","))
        questions = [q for q in questions if q["id"] in keep]
    gold_con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    agent = Text2SQLAgent(llm)
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]

    rows = []
    for q in questions:
        gold = gold_con.execute(q["gold"]).fetchall()
        for mode in modes:
            r = agent.ask(q["question"], role="admin", mode=mode, clarified=True)
            ok = r["status"] == "ok" and results_match(gold, r["columns"], r["rows"])
            rows.append({"id": q["id"], "question": q["question"], "mode": mode, "correct": ok,
                         "status": r["status"], "attempts": len(r["attempts"]), "llm_calls": r["llm"]["calls"],
                         "tokens": r["llm"]["tokens_in"] + r["llm"]["tokens_out"], "ms": r["total_ms"],
                         "sql": r["sql"], "error": next((a["error"] for a in r["attempts"][::-1] if a.get("error")), None)})
            print(f"{q['id']} {mode:<5} {'OK ' if ok else 'XX '} {r['status']:<8} Versuche={len(r['attempts'])} "
                  f"LLM={r['llm']['calls']} {r['total_ms']} ms  {q['question']}")
    agent.close()

    # Zusammenfassung
    lines = [f"# Benchmark-Ergebnis ({dt.datetime.now():%Y-%m-%d %H:%M})", "",
             f"LLM: `{llm.describe()}` · Fragen: {len(questions)} · Datenbank: 13 Tabellen", "",
             "| Modus | EX | Ø SQL-Versuche | Ø LLM-Aufrufe | Ø Tokens | Ø Latenz (ms) |",
             "|---|---|---|---|---|---|"]
    for mode in modes:
        rs = [x for x in rows if x["mode"] == mode]
        n = len(rs) or 1
        ex = sum(x["correct"] for x in rs) / n
        lines.append(f"| {'Agenten-Pipeline' if mode == 'agent' else 'Naiver Einzelprompt'} | {ex:.0%} "
                     f"({sum(x['correct'] for x in rs)}/{len(rs)}) | {sum(x['attempts'] for x in rs) / n:.2f} | "
                     f"{sum(x['llm_calls'] for x in rs) / n:.1f} | {sum(x['tokens'] for x in rs) / n:,.0f} | "
                     f"{sum(x['ms'] for x in rs) / n:,.0f} |")
    lines += ["", "## Einzelergebnisse", "", "| ID | Frage | " + " | ".join(modes) + " |",
              "|---|---|" + "---|" * len(modes)]
    for q in questions:
        cells = []
        for mode in modes:
            x = next(r for r in rows if r["id"] == q["id"] and r["mode"] == mode)
            cells.append(("✅" if x["correct"] else "❌") + (f" ({x['attempts']} Vers.)" if mode == "agent" else ""))
        lines.append(f"| {q['id']} | {q['question']} | " + " | ".join(cells) + " |")
    if llm.provider == "offline":
        lines += ["", "> Achtung: Offline-Modus mit vorbereiteten Antworten. Nur Funktionstest, keine Aussage ueber LLM-Qualitaet."]

    tag = llm.provider + ("-" + llm.model.replace(":", "_").replace("/", "_") if llm.model else "")
    out_md = os.path.join(HERE, f"results_{tag}.md")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(HERE, f"results_{tag}.json"), "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print("\n" + "\n".join(lines[:4 + 2 + len(modes)]))
    print(f"\nGespeichert: {out_md}")


if __name__ == "__main__":
    main()
