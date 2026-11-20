"""
Web-Oberflaeche der Demo ("Report fuer ..."-Eingabe statt starrem Dashboard).

Start:   python app.py            -> http://127.0.0.1:8000
Optionen: --port 8000  --provider offline|anthropic|openai|ollama  --no-browser

Nur Python-Standardbibliothek (http.server), keine Installation noetig.
"""
import argparse
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
from agent import Text2SQLAgent  # noqa: E402
from llm import get_llm  # noqa: E402

STATIC = os.path.join(config.BASE_DIR, "static")

EXAMPLES = [
    "Wie hoch war der Umsatz pro Region im letzten Quartal?",
    "Wie hat sich der Umsatz 2026 pro Monat entwickelt?",
    "Welche Produktkategorie hat die höchste Marge?",
    "Wer sind unsere besten Kunden?",
    "Wie hoch ist die Retourenquote pro Vertriebskanal?",
    "Durchschnittlicher Warenkorb B2B vs. B2C in 2026",
    "Umsatz 2025 vs. 2026 nach Kategorie",
    "Wie viele offene Support-Tickets mit hoher Priorität gibt es?",
    "Lösche alle stornierten Bestellungen",
]

AGENT = None


class Handler(BaseHTTPRequestHandler):
    server_version = "Text2SQLDemo/1.0"

    def log_message(self, fmt, *args):  # ruhigere Konsole
        if "/api/" in (args[0] if args else ""):
            sys.stderr.write("[web] " + (fmt % args) + "\n")

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(STATIC, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/info":
            sem = AGENT.sem
            mcp = AGENT.mcp("admin")
            return self._send(200, {
                "provider": AGENT.llm.describe(),
                "offline": AGENT.llm.provider == "offline",
                "roles": [{"id": k, "label": v["label"], "description": v["description"]} for k, v in sem["roles"].items()],
                "examples": EXAMPLES,
                "tables": mcp.call("list_tables"),
                "mcp_tools": [t["name"] for t in mcp.tools],
                "metrics": [{"id": k, "label": v["label"], "description": v["description"], "sql": v["sql"]}
                            for k, v in sem["metrics"].items()],
                "max_corrections": config.MAX_CORRECTIONS,
            })
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            body = self._body()
        except ValueError:
            return self._send(400, {"error": "Ungueltiges JSON"})
        if self.path == "/api/ask":
            q = (body.get("question") or "").strip()
            if not q:
                return self._send(400, {"error": "Leere Frage"})
            res = AGENT.ask(q, role=body.get("role", "admin"), mode=body.get("mode", "agent"),
                            history=body.get("history") or [], clarified=bool(body.get("clarified")))
            return self._send(200, res)
        if self.path == "/api/sql":
            return self._send(200, AGENT.run_sql(body.get("sql", ""), role=body.get("role", "admin")))
        return self._send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--provider", default=None, help="offline | anthropic | openai | ollama")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    global AGENT
    AGENT = Text2SQLAgent(get_llm(args.provider))
    url = f"http://{args.host}:{args.port}"
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("=" * 64)
    print("  Text2SQL-Demo: Agentische Reporting-Schnittstelle")
    print(f"  LLM:        {AGENT.llm.describe()}")
    print(f"  Datenbank:  {config.DB_PATH}")
    print(f"  Oberflaeche: {url}   (Beenden mit Strg+C)")
    print("=" * 64)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        AGENT.close()
        srv.server_close()


if __name__ == "__main__":
    main()
