from app.db import get_connection
from app.seed import reset


def test_seed_loads_starting_position(tmp_path):
    db = str(tmp_path / "t.db")
    reset(db)
    conn = get_connection(db)

    stock = conn.execute("SELECT * FROM stock").fetchone()
    assert (stock["on_hand"], stock["held"]) == (100, 10)

    reserved = conn.execute("SELECT SUM(reserved) AS r FROM orders").fetchone()["r"]
    assert reserved == 30
    assert stock["on_hand"] - stock["held"] - reserved == 60  # available

    orders = {r["order_id"]: dict(r) for r in conn.execute("SELECT * FROM orders")}
    assert orders["O-100"]["reserved"] == 30
    assert orders["O-101"]["ordered"] == 50 and orders["O-101"]["reserved"] == 0
    assert orders["O-102"]["ordered"] == 25 and orders["O-102"]["reserved"] == 0

    roles = {r["username"]: r["role"] for r in conn.execute("SELECT * FROM users")}
    assert roles == {"sales1": "SALES", "warehouse1": "WAREHOUSE"}


def test_reset_twice_gives_same_result(tmp_path):
    db = str(tmp_path / "t.db")
    reset(db)
    reset(db)
    conn = get_connection(db)
    assert conn.execute("SELECT COUNT(*) AS c FROM orders").fetchone()["c"] == 3
    assert conn.execute("SELECT COUNT(*) AS c FROM stock").fetchone()["c"] == 1
    assert conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 2