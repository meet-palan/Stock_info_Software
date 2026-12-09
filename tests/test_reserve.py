import pytest

from app.db import get_connection
from app.seed import reset
from app.service import ServiceError, get_audit, get_order, get_orders, get_stock, reserve


def make_conn(tmp_path):
    db = str(tmp_path / "t.db")
    reset(db)
    return get_connection(db)


def snapshot(conn):
    return (get_stock(conn), get_orders(conn), get_audit(conn))


def test_event_1_full_reservation(tmp_path):
    conn = make_conn(tmp_path)
    r = reserve(conn, "sales1", "R-01", "O-101", 50)

    assert r["status"] == "ACCEPTED"
    assert r["reserved_now"] == 50 and r["unfulfilled"] == 0
    s = get_stock(conn)
    assert (s["on_hand"], s["held"], s["reserved"], s["available"]) == (100, 10, 80, 10)
    o = get_order(conn, "O-101")
    assert (o["reserved"], o["open_unreserved"]) == (50, 0)

    audit = get_audit(conn)
    assert len(audit) == 1
    assert (audit[0]["actor"], audit[0]["request_id"], audit[0]["order_id"],
            audit[0]["action"], audit[0]["quantity"]) == ("sales1", "R-01", "O-101", "RESERVE", 50)


def test_event_2_partial_reservation(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 50)
    r = reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)

    assert r["status"] == "PARTIAL"
    assert r["requested"] == 25 and r["reserved_now"] == 10 and r["unfulfilled"] == 15
    s = get_stock(conn)
    assert (s["on_hand"], s["held"], s["reserved"], s["available"]) == (100, 10, 90, 0)
    o = get_order(conn, "O-102")
    assert (o["reserved"], o["open_unreserved"]) == (10, 15)
    assert get_audit(conn)[-1]["quantity"] == 10  # audit records what was actually reserved


def test_full_reservation_rejected_when_not_enough_available(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 50)   # available is now 10
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "sales1", "R-02", "O-102", 25)  # not partial
    assert e.value.code == "INSUFFICIENT_AVAILABLE"
    assert snapshot(conn) == before  # nothing changed, no audit row


def test_reserve_beyond_open_quantity_rejected(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "sales1", "R-01", "O-101", 60)  # order is only for 50
    assert e.value.code == "EXCEEDS_OPEN_QUANTITY"
    assert snapshot(conn) == before


def test_partial_with_zero_available_rejected(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 50)
    reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)  # available now 0
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "sales1", "R-03", "O-102", 15, allow_partial=True)
    assert e.value.code == "INSUFFICIENT_AVAILABLE"
    assert snapshot(conn) == before


@pytest.mark.parametrize("bad", [0, -5, "abc", 2.5])
def test_invalid_quantity_rejected(tmp_path, bad):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "sales1", "R-01", "O-101", bad)
    assert e.value.code == "VALIDATION_ERROR"
    assert snapshot(conn) == before


def test_unknown_order_rejected(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "sales1", "R-01", "O-999", 5)
    assert e.value.code == "ORDER_NOT_FOUND"
    assert snapshot(conn) == before