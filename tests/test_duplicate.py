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


def request_count(conn):
    return conn.execute("SELECT COUNT(*) AS c FROM requests").fetchone()["c"]


def through_event_3(conn):
    reserve(conn, "sales1", "R-01", "O-101", 50)
    reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)
    return dispatch(conn, "warehouse1", "D-01", "O-101", 20)


def test_first_call_is_not_a_duplicate(tmp_path):
    conn = make_conn(tmp_path)
    r = through_event_3(conn)
    assert r["duplicate"] is False


def test_event_4_duplicate_dispatch_changes_nothing(tmp_path):
    conn = make_conn(tmp_path)
    through_event_3(conn)
    before = snapshot(conn)

    r = dispatch(conn, "warehouse1", "D-01", "O-101", 20)   # same ID, same details

    assert r["duplicate"] is True
    assert r["status"] == "ACCEPTED" and r["dispatched_now"] == 20  # original result
    assert stock_tuple(conn) == (80, 10, 70, 0)                     # no second dispatch
    assert (r["stock"]["on_hand"], r["stock"]["reserved"]) == (80, 70)
    assert snapshot(conn) == before                                 # no new audit row
    assert len(get_audit(conn)) == 3  # R-01, R-02, D-01 only


def test_replay_shows_original_result_but_current_balances(tmp_path):
    conn = make_conn(tmp_path)
    through_event_3(conn)
    cancel(conn, "sales1", "C-01", "O-101")      # balances move on

    r = dispatch(conn, "warehouse1", "D-01", "O-101", 20)  # replay of D-01

    assert r["duplicate"] is True
    assert r["dispatched_now"] == 20             # what happened the first time
    assert r["stock"]["reserved"] == 40          # today's balance, not 70
    assert r["stock"]["available"] == 30
    assert (r["order"]["reserved"], r["order"]["cancelled"]) == (0, 30)


def test_partial_reserve_replay_does_not_reserve_more(tmp_path):
    conn = make_conn(tmp_path)
    through_event_3(conn)
    cancel(conn, "sales1", "C-01", "O-101")      # now 30 available
    before = snapshot(conn)

    r = reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)  # replay

    assert r["duplicate"] is True
    assert (r["reserved_now"], r["unfulfilled"]) == (10, 15)  # original outcome
    assert snapshot(conn) == before                           # nothing extra reserved


def test_same_id_different_quantity_rejected(tmp_path):
    conn = make_conn(tmp_path)
    through_event_3(conn)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        dispatch(conn, "warehouse1", "D-01", "O-101", 25)   # D-01 was 20
    assert e.value.code == "REQUEST_ID_CONFLICT"
    assert snapshot(conn) == before


def test_same_id_different_action_rejected(tmp_path):
    conn = make_conn(tmp_path)
    through_event_3(conn)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        cancel(conn, "sales1", "D-01", "O-101")             # D-01 was a dispatch
    assert e.value.code == "REQUEST_ID_CONFLICT"
    assert snapshot(conn) == before


def test_rejected_request_is_not_saved_so_id_can_be_reused(tmp_path):
    conn = make_conn(tmp_path)
    with pytest.raises(ServiceError):
        reserve(conn, "sales1", "R-01", "O-101", 60)        # exceeds open quantity
    assert request_count(conn) == 0

    r = reserve(conn, "sales1", "R-01", "O-101", 50)        # corrected retry, same ID
    assert r["duplicate"] is False and r["status"] == "ACCEPTED"
    assert request_count(conn) == 1


def test_full_six_event_trace(tmp_path):
    conn = make_conn(tmp_path)

    r1 = reserve(conn, "sales1", "R-01", "O-101", 50)
    assert r1["status"] == "ACCEPTED"
    assert stock_tuple(conn) == (100, 10, 80, 10)

    r2 = reserve(conn, "sales1", "R-02", "O-102", 25, allow_partial=True)
    assert (r2["status"], r2["reserved_now"], r2["unfulfilled"]) == ("PARTIAL", 10, 15)
    assert stock_tuple(conn) == (100, 10, 90, 0)

    r3 = dispatch(conn, "warehouse1", "D-01", "O-101", 20)
    assert r3["duplicate"] is False
    assert stock_tuple(conn) == (80, 10, 70, 0)

    r4 = dispatch(conn, "warehouse1", "D-01", "O-101", 20)   # Event 4
    assert r4["duplicate"] is True
    assert stock_tuple(conn) == (80, 10, 70, 0)

    r5 = cancel(conn, "sales1", "C-01", "O-101")
    assert (r5["cancelled_now"], r5["reservation_released"]) == (30, 30)
    assert stock_tuple(conn) == (80, 10, 40, 30)

    r6 = reserve(conn, "sales1", "R-03", "O-102", 15, allow_partial=True)
    assert (r6["status"], r6["reserved_now"], r6["unfulfilled"]) == ("ACCEPTED", 15, 0)
    assert stock_tuple(conn) == (80, 10, 55, 15)

    orders = {o["order_id"]: o for o in get_orders(conn)}
    o101 = orders["O-101"]
    assert (o101["ordered"], o101["reserved"], o101["dispatched"],
            o101["cancelled"], o101["open_unreserved"]) == (50, 0, 20, 30, 0)
    o102 = orders["O-102"]
    assert (o102["ordered"], o102["reserved"], o102["dispatched"],
            o102["cancelled"], o102["open_unreserved"]) == (25, 25, 0, 0, 0)

    assert len(get_audit(conn)) == 5   # R-01, R-02, D-01, C-01, R-03 (the duplicate adds none)