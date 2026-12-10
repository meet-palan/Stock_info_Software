"""Step 10: concurrency.

Each worker thread opens its OWN connection to the same database file, exactly
as separate API requests would. A barrier releases them at the same moment so
they really compete for the write lock.
"""
import threading

import pytest

from app.db import get_connection
from app.seed import reset
from app.service import ServiceError, dispatch, get_audit, get_orders, get_stock, reserve

ROUNDS = 25   # repeat so a lucky interleaving cannot hide a race


def setup_contention(db: str, on_hand: int, held: int, orders: dict[str, int]) -> None:
    """Seed users, then replace stock and orders with a contention set-up."""
    reset(db)
    conn = get_connection(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE stock SET on_hand = ?, held = ? WHERE id = 1", (on_hand, held))
        conn.execute("DELETE FROM orders")
        conn.executemany(
            "INSERT INTO orders (order_id, ordered) VALUES (?, ?)", list(orders.items())
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


def run_together(db: str, jobs: list) -> list:
    """Run each job(conn) in its own thread and connection, all starting at once.
    Returns ("OK", result) or ("ERR", code) per job, in job order."""
    barrier = threading.Barrier(len(jobs))
    outcomes = [None] * len(jobs)

    def worker(i, job):
        conn = get_connection(db)
        try:
            barrier.wait()
            outcomes[i] = ("OK", job(conn))
        except ServiceError as e:
            outcomes[i] = ("ERR", e.code)
        except Exception as e:   # anything else is a test failure, keep it visible
            outcomes[i] = ("CRASH", repr(e))
        finally:
            conn.close()

    threads = [threading.Thread(target=worker, args=(i, j)) for i, j in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return outcomes


def read_state(db: str):
    conn = get_connection(db)
    try:
        return get_stock(conn), {o["order_id"]: o for o in get_orders(conn)}, get_audit(conn)
    finally:
        conn.close()


# ---------- The assignment's concurrency check ----------

@pytest.mark.parametrize("round_no", range(ROUNDS))
def test_two_reserves_of_10_with_15_available(tmp_path, round_no):
    """15 available, two orders each want exactly 10, no partial.
    Exactly one wins; the other gets INSUFFICIENT_AVAILABLE and changes nothing."""
    db = str(tmp_path / "c.db")
    setup_contention(db, on_hand=25, held=10, orders={"O-201": 10, "O-202": 10})
    assert get_stock(get_connection(db))["available"] == 15

    outcomes = run_together(db, [
        lambda c: reserve(c, "sales1", "R-201", "O-201", 10),
        lambda c: reserve(c, "sales1", "R-202", "O-202", 10),
    ])

    kinds = sorted(kind for kind, _ in outcomes)
    assert kinds == ["ERR", "OK"], outcomes
    assert [v for k, v in outcomes if k == "ERR"] == ["INSUFFICIENT_AVAILABLE"]

    stock, orders, audit = read_state(db)
    assert (stock["reserved"], stock["available"]) == (10, 5)
    assert sorted(o["reserved"] for o in orders.values()) == [0, 10]
    assert len(audit) == 1   # only the winner is audited


def test_many_competing_reserves_never_oversell(tmp_path):
    """10 threads each reserve 10 with 35 available: exactly 3 can win."""
    db = str(tmp_path / "c.db")
    orders = {f"O-{300 + i}": 10 for i in range(10)}
    setup_contention(db, on_hand=45, held=10, orders=orders)

    jobs = [
        (lambda oid: (lambda c: reserve(c, "sales1", f"R-{oid}", oid, 10)))(oid)
        for oid in orders
    ]
    outcomes = run_together(db, jobs)

    assert not [o for o in outcomes if o[0] == "CRASH"], outcomes
    assert sum(1 for k, _ in outcomes if k == "OK") == 3
    assert all(v == "INSUFFICIENT_AVAILABLE" for k, v in outcomes if k == "ERR")

    stock, _, audit = read_state(db)
    assert (stock["reserved"], stock["available"]) == (30, 5)
    assert len(audit) == 3


def test_partial_reserves_under_contention_share_exactly_what_is_available(tmp_path):
    """Partial reserves racing for 15 units: total granted is exactly 15, never more."""
    db = str(tmp_path / "c.db")
    orders = {f"O-{400 + i}": 10 for i in range(4)}
    setup_contention(db, on_hand=25, held=10, orders=orders)

    jobs = [
        (lambda oid: (lambda c: reserve(c, "sales1", f"R-{oid}", oid, 10, allow_partial=True)))(oid)
        for oid in orders
    ]
    outcomes = run_together(db, jobs)

    granted = sum(r["reserved_now"] for k, r in outcomes if k == "OK")
    assert granted == 15
    assert get_stock(get_connection(db))["available"] == 0


@pytest.mark.parametrize("round_no", range(10))
def test_simultaneous_retries_of_same_request_dispatch_once(tmp_path, round_no):
    """D-01 sent twice at the same moment (client retry racing the original):
    one dispatch happens, the other is answered as a duplicate."""
    db = str(tmp_path / "c.db")
    reset(db)
    conn = get_connection(db)
    reserve(conn, "sales1", "R-01", "O-101", 50)
    conn.close()

    outcomes = run_together(db, [
        lambda c: dispatch(c, "warehouse1", "D-01", "O-101", 20),
        lambda c: dispatch(c, "warehouse1", "D-01", "O-101", 20),
    ])

    assert [k for k, _ in outcomes] == ["OK", "OK"], outcomes
    assert sorted(r["duplicate"] for _, r in outcomes) == [False, True]

    stock, orders, audit = read_state(db)
    assert stock["on_hand"] == 80                 # dispatched once, not twice
    assert orders["O-101"]["dispatched"] == 20
    assert [a["action"] for a in audit] == ["RESERVE", "DISPATCH"]
