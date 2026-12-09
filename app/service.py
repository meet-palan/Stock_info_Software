import sqlite3


def get_stock(conn: sqlite3.Connection) -> dict:
    """Warehouse position: on-hand, held, total reserved, available."""
    row = conn.execute(
        "SELECT product, warehouse, on_hand, held FROM stock WHERE id = 1"
    ).fetchone()
    reserved = conn.execute(
        "SELECT COALESCE(SUM(reserved), 0) AS r FROM orders"
    ).fetchone()["r"]
    return {
        "product": row["product"],
        "warehouse": row["warehouse"],
        "on_hand": row["on_hand"],
        "held": row["held"],
        "reserved": reserved,
        "available": row["on_hand"] - row["held"] - reserved,
    }


def _order_view(row: sqlite3.Row) -> dict:
    return {
        "order_id": row["order_id"],
        "ordered": row["ordered"],
        "reserved": row["reserved"],
        "dispatched": row["dispatched"],
        "cancelled": row["cancelled"],
        "open_unreserved": (
            row["ordered"] - row["reserved"] - row["dispatched"] - row["cancelled"]
        ),
    }


def get_orders(conn: sqlite3.Connection) -> list[dict]:
    """All orders with their positions."""
    rows = conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
    return [_order_view(r) for r in rows]


def get_order(conn: sqlite3.Connection, order_id: str) -> dict | None:
    """One order's position, or None if it does not exist."""
    row = conn.execute(
        "SELECT * FROM orders WHERE order_id = ?", (order_id,)
    ).fetchone()
    return _order_view(row) if row else None


def get_audit(conn: sqlite3.Connection) -> list[dict]:
    """Audit entries, oldest first."""
    rows = conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()
    return [dict(r) for r in rows]