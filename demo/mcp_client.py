"""
Minimaler MCP-Client (stdio). Der Agent startet den MCP-Server als eigenen
Prozess und spricht ausschliesslich ueber JSON-RPC mit ihm (Kap. 4.2:
Trennung von Modelllogik und Dateninfrastruktur).
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))


class MCPClient:
    def __init__(self, role: str = "admin", server_script: str = None):
        script = server_script or os.path.join(HERE, "mcp_server.py")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        self.proc = subprocess.Popen(
            [sys.executable, script, "--role", role],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", bufsize=1, env=env, cwd=HERE,
        )
        self._id = 0
        self._lock = threading.Lock()
        self.calls = []  # Protokoll der Tool-Aufrufe fuer die Anzeige
        self.server_info = self._request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "text2sql-agent", "version": "1.0.0"}})
        self._notify("notifications/initialized")
        self.tools = self._request("tools/list", {}).get("tools", [])

    def _send(self, msg: dict):
        self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _notify(self, method, params=None):
        with self._lock:
            self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def _request(self, method, params):
        with self._lock:
            self._id += 1
            mid = self._id
            self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise RuntimeError("MCP-Server hat die Verbindung beendet.")
                msg = json.loads(line)
                if msg.get("id") == mid:
                    break
        if "error" in msg:
            raise RuntimeError(f"MCP-Fehler {msg['error'].get('code')}: {msg['error'].get('message')}")
        return msg["result"]

    def call(self, tool: str, **arguments):
        t0 = time.perf_counter()
        res = self._request("tools/call", {"name": tool, "arguments": arguments})
        data = res.get("structuredContent")
        if data is None:
            text = "".join(c.get("text", "") for c in res.get("content", []))
            try:
                data = json.loads(text)
            except ValueError:
                data = {"ok": not res.get("isError"), "error": text} if res.get("isError") else {"text": text}
        self.calls.append({"tool": tool, "ms": round((time.perf_counter() - t0) * 1000, 1)})
        return data

    def read_resource(self, uri: str) -> str:
        res = self._request("resources/read", {"uri": uri})
        return res["contents"][0]["text"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()
