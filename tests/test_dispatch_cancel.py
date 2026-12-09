import pytest

from app.db import get_connection
from app.seed import reset
from app.service import (
    ServiceError, cancel, dispatch, get_audit, get_order, get_orders,
    get_stock, reserve,
)


def make_conn(tmp_path):
    db = str(tmp_path / "t.db")
    reset(db)
    return get_connection(db)


def snapshot(conn):
    return (get_stock(conn), get_orders(conn), get_audit(conn))


def stock_tuple(conn):
    s = get_stock(conn)
    return (s["on_hand"], s["held"], s["reserved"], s["available"])


def after_events_1_and_2(conn):
    reserve(conn, "sales1", "R-01", "O-101", 50)
    reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)


def test_event_3_dispatch(tmp_path):
    conn = make_conn(tmp_path)
    after_events_1_and_2(conn)
    r = dispatch(conn, "warehouse1", "D-01", "O-101", 20)

    assert r["status"] == "ACCEPTED" and r["dispatched_now"] == 20
    assert stock_tuple(conn) == (80, 10, 70, 0)
    o = get_order(conn, "O-101")
    assert (o["reserved"], o["dispatched"], o["cancelled"], o["open_unreserved"]) == (30, 20, 0, 0)
    last = get_audit(conn)[-1]
    assert (last["actor"], last["request_id"], last["order_id"],
            last["action"], last["quantity"]) == ("warehouse1", "D-01", "O-101", "DISPATCH", 20)


def test_excessive_dispatch_rejected(tmp_path):
    conn = make_conn(tmp_path)
    after_events_1_and_2(conn)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        dispatch(conn, "warehouse1", "D-09", "O-101", 51)  # only 50 reserved
    assert e.value.code == "EXCEEDS_RESERVED"
    assert snapshot(conn) == before


def test_dispatch_with_no_reservation_rejected(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        dispatch(conn, "warehouse1", "D-09", "O-101", 5)  # nothing reserved yet
    assert e.value.code == "EXCEEDS_RESERVED"
    assert snapshot(conn) == before


def test_dispatch_unknown_order(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        dispatch(conn, "warehouse1", "D-09", "O-999", 5)
    assert e.value.code == "ORDER_NOT_FOUND"
    assert snapshot(conn) == before


@pytest.mark.parametrize("bad", [0, -1, "x"])
def test_dispatch_invalid_quantity(tmp_path, bad):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        dispatch(conn, "warehouse1", "D-09", "O-100", bad)
    assert e.value.code == "VALIDATION_ERROR"
    assert snapshot(conn) == before


def test_event_5_cancel_all_remaining(tmp_path):
    conn = make_conn(tmp_path)
    after_events_1_and_2(conn)
    dispatch(conn, "warehouse1", "D-01", "O-101", 20)
    r = cancel(conn, "sales1", "C-01", "O-101")

    assert r["cancelled_now"] == 30 and r["reservation_released"] == 30
    assert stock_tuple(conn) == (80, 10, 40, 30)
    o = get_order(conn, "O-101")
    assert (o["ordered"], o["reserved"], o["dispatched"], o["cancelled"], o["open_unreserved"]) == (50, 0, 20, 30, 0)
    assert get_audit(conn)[-1]["action"] == "CANCEL"
    assert get_audit(conn)[-1]["quantity"] == 30


def test_cancel_open_quantity_first(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 20)       # 20 reserved, 30 open
    r = cancel(conn, "sales1", "C-01", "O-101", 10)    # cancel 10 of the open part
    assert r["cancelled_now"] == 10 and r["reservation_released"] == 0
    o = get_order(conn, "O-101")
    assert (o["reserved"], o["cancelled"], o["open_unreserved"]) == (20, 10, 20)
    assert stock_tuple(conn) == (100, 10, 50, 40)      # reservation untouched


def test_cancel_dispatched_units_rejected(tmp_path):
    conn = make_conn(tmp_path)
    after_events_1_and_2(conn)
    dispatch(conn, "warehouse1", "D-01", "O-101", 20)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        cancel(conn, "sales1", "C-09", "O-101", 40)    # only 30 undispatched
    assert e.value.code == "EXCEEDS_UNDISPATCHED"
    assert snapshot(conn) == before


def test_cancel_when_nothing_left_rejected(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 50)
    dispatch(conn, "warehouse1", "D-01", "O-101", 50)  # fully dispatched
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        cancel(conn, "sales1", "C-09", "O-101")
    assert e.value.code == "NOTHING_TO_CANCEL"
    assert snapshot(conn) == before


def test_trace_events_1_2_3_5_6(tmp_path):
    """Event 4 (duplicate D-01) is added in Step 7."""
    conn = make_conn(tmp_path)

    reserve(conn, "sales1", "R-01", "O-101", 50)
    assert stock_tuple(conn) == (100, 10, 80, 10)

    r2 = reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)
    assert (r2["reserved_now"], r2["unfulfilled"]) == (10, 15)
    assert stock_tuple(conn) == (100, 10, 90, 0)

    dispatch(conn, "warehouse1", "D-01", "O-101", 20)
    assert stock_tuple(conn) == (80, 10, 70, 0)

    cancel(conn, "sales1", "C-01", "O-101")
    assert stock_tuple(conn) == (80, 10, 40, 30)

    r6 = reserve(conn, "sales1", "R-03", "O-102", 15, allow_partial=True)
    assert (r6["reserved_now"], r6["unfulfilled"]) == (15, 0)
    assert stock_tuple(conn) == (80, 10, 55, 15)

    orders = {o["order_id"]: o for o in get_orders(conn)}
    assert (orders["O-100"]["reserved"], orders["O-100"]["open_unreserved"]) == (30, 0)
    assert (orders["O-101"]["reserved"], orders["O-101"]["dispatched"], orders["O-101"]["cancelled"]) == (0, 20, 30)
    assert (orders["O-102"]["reserved"], orders["O-102"]["open_unreserved"]) == (25, 0)