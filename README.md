# Demo: „Mit Daten sprechen“ – Agentische Reporting-Schnittstelle

Begleitdemo zur Seminararbeit *„Von statischen Dashboards zu agentenbasierten Datenplattformen“*
(Artem Kabin, HKA). Fachanwender stellen eine Frage in natürlicher Sprache („Report für …“),
eine Agenten-Pipeline übersetzt sie in SQL, prüft und korrigiert das SQL selbst und führt es
über einen **MCP-Server** read-only auf der Datenbank aus.

Jeder Baustein aus der Arbeit steckt in einer eigenen Datei:

| Kapitel | Baustein | Datei |
|---|---|---|
| 2.2 | Problem: kryptische Spalten (`f_sal_gross`, `disc_amt`), 13 Tabellen, davon 7 „Ablenkung“ | `data/create_db.py` |
| 3.2 | Baseline: naiver Einzelprompt mit komplettem Schema | `agent.py` → `_run_naive` |
| 3.3 / 5.1 | Multi-Agenten-Pipeline: Planner → Retriever → Coder → Reflector → Summarizer | `agent.py` |
| 4.1 | Schema Linking: `S_sub = TopK(sim) ∪ PruneRel` (Relevanz-Ranking + Join-Pfade) | `schema_linking.py` |
| 4.2 | Model Context Protocol: Server mit Tools und Resources, Audit-Log | `mcp_server.py`, `mcp_client.py` |
| 4.3 | Semantic Layer: verbindliche Kennzahlen (Nettoumsatz, Marge, Retourenquote …) | `semantic_layer.json` |
| 5.2 | Sandbox + Self-Correction Loop: `SQL_{k+1} = LLM_Correct(SQL_k, ErrorTrace_k, S_sub)` | `agent.py`, `guardrails.py` |
| 5.3 | Guardrails: nur SELECT, Read-only-Verbindung, Authorizer, RLS/CLS, Zeit- und Zeilenlimit | `guardrails.py` |
| 6.1 | Mini-Benchmark: Execution Accuracy (EX), Naiv vs. Agent, Latenz und Tokens | `eval/run_eval.py` |
| 6.2 | Disambiguation: Rückfrage bei „Wer sind unsere besten Kunden?“ | Planner in `agent.py` |

## Architektur

```
 Browser (static/index.html)
     │  „Report für: Umsatz pro Region im letzten Quartal“
     ▼
 app.py (HTTP)  ──►  agent.py  (MCP-Client)
                        │  [1] Planner      Intention, Kennzahlen, ggf. Rückfrage / Ablehnung
                        │  [2] Retriever ───► MCP search_schema  ──┐
                        │  [3] Coder                                │   mcp_server.py
                        │  [4] Sandbox  ────► MCP validate_sql   ───┤   ├ schema_linking.py
                        │  [5] Reflector (bei Fehler, max. 3×)      │   ├ semantic_layer.json
                        │  [6] Ausführung ──► MCP run_query      ───┤   └ guardrails.py
                        │  [7] Summarizer                           │        │ read-only, RLS/CLS
                        ▼                                           │        ▼
                     llm.py  (Claude / OpenAI / Ollama / offline)   └──► SQLite data/shop.db
```

Der Agent kennt die Datenbank nicht direkt. Er spricht nur JSON-RPC mit dem MCP-Server, und dort
werden alle Sicherheitsregeln durchgesetzt. Genau diese Trennung beschreibt Kapitel 4.2.

## Start (Windows)

Voraussetzung: **Python 3.10 oder neuer**. Es müssen **keine Pakete installiert** werden.

```bat
cd D:\Projects\Seminararbeit\demo
python app.py
```

Oder einfach `start_demo.bat` doppelklicken. Der Browser öffnet sich unter http://127.0.0.1:8000.
Die Datenbank wird beim ersten Start automatisch erzeugt (`data/shop.db`).

### LLM konfigurieren

`.env.example` nach `.env` kopieren und **eine** Variante eintragen:

```ini
# Claude (Anthropic)
ANTHROPIC_API_KEY=sk-ant-...
T2S_MODEL=claude-sonnet-5-5

# oder OpenAI
# OPENAI_API_KEY=sk-...
# T2S_MODEL=gpt-4.1-mini

# oder lokal mit Ollama (kostenlos, offline): ollama pull qwen2.5-coder:7b
# T2S_PROVIDER=ollama
# T2S_MODEL=qwen2.5-coder:7b
```

Ohne Key läuft die Demo im **Offline-Demo-Modus**: MCP-Server, Schema Linking, Guardrails,
Sandbox und Korrekturschleife laufen echt, nur die LLM-Texte für die Beispielfragen sind
vorbereitet. Das ist das Backup, falls im Hörsaal kein Internet verfügbar ist. Erzwingen mit
`python app.py --provider offline`.

## Ablauf für die Präsentation (ca. 5 Minuten)

1. **Self-Correction (Kap. 5.2):** „Wie hoch war der Umsatz pro Region im letzten Quartal?“
   Rechts in der Pipeline: Retriever wählt 4 von 13 Tabellen, der erste SQL-Entwurf scheitert
   (`no such column: o.region_id`), der Reflector korrigiert, Versuch 2 klappt.
