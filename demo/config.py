"""Gemeinsame Pfade und Einstellungen der Demo."""
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("T2S_DB", os.path.join(BASE_DIR, "data", "shop.db"))
SEMANTIC_PATH = os.path.join(BASE_DIR, "semantic_layer.json")

MAX_ROWS = int(os.environ.get("T2S_MAX_ROWS", "200"))          # Auto-LIMIT
QUERY_TIMEOUT_S = float(os.environ.get("T2S_TIMEOUT", "5"))     # Ausfuehrungslimit
MAX_CORRECTIONS = int(os.environ.get("T2S_MAX_CORRECTIONS", "3"))  # Self-Correction-Runden


def load_semantic_layer() -> dict:
    with open(SEMANTIC_PATH, encoding="utf-8") as f:
        return json.load(f)


def _db_ok() -> bool:
    if not os.path.exists(DB_PATH) or os.path.exists(DB_PATH + "-journal"):
        return False
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        n = con.execute("SELECT COUNT(*) FROM order_items").fetchone()[0]
        con.close()
        return n > 0
    except sqlite3.DatabaseError:
        return False


def ensure_db() -> None:
    """Legt die Demo-Datenbank an, falls sie fehlt oder unvollstaendig ist."""
    if not _db_ok():
        from data.create_db import build
        build(DB_PATH)
