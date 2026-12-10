"""Step 11: the HTTP API, end to end through FastAPI's test client."""
import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.seed import reset

SALES = {"X-User": "sales1"}
WAREHOUSE = {"X-User": "warehouse1"}


@pytest.fixture
def client(tmp_path):
    db = str(tmp_path / "api.db")
    reset(db)
    with TestClient(create_app(db)) as c:
        yield c


def stock(client):
    s = client.get("/stock").json()
    return (s["on_hand"], s["held"], s["reserved"], s["available"])


def state(client):
    return client.get("/stock").json(), client.get("/orders").json(), client.get("/audit").json()


# ---------- Reads and page ----------

def test_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "<title>" in r.text


def test_reads(client):
    assert stock(client) == (100, 10, 30, 60)
    assert [o["order_id"] for o in client.get("/orders").json()] == ["O-100", "O-101", "O-102"]
    assert client.get("/orders/O-101").json()["open_unreserved"] == 50
    assert client.get("/audit").json() == []
    assert client.get("/users").json() == [
        {"username": "sales1", "role": "SALES"},
        {"username": "warehouse1", "role": "WAREHOUSE"},
    ]


def test_unknown_order_read_is_404(client):
    r = client.get("/orders/O-999")
    assert r.status_code == 404 and r.json()["error"]["code"] == "ORDER_NOT_FOUND"


def test_new_empty_database_is_seeded_on_startup(tmp_path):
    with TestClient(create_app(str(tmp_path / "fresh.db"))) as c:
        assert stock(c) == (100, 10, 30, 60)


def test_existing_data_is_not_reseeded_on_restart(tmp_path):
    db = str(tmp_path / "keep.db")
    with TestClient(create_app(db)) as c:
        c.post("/reserve", headers=SALES,
               json={"request_id": "R-01", "order_id": "O-101", "quantity": 50})
    with TestClient(create_app(db)) as c:      # restart
        assert stock(c) == (100, 10, 80, 10)


# ---------- The six events over HTTP ----------

def test_six_event_scenario_over_http(client):
    r = client.post("/reserve", headers=SALES,
                    json={"request_id": "R-01", "order_id": "O-101", "quantity": 50})
    assert r.status_code == 200 and r.json()["status"] == "ACCEPTED"
    assert stock(client) == (100, 10, 80, 10)

    r = client.post("/reserve", headers=SALES, json={
        "request_id": "R-02", "order_id": "O-102", "quantity": 25, "allow_partial": True})
    assert (r.json()["status"], r.json()["reserved_now"], r.json()["unfulfilled"]) == ("PARTIAL", 10, 15)
    assert stock(client) == (100, 10, 90, 0)

    d01 = {"request_id": "D-01", "order_id": "O-101", "quantity": 20}
    first = client.post("/dispatch", headers=WAREHOUSE, json=d01)
    assert first.status_code == 200 and first.json()["duplicate"] is False
    assert stock(client) == (80, 10, 70, 0)

    again = client.post("/dispatch", headers=WAREHOUSE, json=d01)
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["dispatched_now"] == 20
    assert stock(client) == (80, 10, 70, 0)

    r = client.post("/cancel", headers=SALES, json={"request_id": "C-01", "order_id": "O-101"})
    assert (r.json()["cancelled_now"], r.json()["reservation_released"]) == (30, 30)
    assert stock(client) == (80, 10, 40, 30)

    r = client.post("/reserve", headers=SALES, json={
        "request_id": "R-03", "order_id": "O-102", "quantity": 15, "allow_partial": True})
    assert r.json()["status"] == "ACCEPTED"
    assert stock(client) == (80, 10, 55, 15)
    assert len(client.get("/audit").json()) == 5


# ---------- Errors: status code, error code, and nothing changed ----------