2. **Semantic Layer vs. naiv (Kap. 3.2 / 4.3):** Button „Mit naivem Einzelprompt vergleichen“.
   Der naive Prompt rechnet mit Bruttowerten ohne Rabatt und inklusive Stornos und liefert für
   „Süd“ 46.185 € statt 40.554 €. Die SQL ist gültig, die Zahl aber falsch (wie in Kap. 5.3).
3. **Disambiguation (Kap. 6.2):** „Wer sind unsere besten Kunden?“ → Rückfrage mit Optionen.
4. **Plausibilitätsprüfung:** „Retourenquote pro Vertriebskanal“. Der erste Entwurf nutzt den
   falschen Statuswert und liefert überall 0 %, die Sandbox erkennt das und lässt korrigieren.
5. **Guardrails (Kap. 5.3):** Rolle oben auf **„Vertriebsleitung Süd“** stellen und Frage 1
   wiederholen: nur noch Region Süd (Row-Level Security). Im Kasten „Guardrail-Test“:
   `DROP TABLE orders` und „Beispiel: Injection“ werden blockiert, die E-Mail-Spalte ist maskiert.
6. **Ablehnung:** „Lösche alle stornierten Bestellungen“ lehnt schon der Planner ab.

## MCP-Server mit Claude Desktop nutzen (optional, zeigt die Standardisierung)

Derselbe Server funktioniert mit jedem MCP-Client. In Claude Desktop unter
*Einstellungen → Entwickler → Konfiguration bearbeiten* (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "reporting-demo": {
      "command": "python",
      "args": ["D:\\Projects\\Seminararbeit\\demo\\mcp_server.py", "--role", "vertrieb_sued"]
    }
  }
}
```

Danach kann man Claude direkt fragen, z. B. „Welche Kategorie hatte 2026 den höchsten Umsatz?“.
Claude ruft dann `search_schema`, `validate_sql` und `run_query` auf, mit denselben Guardrails.
Alle Aufrufe stehen in `data/audit.log`.

## Benchmark (Kap. 6)

```bat
python eval\run_eval.py
```

Führt 15 Fragen mit Gold-SQL in beiden Modi aus und schreibt `eval/results_<modell>.md` mit
Execution Accuracy, durchschnittlichen SQL-Versuchen, LLM-Aufrufen, Tokens und Latenz. Die
Ergebnistabelle kann direkt in Kapitel 6 der Arbeit oder auf eine Folie übernommen werden. Sie
zeigt auch den Preis der Pipeline (mehr Aufrufe und Tokens, höhere Latenz, vgl. `T_total` und
`C_total` in Kap. 6.2). Ohne LLM verweigert das Skript den Lauf, weil vorbereitete Antworten keine
Aussage über ein Modell zulassen (`--offline-ok` nur als Funktionstest).

## Einordnung: eigene Demo statt fertigem Tool

Recherche (Stand November 2026):

- **Vanna AI**: lange das bekannteste Open-Source-Text2SQL-Framework (RAG-basiert), das
  Haupt-Repository ist seit Anfang 2026 archiviert.
- **WrenAI**: aktiv, mit Semantic Layer und MCP-Server. Mehrere Docker-Services, für eine
  20-Minuten-Präsentation eine Blackbox. Gut als Praxisbeispiel auf einer Folie.
- **DB-GPT, MindsDB**: vollständige Plattformen, für die Fragestellung überdimensioniert.
- **Read-only-MCP-SQL-Server** (z. B. dbridge-mcp, mcp-sql-bridge): decken nur die
  Datenbankseite ab, ohne Agenten-Pipeline.

Die eigene Umsetzung macht jeden Baustein der Arbeit einzeln sichtbar und erklärbar und läuft
ohne Installation. Bewusste Vereinfachungen: Das Schema Linking nutzt TF-IDF statt Embeddings
(gleiche Schnittstelle, austauschbar), und der MCP-Server ist ohne SDK direkt nach der
Spezifikation (JSON-RPC über stdio) implementiert. Getestet wurde er mit dem offiziellen
Python-MCP-SDK als Client.

## Konfiguration

| Variable | Standard | Bedeutung |
|---|---|---|
| `T2S_PROVIDER` | automatisch | `anthropic`, `openai`, `ollama`, `offline` |
| `T2S_MODEL` | je Anbieter | Modellname |
| `OPENAI_BASE_URL` | OpenAI | beliebige OpenAI-kompatible API (Ollama, LM Studio, Gemini …) |
| `T2S_MAX_CORRECTIONS` | 3 | maximale Korrekturrunden |
| `T2S_MAX_ROWS` | 200 | Auto-LIMIT |
| `T2S_TIMEOUT` | 5 | Zeitlimit je Abfrage in Sekunden |

## Dateien

```
demo/
├── app.py               Web-Server + API
├── agent.py             Agenten-Pipeline (Planner, Retriever, Coder, Reflector, Summarizer)
├── mcp_server.py        MCP-Server (Tools, Resources, Audit-Log)
├── mcp_client.py        MCP-Client (stdio, JSON-RPC)
├── schema_linking.py    TopK + PruneRel, DDL-Erzeugung
├── guardrails.py        Read-only, Authorizer, RLS/CLS, Limits, Query-Plan
├── semantic_layer.json  Kennzahlen, Dimensionen, Regeln, Rollen
├── llm.py               Claude / OpenAI / Ollama
├── llm_offline.py       Offline-Demo-Modus
├── static/index.html    Oberfläche
├── data/create_db.py    Beispieldatenbank
└── eval/                Benchmark (questions.json, run_eval.py)
```
