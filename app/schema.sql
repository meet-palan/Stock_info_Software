-- One row only: stock of M-01 at W-01
CREATE TABLE IF NOT EXISTS stock (
    id        INTEGER PRIMARY KEY CHECK (id = 1),
    product   TEXT    NOT NULL,
    warehouse TEXT    NOT NULL,
    on_hand   INTEGER NOT NULL CHECK (on_hand >= 0),
    held      INTEGER NOT NULL CHECK (held >= 0),
    CHECK (held <= on_hand)
);

-- Demo identities
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    role     TEXT NOT NULL CHECK (role IN ('SALES', 'WAREHOUSE'))
);

-- Order positions
CREATE TABLE IF NOT EXISTS orders (
    order_id   TEXT PRIMARY KEY,
    ordered    INTEGER NOT NULL CHECK (ordered > 0),
    reserved   INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    dispatched INTEGER NOT NULL DEFAULT 0 CHECK (dispatched >= 0),
    cancelled  INTEGER NOT NULL DEFAULT 0 CHECK (cancelled >= 0),
    CHECK (reserved + dispatched + cancelled <= ordered)
);

-- Duplicate detection: one row per accepted request ID
CREATE TABLE IF NOT EXISTS requests (
    request_id  TEXT PRIMARY KEY,
    action      TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response    TEXT NOT NULL,
    actor       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- Accepted changes only
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor      TEXT NOT NULL,
    request_id TEXT NOT NULL,
    order_id   TEXT NOT NULL,
    action     TEXT NOT NULL,
    quantity   INTEGER NOT NULL,
    created_at TEXT NOT NULL
);