from app.db import get_connection, create_tables


def test_tables_are_created(tmp_path):
    conn = get_connection(str(tmp_path / "test.db"))
    create_tables(conn)
    names = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"stock", "users", "orders", "requests", "audit_log"} <= names