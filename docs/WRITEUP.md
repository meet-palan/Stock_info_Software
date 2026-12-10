# Write-up: stock reservation and dispatch

## What I built

A small tool for one product (M-01) in one warehouse (W-01). Sales reserves and cancels stock for orders; Warehouse dispatches it. No box is ever reserved twice, every accepted change is audited, and every refusal gives a reason. Setup and the API reference are in the [README](../README.md); the six-event trace is in [trace.md](trace.md).

## Stack and why

| Part | Choice | Reason |
|---|---|---|
| Language | Python 3.11+ | Readable, free, quick to test |
| Storage | SQLite | One local file, no server, real transactions and write locks |
| API | FastAPI + Uvicorn | Strict input checking, automatic docs at `/docs` |
| Interface | One plain HTML page | Works in any browser, no build step |
| Tests | pytest + httpx | Test both the service and the HTTP API |

SQLite was the deciding factor: the hard part is correctness under competing requests, which needs real transactions, and SQLite provides them with zero setup.

## Design in one picture

The full diagram is [architecture.png](architecture.png). In short:

```
Web page  →  API (api.py)  →  Service (service.py)  →  SQLite (stock.db)
             input shape        all rules, inside        stock, orders, users,
             HTTP codes         one transaction          requests, audit_log
```

The page and API hold no business rules, so calling the API directly cannot bypass a check.

## Schema and derived values

| Table | Purpose |
|---|---|
| `stock` | One row: `on_hand`, `held` |
| `orders` | `ordered`, `reserved`, `dispatched`, `cancelled` |
| `users` | Demo users with role `SALES` or `WAREHOUSE` |
| `requests` | Accepted request IDs, fingerprints and saved responses |
| `audit_log` | Each accepted change: actor, request ID, order, action, quantity, time |

Reserved and available are **calculated, never stored**: reserved is the sum of `orders.reserved`, available is `on_hand − held − reserved`, and an order's open quantity is `ordered − reserved − dispatched − cancelled`. They therefore cannot drift. Database `CHECK` constraints are a second safety net.

An accepted action returns `ACCEPTED`, or `PARTIAL` when a partial reservation got less than requested. A repeat carries `duplicate: true`.

## How updates are atomic

Each action (order update, audit row, saved request) runs in one SQLite transaction. The `transaction()` helper commits only if every step succeeds; any exception, refusal or crash, triggers `ROLLBACK`. A test forces a crash at the last step and confirms nothing changed.

## How competing requests are prevented from overselling

The danger: two requests both check availability before either saves. With 15 available, both see 15, both reserve 10, and 20 are promised against 15 owned.

The fix is to take the write lock **before** reading availability. Each transaction starts with `BEGIN IMMEDIATE`, which grabs SQLite's write lock at once. A competing request waits (10-second busy timeout), then reads the updated figure, so check and update become one step.

**The concurrency case.** 15 available, two orders each request 10, partial disabled. Either may win, but exactly one is accepted: reserved 10, available 5, one audit row. The other gets HTTP 409:

```json
{"error": {"code": "INSUFFICIENT_AVAILABLE",
           "message": "Requested 10 but only 5 is available.",
           "details": {"requested": 10, "available": 5}}}
```

The test releases both requests together on separate threads, 25 times. Replacing `BEGIN IMMEDIATE` with plain `BEGIN` makes it fail, so it genuinely detects the race.

## How duplicates are identified

Each action carries a client-chosen request ID such as `D-01`. Inside the transaction the service looks it up in `requests`:

- **Not found:** process normally; on success, save the ID, a fingerprint of (action, order, quantity, partial flag) and the response.
- **Same fingerprint:** a retry. Return the saved result with `duplicate: true`; nothing changes and no audit row is added.
- **Different fingerprint:** reject with `REQUEST_ID_CONFLICT`.

Only accepted actions save their ID, so a refused request can be corrected and resent. A replay shows the original result, but the order and stock figures are read fresh, since they may have moved. Because the check runs inside the lock, two simultaneous copies of D-01 dispatch once (tested).

## Permissions and validation

Permission is checked first, using the role stored in `users`, not anything the client claims. The API rejects wrong types and unknown fields; the service rejects quantities that are not whole numbers above zero.

| Code | HTTP | Meaning |
|---|---|---|
| `VALIDATION_ERROR` | 422 | Bad or missing input |
| `UNKNOWN_USER` | 401 | Missing or unknown user |
| `FORBIDDEN` | 403 | Role not allowed |
| `ORDER_NOT_FOUND` | 404 | No such order |
| `INSUFFICIENT_AVAILABLE` | 409 | Not enough available stock |
| `EXCEEDS_OPEN_QUANTITY` | 409 | More than the order still needs |
| `EXCEEDS_RESERVED` | 409 | Dispatch more than reserved |
| `EXCEEDS_UNDISPATCHED` | 409 | Cancel more than undispatched |
| `NOTHING_TO_CANCEL` | 409 | Nothing left to cancel |
| `REQUEST_ID_CONFLICT` | 409 | Same ID, different details |

## Decisions within the supplied rules

- **Partial reservation** grants `min(requested, available)`. A request above the open quantity is refused, not trimmed, and a partial request never reserves 0.
- **Cancel** removes unreserved quantity first, then releases reservation. Dispatched units can never be cancelled.
- **The audit log records accepted changes only**, so it always reconciles with the balances.

## Verification

168 automated tests pass. The scenario test checks every balance and order after each event, plus invariants, and fails if `docs/trace.md` stops matching the code. Every required refusal compares full before-and-after snapshots. Restart is tested by reopening the database file. Claude Code also ran the six events in a real browser and matched every figure.

## Actual time spent

About **3 h 50 min**, within the 4–6 hours suggested. Times come from git commit timestamps; two periods were not timed and are estimates.

| Phase | Time |
|---|---|
| Understanding the brief and planning | ~30 min (estimate) |
| Steps 1–6: setup, schema, seed, reserve, dispatch, cancel | 44 min |
| Steps 7–8: duplicates and permissions | ~30 min (estimate) |
| Steps 9–10: trace, concurrency and reliability tests | 11 min |
| Step 11: API, web page, API tests | 72 min |
| Step 12: README, diagrams, write-up | 44 min |

## Limitations

- One product, one warehouse, no stock receipts or hold releases, as scoped.
- Demo authentication only: the `X-User` header names a user, with no passwords.
- SQLite allows one writer at a time; high volume would need PostgreSQL.
- Request IDs are never purged; a real system would expire them.

## AI contributions and how I verified them

**How I used AI.** I used AI as a coding assistant, not as a replacement for understanding the problem. A claude.ai chat helped me break the brief into 12 steps, discussed design options such as locking before checking, and drafted code for Steps 2–8. Claude Code completed Step 8 and drafted Steps 9–11 (trace, tests, API and page), plus first drafts of the README, diagrams and this write-up. Each piece went in only after I had run it, checked it against the brief and asked for changes where it was wrong or unclear.

**What I decided and did myself.**
- **Scope.** I built in 12 small steps, so every change was small enough to understand before moving on.
- **The stack.** I asked whether a different stack would suit me better, compared the options, and kept Python with SQLite because I can explain every part of it.
- **The product.** I decided the tool needed a real web page, not only a command line, and asked for the colourful layout and the Reset demo button so the six events can be shown live.

**How I verified it.**
- I ran `pytest` after every step and committed only when it passed (now 168 tests).
- When Step 5 failed with an import error, and Step 7 with 8 failing tests, I read the errors and found the causes: a wrongly replaced file, and missing Step 7 code. I fixed them and re-ran.
