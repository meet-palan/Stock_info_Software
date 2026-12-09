import sys

from app.db import DEFAULT_DB, create_tables, get_connection

TABLES = ["audit_log", "requests", "orders", "users", "stock"]


def reset(db_path: str = DEFAULT_DB) -> None:
    """Wipe all data and load the starting position."""
    conn = get_connection(db_path)
    try:
        create_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in TABLES:
                conn.execute(f"DELETE FROM {table}")
            # Restart audit_log ids from 1 (ignored if the sequence table is absent)
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'audit_log'")

            conn.execute(
                "INSERT INTO stock (id, product, warehouse, on_hand, held) "
                "VALUES (1, 'M-01', 'W-01', 100, 10)"
            )
            conn.executemany(
                "INSERT INTO users (username, role) VALUES (?, ?)",
                [("sales1", "SALES"), ("warehouse1", "WAREHOUSE")],
            )
            conn.executemany(
                "INSERT INTO orders (order_id, ordered, reserved, dispatched, cancelled) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    ("O-100", 30, 30, 0, 0),
                    ("O-101", 50, 0, 0, 0),
                    ("O-102", 25, 0, 0, 0),
                ],
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB
    reset(path)
    print(f"Database reset: {path}")
    print("Stock M-01 @ W-01: on-hand 100, held 10, reserved 30, available 60")
    print("Orders: O-100 (30, reserved 30), O-101 (50), O-102 (25)")
    print("Users: sales1 (SALES), warehouse1 (WAREHOUSE)")