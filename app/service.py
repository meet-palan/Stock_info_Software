import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone


class ServiceError(Exception):
    """A rejected action. Carries a stable code the API and tests can check."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def transaction(conn: sqlite3.Connection):
    """One atomic unit of work. BEGIN IMMEDIATE takes the write lock up front,
    so a competing writer waits here. Any error rolls everything back."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _validate_quantity(quantity) -> None:
    # bool is a subclass of int in Python, so exclude it explicitly
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ServiceError(
            "VALIDATION_ERROR",
            "Quantity must be a whole number greater than 0.",
            {"quantity": quantity},
        )


def _validate_text(name: str, value) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ServiceError(
            "VALIDATION_ERROR", f"{name} is required.", {name: value}
        )


# ---------- Read functions (Step 4) ----------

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


# ---------- Reserve (Step 5) ----------

def reserve(
    conn: sqlite3.Connection,
    actor: str,
    request_id: str,
    order_id: str,
    quantity: int,
    allow_partial: bool = False,
) -> dict:
    """Reserve stock for an order. Atomic. Raises ServiceError if rejected."""
    _validate_text("request_id", request_id)
    _validate_text("order_id", order_id)
    _validate_quantity(quantity)

    with transaction(conn):
        order = get_order(conn, order_id)
        if order is None:
            raise ServiceError(
                "ORDER_NOT_FOUND", f"Order {order_id} does not exist.",
                {"order_id": order_id},
            )

        open_qty = order["open_unreserved"]
        if quantity > open_qty:
            raise ServiceError(
                "EXCEEDS_OPEN_QUANTITY",
                f"Requested {quantity} but only {open_qty} is still open on {order_id}.",
                {"requested": quantity, "open_unreserved": open_qty},
            )

        available = get_stock(conn)["available"]  # read inside the lock

        if allow_partial:
            granted = min(quantity, available)
            if granted == 0:
                raise ServiceError(
                    "INSUFFICIENT_AVAILABLE",
                    "No stock is available to reserve right now.",
                    {"requested": quantity, "available": available},
                )
        else:
            if quantity > available:
                raise ServiceError(
                    "INSUFFICIENT_AVAILABLE",
                    f"Requested {quantity} but only {available} is available.",
                    {"requested": quantity, "available": available},
                )
            granted = quantity

        conn.execute(
            "UPDATE orders SET reserved = reserved + ? WHERE order_id = ?",
            (granted, order_id),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, request_id, order_id, action, quantity, created_at) "
            "VALUES (?, ?, ?, 'RESERVE', ?, ?)",
            (actor, request_id, order_id, granted, now_iso()),
        )

        result = {
            "request_id": request_id,
            "action": "RESERVE",
            "order_id": order_id,
            "status": "ACCEPTED" if granted == quantity else "PARTIAL",
            "requested": quantity,
            "reserved_now": granted,
            "unfulfilled": quantity - granted,
        }

    # Balances are read after commit: they show the position after this action
    result["order"] = get_order(conn, order_id)
    result["stock"] = get_stock(conn)
    return result

# ---------- Dispatch (Step 6) ----------

def dispatch(
    conn: sqlite3.Connection,
    actor: str,
    request_id: str,
    order_id: str,
    quantity: int,
) -> dict:
    """Ship reserved stock. Reduces on-hand and the reservation by the same amount."""
    _validate_text("request_id", request_id)
    _validate_text("order_id", order_id)
    _validate_quantity(quantity)

    with transaction(conn):
        order = get_order(conn, order_id)
        if order is None:
            raise ServiceError(
                "ORDER_NOT_FOUND", f"Order {order_id} does not exist.",
                {"order_id": order_id},
            )

        if quantity > order["reserved"]:
            raise ServiceError(
                "EXCEEDS_RESERVED",
                f"Requested {quantity} but only {order['reserved']} is reserved on {order_id}.",
                {"requested": quantity, "reserved": order["reserved"]},
            )

        conn.execute("UPDATE stock SET on_hand = on_hand - ? WHERE id = 1", (quantity,))
        conn.execute(
            "UPDATE orders SET reserved = reserved - ?, dispatched = dispatched + ? "
            "WHERE order_id = ?",
            (quantity, quantity, order_id),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, request_id, order_id, action, quantity, created_at) "
            "VALUES (?, ?, ?, 'DISPATCH', ?, ?)",
            (actor, request_id, order_id, quantity, now_iso()),
        )

        result = {
            "request_id": request_id,
            "action": "DISPATCH",
            "order_id": order_id,
            "status": "ACCEPTED",
            "requested": quantity,
            "dispatched_now": quantity,
        }

    result["order"] = get_order(conn, order_id)
    result["stock"] = get_stock(conn)
    return result


# ---------- Cancel (Step 6) ----------

def cancel(
    conn: sqlite3.Connection,
    actor: str,
    request_id: str,
    order_id: str,
    quantity: int | None = None,
) -> dict:
    """Cancel undispatched quantity. quantity=None cancels everything undispatched."""
    _validate_text("request_id", request_id)
    _validate_text("order_id", order_id)
    if quantity is not None:
        _validate_quantity(quantity)

    with transaction(conn):
        order = get_order(conn, order_id)
        if order is None:
            raise ServiceError(
                "ORDER_NOT_FOUND", f"Order {order_id} does not exist.",
                {"order_id": order_id},
            )

        open_qty = order["open_unreserved"]
        undispatched = order["reserved"] + open_qty
        if undispatched == 0:
            raise ServiceError(
                "NOTHING_TO_CANCEL",
                f"{order_id} has no undispatched quantity left.",
                {"undispatched": 0},
            )

        to_cancel = undispatched if quantity is None else quantity
        if to_cancel > undispatched:
            raise ServiceError(
                "EXCEEDS_UNDISPATCHED",
                f"Requested {to_cancel} but only {undispatched} is undispatched on {order_id}. "
                "Dispatched units cannot be cancelled.",
                {"requested": to_cancel, "undispatched": undispatched},
            )

        # Cancel open (unreserved) quantity first, then release reservation
        released = max(0, to_cancel - open_qty)

        conn.execute(
            "UPDATE orders SET reserved = reserved - ?, cancelled = cancelled + ? "
            "WHERE order_id = ?",
            (released, to_cancel, order_id),
        )
        conn.execute(
            "INSERT INTO audit_log (actor, request_id, order_id, action, quantity, created_at) "
            "VALUES (?, ?, ?, 'CANCEL', ?, ?)",
            (actor, request_id, order_id, to_cancel, now_iso()),
        )

        result = {
            "request_id": request_id,
            "action": "CANCEL",
            "order_id": order_id,
            "status": "ACCEPTED",
            "cancelled_now": to_cancel,
            "reservation_released": released,
        }

    result["order"] = get_order(conn, order_id)
    result["stock"] = get_stock(conn)
    return result