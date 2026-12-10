import pytest

from app.db import get_connection
from app.seed import reset
from app.service import (
    ServiceError, cancel, dispatch, get_audit, get_orders, get_stock, reserve,
)


def make_conn(tmp_path):
    db = str(tmp_path / "t.db")
    reset(db)
    return get_connection(db)


def snapshot(conn):
    return (get_stock(conn), get_orders(conn), get_audit(conn))


def request_count(conn):
    return conn.execute("SELECT COUNT(*) AS c FROM requests").fetchone()["c"]


def test_sales_cannot_dispatch(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 50)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        dispatch(conn, "sales1", "D-01", "O-101", 20)
    assert e.value.code == "FORBIDDEN"
    assert snapshot(conn) == before
    assert request_count(conn) == 1  # only R-01


def test_warehouse_cannot_reserve(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "warehouse1", "R-01", "O-101", 50)
    assert e.value.code == "FORBIDDEN"
    assert snapshot(conn) == before
    assert request_count(conn) == 0


def test_warehouse_cannot_cancel(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        cancel(conn, "warehouse1", "C-01", "O-101")
    assert e.value.code == "FORBIDDEN"
    assert snapshot(conn) == before


@pytest.mark.parametrize("ghost", ["ghost", "", None])
def test_unknown_user_rejected(tmp_path, ghost):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, ghost, "R-01", "O-101", 50)
    assert e.value.code == "UNKNOWN_USER"
    assert snapshot(conn) == before


def test_permitted_roles_still_work(tmp_path):
    conn = make_conn(tmp_path)
    assert reserve(conn, "sales1", "R-01", "O-101", 50)["status"] == "ACCEPTED"
    assert dispatch(conn, "warehouse1", "D-01", "O-101", 20)["status"] == "ACCEPTED"
    assert cancel(conn, "sales1", "C-01", "O-101")["status"] == "ACCEPTED"


def test_forbidden_actor_cannot_replay_saved_response(tmp_path):
    conn = make_conn(tmp_path)
    reserve(conn, "sales1", "R-01", "O-101", 50)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "warehouse1", "R-01", "O-101", 50)  # same ID, same details
    assert e.value.code == "FORBIDDEN"  # not a duplicate replay


def test_forbidden_attempt_does_not_consume_request_id(tmp_path):
    conn = make_conn(tmp_path)
    with pytest.raises(ServiceError):
        reserve(conn, "warehouse1", "R-01", "O-101", 50)
    r = reserve(conn, "sales1", "R-01", "O-101", 50)  # right user, same ID
    assert r["duplicate"] is False and r["status"] == "ACCEPTED"


@pytest.mark.parametrize("bad_id", ["", "   "])
def test_blank_request_id_rejected(tmp_path, bad_id):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        reserve(conn, "sales1", bad_id, "O-101", 50)
    assert e.value.code == "VALIDATION_ERROR"
    assert snapshot(conn) == before


def test_boolean_quantity_rejected(tmp_path):
    conn = make_conn(tmp_path)
    before = snapshot(conn)
    with pytest.raises(ServiceError) as e:
        cancel(conn, "sales1", "C-01", "O-101", True)  # True is not a quantity
    assert e.value.code == "VALIDATION_ERROR"
    assert snapshot(conn) == before