ERRORS = [
    ("no user header", "/reserve", {},
     {"request_id": "R-1", "order_id": "O-101", "quantity": 5}, 401, "UNKNOWN_USER"),
    ("unknown user", "/reserve", {"X-User": "mallory"},
     {"request_id": "R-1", "order_id": "O-101", "quantity": 5}, 401, "UNKNOWN_USER"),
    ("sales dispatches", "/dispatch", SALES,
     {"request_id": "D-1", "order_id": "O-100", "quantity": 5}, 403, "FORBIDDEN"),
    ("warehouse reserves", "/reserve", WAREHOUSE,
     {"request_id": "R-1", "order_id": "O-101", "quantity": 5}, 403, "FORBIDDEN"),
    ("warehouse cancels", "/cancel", WAREHOUSE,
     {"request_id": "C-1", "order_id": "O-100"}, 403, "FORBIDDEN"),
    ("unknown order", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-999", "quantity": 5}, 404, "ORDER_NOT_FOUND"),
    ("more than open quantity", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-102", "quantity": 26}, 409, "EXCEEDS_OPEN_QUANTITY"),
    ("dispatch more than reserved", "/dispatch", WAREHOUSE,
     {"request_id": "D-1", "order_id": "O-100", "quantity": 31}, 409, "EXCEEDS_RESERVED"),
    ("cancel more than undispatched", "/cancel", SALES,
     {"request_id": "C-1", "order_id": "O-100", "quantity": 31}, 409, "EXCEEDS_UNDISPATCHED"),
    ("zero quantity", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-101", "quantity": 0}, 422, "VALIDATION_ERROR"),
    ("quantity as text", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-101", "quantity": "5"}, 422, "VALIDATION_ERROR"),
    ("fractional quantity", "/dispatch", WAREHOUSE,
     {"request_id": "D-1", "order_id": "O-100", "quantity": 2.5}, 422, "VALIDATION_ERROR"),
    ("boolean quantity", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-101", "quantity": True}, 422, "VALIDATION_ERROR"),
    ("missing quantity", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-101"}, 422, "VALIDATION_ERROR"),
    ("unknown field", "/reserve", SALES,
     {"request_id": "R-1", "order_id": "O-101", "qty": 5}, 422, "VALIDATION_ERROR"),
    ("blank request ID", "/reserve", SALES,
     {"request_id": "  ", "order_id": "O-101", "quantity": 5}, 422, "VALIDATION_ERROR"),
]


@pytest.mark.parametrize("name,path,headers,body,status,code", ERRORS, ids=[e[0] for e in ERRORS])
def test_errors(client, name, path, headers, body, status, code):
    before = state(client)
    r = client.post(path, headers=headers, json=body)
    assert r.status_code == status
    err = r.json()["error"]
    assert err["code"] == code and err["message"]
    assert state(client) == before


def test_not_enough_available_is_409(client):
    client.post("/reserve", headers=SALES,
                json={"request_id": "R-01", "order_id": "O-101", "quantity": 50})
    before = state(client)
    r = client.post("/reserve", headers=SALES,
                    json={"request_id": "R-02", "order_id": "O-102", "quantity": 25})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_AVAILABLE"
    assert r.json()["error"]["details"] == {"requested": 25, "available": 10}
    assert state(client) == before


def test_request_id_reuse_with_different_details_is_409(client):
    client.post("/reserve", headers=SALES,
                json={"request_id": "R-01", "order_id": "O-101", "quantity": 10})
    before = state(client)
    r = client.post("/reserve", headers=SALES,
                    json={"request_id": "R-01", "order_id": "O-101", "quantity": 11})
    assert r.status_code == 409 and r.json()["error"]["code"] == "REQUEST_ID_CONFLICT"
    assert state(client) == before


def test_validation_error_names_the_field(client):
    r = client.post("/reserve", headers=SALES,
                    json={"request_id": "R-1", "order_id": "O-101", "quantity": "5"})
    assert [e["field"] for e in r.json()["error"]["details"]["errors"]] == ["quantity"]


def test_reset_restores_starting_position(client):
    client.post("/reserve", headers=SALES,
                json={"request_id": "R-01", "order_id": "O-101", "quantity": 50})
    client.post("/dispatch", headers=WAREHOUSE,
                json={"request_id": "D-01", "order_id": "O-100", "quantity": 10})
    r = client.post("/reset")
    assert r.status_code == 200 and r.json()["status"] == "RESET"
    assert stock(client) == (100, 10, 30, 60)
    assert client.get("/audit").json() == []
    # Saved request IDs were cleared too, so R-01 is a fresh request again
    again = client.post("/reserve", headers=SALES,
                        json={"request_id": "R-01", "order_id": "O-101", "quantity": 50})
    assert again.json()["duplicate"] is False


def test_malformed_json_is_422(client):
    r = client.post("/reserve", headers={**SALES, "Content-Type": "application/json"},
                    content="{not json")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
