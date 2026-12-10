"""Step 10: required rejections, atomic rollback and restart.

Every rejection must leave the database exactly as it was: stock, orders,
audit log and the saved request IDs.
"""
import pytest

import app.service as service
from app.db import get_connection
from app.seed import reset
from app.service import ServiceError, cancel, dispatch, get_audit, get_orders, get_stock, reserve


def make_db(tmp_path):
    db = str(tmp_path / "r.db")
    reset(db)
    return db


def full_snapshot(conn):
    """Everything a rejected action must not touch."""
    requests = [dict(r) for r in conn.execute(
        "SELECT request_id, action, fingerprint, actor FROM requests ORDER BY request_id")]
    return get_stock(conn), get_orders(conn), get_audit(conn), requests


def prepare(conn):
    """A realistic mid-scenario position: O-101 reserved 50, then 20 dispatched."""
    reserve(conn, "sales1", "R-01", "O-101", 50)
    dispatch(conn, "warehouse1", "D-01", "O-101", 20)


# The assignment's required rejections, plus related ones.
# (name, call, expected error code)
REJECTIONS = [
    ("dispatch more than reserved",
     lambda c: dispatch(c, "warehouse1", "D-02", "O-101", 31), "EXCEEDS_RESERVED"),
    ("reserve beyond order's open quantity",
     lambda c: reserve(c, "sales1", "R-02", "O-102", 26), "EXCEEDS_OPEN_QUANTITY"),
    ("cancel already-dispatched units",
     lambda c: cancel(c, "sales1", "C-01", "O-101", 31), "EXCEEDS_UNDISPATCHED"),
    ("sales tries to dispatch",
     lambda c: dispatch(c, "sales1", "D-02", "O-101", 5), "FORBIDDEN"),
    ("warehouse tries to reserve",
     lambda c: reserve(c, "warehouse1", "R-02", "O-102", 5), "FORBIDDEN"),
    ("warehouse tries to cancel",
     lambda c: cancel(c, "warehouse1", "C-01", "O-101"), "FORBIDDEN"),
    ("unknown user",
     lambda c: reserve(c, "intruder", "R-02", "O-102", 5), "UNKNOWN_USER"),
    ("request ID reused with different quantity",
     lambda c: dispatch(c, "warehouse1", "D-01", "O-101", 5), "REQUEST_ID_CONFLICT"),
    ("request ID reused for a different action",
     lambda c: cancel(c, "sales1", "D-01", "O-101"), "REQUEST_ID_CONFLICT"),
    ("reserve more than available",
     lambda c: reserve(c, "sales1", "R-02", "O-102", 25), "INSUFFICIENT_AVAILABLE"),
    ("unknown order",
     lambda c: reserve(c, "sales1", "R-02", "O-999", 5), "ORDER_NOT_FOUND"),
    ("zero quantity",
     lambda c: reserve(c, "sales1", "R-02", "O-102", 0), "VALIDATION_ERROR"),
    ("negative quantity",
     lambda c: dispatch(c, "warehouse1", "D-02", "O-101", -5), "VALIDATION_ERROR"),
    ("fractional quantity",
     lambda c: reserve(c, "sales1", "R-02", "O-102", 2.5), "VALIDATION_ERROR"),
    ("text quantity",
     lambda c: reserve(c, "sales1", "R-02", "O-102", "5"), "VALIDATION_ERROR"),
]


@pytest.mark.parametrize("name,call,code", REJECTIONS, ids=[r[0] for r in REJECTIONS])
def test_rejection_changes_nothing(tmp_path, name, call, code):
    conn = get_connection(make_db(tmp_path))
    prepare(conn)
    # On-hand 80, held 10, reserved 60 (O-100 30 + O-101 30), so available 10.
    # O-101: reserved 30, dispatched 20. O-102: 25 open.
    before = full_snapshot(conn)

    with pytest.raises(ServiceError) as e:
        call(conn)

    assert e.value.code == code
    assert full_snapshot(conn) == before


def test_rejected_action_does_not_block_later_valid_actions(tmp_path):
    conn = get_connection(make_db(tmp_path))
    prepare(conn)
    with pytest.raises(ServiceError):
        dispatch(conn, "warehouse1", "D-02", "O-101", 31)
    # Same request ID, now valid: it was never consumed by the rejection
    r = dispatch(conn, "warehouse1", "D-02", "O-101", 30)
    assert (r["status"], r["duplicate"]) == ("ACCEPTED", False)


# ---------- Atomicity: a crash part-way through rolls everything back ----------

@pytest.mark.parametrize("action", ["reserve", "dispatch", "cancel"])
def test_failure_after_writes_rolls_back_everything(tmp_path, monkeypatch, action):
    """Simulate a crash at the last step of an action (saving the request record),
    after stock, order and audit rows were already written in the transaction."""
    conn = get_connection(make_db(tmp_path))
    reserve(conn, "sales1", "R-00", "O-101", 30)
    before = full_snapshot(conn)

    def boom(*args, **kwargs):
        raise RuntimeError("simulated crash")
    monkeypatch.setattr(service, "_save_request", boom)

    calls = {
        "reserve": lambda: reserve(conn, "sales1", "R-01", "O-102", 10),
        "dispatch": lambda: dispatch(conn, "warehouse1", "D-01", "O-101", 10),
        "cancel": lambda: cancel(conn, "sales1", "C-01", "O-101"),
    }
    with pytest.raises(RuntimeError):
        calls[action]()

    assert full_snapshot(conn) == before
    assert not conn.in_transaction   # lock released, connection usable

    monkeypatch.undo()
    calls[action]()   # the same request now succeeds normally
    assert full_snapshot(conn) != before


# ---------- Restart: accepted data survives ----------

def test_accepted_data_survives_restart(tmp_path):
    db = make_db(tmp_path)
    conn = get_connection(db)
    prepare(conn)
    with pytest.raises(ServiceError):
        dispatch(conn, "warehouse1", "D-02", "O-101", 99)
    before = full_snapshot(conn)
    conn.close()                                  # "shut down"

    conn = get_connection(db)                     # "start again"
    try:
        assert full_snapshot(conn) == before
        stock = get_stock(conn)
        assert (stock["on_hand"], stock["reserved"]) == (80, 60)
        # The duplicate store survived too: a retry of D-01 is still recognised
        assert dispatch(conn, "warehouse1", "D-01", "O-101", 20)["duplicate"] is True
        assert get_stock(conn)["on_hand"] == 80
    finally:
        conn.close()
