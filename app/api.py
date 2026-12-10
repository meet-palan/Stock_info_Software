"""HTTP layer (Step 11).

A thin wrapper around app/service.py: it parses requests, opens one database
connection per request, calls the service and turns ServiceError into an HTTP
error. Every business rule, including permissions, lives in the service layer,
so the API and the HTML page cannot bypass it.

Run:  uvicorn app.api:app --reload      then open http://127.0.0.1:8000
Database file: STOCK_DB environment variable, default stock.db.
"""
import os
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr

from app import service
from app.db import DEFAULT_DB, create_tables, get_connection
from app.seed import reset
from app.service import ServiceError

PAGE = Path(__file__).parent / "static" / "index.html"

# Error code -> HTTP status
STATUS_FOR = {
    "VALIDATION_ERROR": 422,
    "UNKNOWN_USER": 401,
    "FORBIDDEN": 403,
    "ORDER_NOT_FOUND": 404,
    "REQUEST_ID_CONFLICT": 409,
    "INSUFFICIENT_AVAILABLE": 409,
    "EXCEEDS_OPEN_QUANTITY": 409,
    "EXCEEDS_RESERVED": 409,
    "EXCEEDS_UNDISPATCHED": 409,
    "NOTHING_TO_CANCEL": 409,
}


# ---------- Request bodies ----------
# Strict types: "5", 5.0 and true are rejected as quantities rather than
# silently converted. Unknown fields (e.g. a typo "qty") are rejected too.

class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReserveBody(_Body):
    request_id: StrictStr
    order_id: StrictStr
    quantity: StrictInt
    allow_partial: StrictBool = False


class DispatchBody(_Body):
    request_id: StrictStr
    order_id: StrictStr
    quantity: StrictInt


class CancelBody(_Body):
    request_id: StrictStr
    order_id: StrictStr
    quantity: StrictInt | None = None   # omitted = cancel everything undispatched


def error_body(code: str, message: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def create_app(db_path: str | None = None) -> FastAPI:
    db_path = db_path or os.environ.get("STOCK_DB", DEFAULT_DB)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Create tables if needed; seed only a brand-new, empty database.
        conn = get_connection(db_path)
        try:
            create_tables(conn)
            empty = conn.execute("SELECT COUNT(*) AS c FROM stock").fetchone()["c"] == 0
        finally:
            conn.close()
        if empty:
            reset(db_path)
        yield

    api = FastAPI(title="Stock reservation tool (M-01 @ W-01)", lifespan=lifespan)

    @contextmanager
    def db():
        """One connection per request, opened and closed in the thread that
        handles the request (SQLite connections must stay on one thread)."""
        conn = get_connection(db_path)
        try:
            yield conn
        finally:
            conn.close()

    # ---------- Error handling ----------

    @api.exception_handler(ServiceError)
    async def on_service_error(_request: Request, exc: ServiceError):
        return JSONResponse(
            status_code=STATUS_FOR.get(exc.code, 400),
            content=error_body(exc.code, exc.message, exc.details),
        )

    @api.exception_handler(RequestValidationError)
    async def on_validation_error(_request: Request, exc: RequestValidationError):
        problems = [
            {"field": ".".join(str(p) for p in e["loc"] if p != "body"), "problem": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_body("VALIDATION_ERROR", "The request body is invalid.",
                               {"errors": problems}),
        )

    # ---------- Page ----------

    @api.get("/", include_in_schema=False)
    def page():
        return FileResponse(PAGE)

    # ---------- Demo reset ----------
    # Same as `python -m app.seed`: wipes orders, requests and the audit log and
    # loads the starting position. A demo convenience, not a business action, so
    # it is not audited (the audit log itself is cleared).

    @api.post("/reset")
    def reset_demo():
        reset(db_path)
        with db() as conn:
            return {"status": "RESET", "stock": service.get_stock(conn),
                    "orders": service.get_orders(conn)}

    # ---------- Reads ----------

    @api.get("/users")
    def users():
        with db() as conn:
            return service.get_users(conn)

    @api.get("/stock")
    def stock():
        with db() as conn:
            return service.get_stock(conn)

    @api.get("/orders")
    def orders():
        with db() as conn:
            return service.get_orders(conn)

    @api.get("/orders/{order_id}")
    def order(order_id: str):
        with db() as conn:
            found = service.get_order(conn, order_id)
            if found is None:
                raise ServiceError("ORDER_NOT_FOUND", f"Order {order_id} does not exist.",
                                   {"order_id": order_id})
            return found

    @api.get("/audit")
    def audit():
        with db() as conn:
            return service.get_audit(conn)

    # ---------- Actions ----------
    # The acting user comes from the X-User header and is looked up in the
    # users table by the service; the role is never taken from the caller.

    @api.post("/reserve")
    def reserve(body: ReserveBody, x_user: str | None = Header(default=None)):
        with db() as conn:
            return service.reserve(conn, x_user, body.request_id, body.order_id,
                                   body.quantity, body.allow_partial)

    @api.post("/dispatch")
    def dispatch(body: DispatchBody, x_user: str | None = Header(default=None)):
        with db() as conn:
            return service.dispatch(conn, x_user, body.request_id, body.order_id, body.quantity)

    @api.post("/cancel")
    def cancel(body: CancelBody, x_user: str | None = Header(default=None)):
        with db() as conn:
            return service.cancel(conn, x_user, body.request_id, body.order_id, body.quantity)

    return api


app = create_app()
