from app.db import get_connection
from app.seed import reset
from app.service import get_audit, get_order, get_orders, get_stock


def make_conn(tmp_path):
    db = str(tmp_path / "t.db")
    reset(db)
    return get_connection(db)


def test_starting_stock(tmp_path):
    conn = make_conn(tmp_path)
    assert get_stock(conn) == {
        "product": "M-01",
        "warehouse": "W-01",
        "on_hand": 100,
        "held": 10,
        "reserved": 30,
        "available": 60,
    }


def test_starting_orders(tmp_path):
    conn = make_conn(tmp_path)
    orders = {o["order_id"]: o for o in get_orders(conn)}
    assert orders["O-100"] == {
        "order_id": "O-100", "ordered": 30, "reserved": 30,
        "dispatched": 0, "cancelled": 0, "open_unreserved": 0,
    }
    assert orders["O-101"]["open_unreserved"] == 50
    assert orders["O-102"]["open_unreserved"] == 25


def test_get_order_and_missing(tmp_path):
    conn = make_conn(tmp_path)
    assert get_order(conn, "O-101")["ordered"] == 50
    assert get_order(conn, "O-999") is None


def test_audit_starts_empty(tmp_path):
    conn = make_conn(tmp_path)
    assert get_audit(conn) == []