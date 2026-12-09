import sqlite3
from pathlib import Path

DEFAULT_DB = "stock.db"
SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def get_connection(db_path: str = DEFAULT_DB) -> sqlite3.Connection:
    """Open a new connection. Each request or thread should use its own."""
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def create_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_FILE.read_text())
