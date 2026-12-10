"""Step 9: the official six-event scenario.

Checks, after every event: the action result, the warehouse balances, every
order's position, the audit log, and the invariants. Also checks that the
committed docs/trace.md matches what the code produces.
"""
import pytest

from app.db import get_connection
from app.scenario import EVENTS, TRACE_FILE, generate_trace, run_scenario
from app.service import get_audit

STARTING_ON_HAND = 100

# Expected state after each event.
# stock:  (on_hand, held, reserved, available)
# orders: order_id -> (reserved, dispatched, cancelled, open_unreserved)
EXPECTED = {
    1: dict(stock=(100, 10, 80, 10), audit=1,
            orders={"O-100": (30, 0, 0, 0), "O-101": (50, 0, 0, 0), "O-102": (0, 0, 0, 25)}),
    2: dict(stock=(100, 10, 90, 0), audit=2,
            orders={"O-100": (30, 0, 0, 0), "O-101": (50, 0, 0, 0), "O-102": (10, 0, 0, 15)}),
    3: dict(stock=(80, 10, 70, 0), audit=3,
            orders={"O-100": (30, 0, 0, 0), "O-101": (30, 20, 0, 0), "O-102": (10, 0, 0, 15)}),
    4: dict(stock=(80, 10, 70, 0), audit=3,
            orders={"O-100": (30, 0, 0, 0), "O-101": (30, 20, 0, 0), "O-102": (10, 0, 0, 15)}),
    5: dict(stock=(80, 10, 40, 30), audit=4,
            orders={"O-100": (30, 0, 0, 0), "O-101": (0, 20, 30, 0), "O-102": (10, 0, 0, 15)}),
    6: dict(stock=(80, 10, 55, 15), audit=5,
            orders={"O-100": (30, 0, 0, 0), "O-101": (0, 20, 30, 0), "O-102": (25, 0, 0, 0)}),
}

ORDERED = {"O-100": 30, "O-101": 50, "O-102": 25}


@pytest.fixture
def scenario(tmp_path):
    db = str(tmp_path / "scenario.db")
    rows = run_scenario(db)
    return db, {r["event"]: r for r in rows}


def stock_tuple(stock):
    return (stock["on_hand"], stock["held"], stock["reserved"], stock["available"])


def order_tuple(order):
    return (order["reserved"], order["dispatched"], order["cancelled"],
            order["open_unreserved"])


# ---------- Balances and positions after every event ----------

def test_all_six_events_ran():
    assert [e[0] for e in EVENTS] == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("event", sorted(EXPECTED))
def test_stock_after_event(scenario, event):
    _, rows = scenario
    assert stock_tuple(rows[event]["stock"]) == EXPECTED[event]["stock"]


@pytest.mark.parametrize("event", sorted(EXPECTED))
def test_order_positions_after_event(scenario, event):
    _, rows = scenario
    actual = {oid: order_tuple(o) for oid, o in rows[event]["orders"].items()}
    assert actual == EXPECTED[event]["orders"]


@pytest.mark.parametrize("event", sorted(EXPECTED))
def test_audit_count_after_event(scenario, event):
    _, rows = scenario
    assert rows[event]["audit_rows"] == EXPECTED[event]["audit"]


# ---------- Action results ----------

def test_event_1_result(scenario):
    r = scenario[1][1]["result"]
    assert (r["status"], r["reserved_now"], r["unfulfilled"], r["duplicate"]) == (
        "ACCEPTED", 50, 0, False)


def test_event_2_partial_result(scenario):
    r = scenario[1][2]["result"]
    assert (r["status"], r["requested"], r["reserved_now"], r["unfulfilled"]) == (
        "PARTIAL", 25, 10, 15)


def test_event_3_result(scenario):
    r = scenario[1][3]["result"]
    assert (r["status"], r["dispatched_now"], r["duplicate"]) == ("ACCEPTED", 20, False)


def test_event_4_returns_original_result_as_duplicate(scenario):
    _, rows = scenario
    original, repeat = rows[3]["result"], rows[4]["result"]
    assert repeat["duplicate"] is True
    # The saved original response comes back unchanged...
    for key in ("request_id", "action", "order_id", "status", "requested", "dispatched_now"):
        assert repeat[key] == original[key]
    # ...while the balances shown are the current ones.
    assert stock_tuple(repeat["stock"]) == EXPECTED[4]["stock"]


def test_event_5_result(scenario):
    r = scenario[1][5]["result"]
    assert (r["cancelled_now"], r["reservation_released"]) == (30, 30)


def test_event_6_result(scenario):
    r = scenario[1][6]["result"]
    assert (r["status"], r["reserved_now"], r["unfulfilled"]) == ("ACCEPTED", 15, 0)


# ---------- Audit log ----------

def test_audit_log_records_each_accepted_change(scenario):
    db, _ = scenario
    conn = get_connection(db)
    try:
        audit = [(a["actor"], a["request_id"], a["order_id"], a["action"], a["quantity"])
                 for a in get_audit(conn)]
    finally:
        conn.close()
    assert audit == [
        ("sales1", "R-01", "O-101", "RESERVE", 50),
        ("sales1", "R-02", "O-102", "RESERVE", 10),   # granted, not requested
        ("warehouse1", "D-01", "O-101", "DISPATCH", 20),
        ("sales1", "C-01", "O-101", "CANCEL", 30),    # no row for the duplicate
        ("sales1", "R-03", "O-102", "RESERVE", 15),
    ]


# ---------- Invariants after every event ----------

@pytest.mark.parametrize("event", sorted(EXPECTED))
def test_invariants_hold(scenario, event):
    _, rows = scenario
    s, orders = rows[event]["stock"], rows[event]["orders"]

    assert s["reserved"] >= 0
    assert s["available"] >= 0
    assert s["on_hand"] >= s["held"] + s["reserved"]
    assert s["available"] == s["on_hand"] - s["held"] - s["reserved"]
    assert s["reserved"] == sum(o["reserved"] for o in orders.values())

    for oid, o in orders.items():
        assert o["ordered"] == ORDERED[oid]
        assert min(o["reserved"], o["dispatched"], o["cancelled"], o["open_unreserved"]) >= 0
        assert o["reserved"] + o["dispatched"] + o["cancelled"] <= o["ordered"]

    # Boxes are never created or lost: on-hand only falls by what was dispatched.
    assert s["on_hand"] + sum(o["dispatched"] for o in orders.values()) == STARTING_ON_HAND


# ---------- Persistence and documentation ----------

def test_final_state_survives_reopen(scenario):
    db, rows = scenario
    conn = get_connection(db)   # fresh connection, as after a restart
    try:
        from app.service import get_orders, get_stock
        assert stock_tuple(get_stock(conn)) == EXPECTED[6]["stock"]
        assert {o["order_id"]: order_tuple(o) for o in get_orders(conn)} == EXPECTED[6]["orders"]
    finally:
        conn.close()


def test_scenario_is_repeatable(tmp_path):
    first = run_scenario(str(tmp_path / "a.db"))
    second = run_scenario(str(tmp_path / "a.db"))   # same file: reset must wipe it
    assert [stock_tuple(r["stock"]) for r in first] == [stock_tuple(r["stock"]) for r in second]


def test_docs_trace_matches_code():
    assert TRACE_FILE.exists(), "Run: python -m app.scenario --write"
    assert TRACE_FILE.read_text(encoding="utf-8") == generate_trace(), (
        "docs/trace.md is out of date. Run: python -m app.scenario --write"
    )
