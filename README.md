# Stock Tool: reserve boxes, ship them, never promise a box twice

A small program that keeps count of cardboard boxes in one warehouse and makes sure **the same box is never promised to two customers**.

- **Product:** M-01, a 300 × 200 × 150 mm cardboard box
- **Warehouse:** W-01
- **Users:** Sales and Warehouse

> First time setting it up? Follow [docs/Setup_Instructions.pdf](docs/Setup_Instructions.pdf). It walks you through every step on your own computer, with what you should see after each command.
>
> Also in `docs/`: the [architecture diagram](docs/architecture.png), the [write-up](docs/WRITEUP.md) and the [six-event results](docs/trace.md).

---

## What the tool does, in one minute

Think of a shop's storeroom with **100 boxes**:

| Number | What it means | At the start |
|---|---|---|
| **On-hand** | Every box physically in the room | 100 |
| **Quality hold** | Damaged boxes. Nobody can sell them | 10 |
| **Reserved** | Boxes already promised to a customer order | 30 (for order O-100) |
| **Available** | Free boxes that can still be promised | **60** |

**The one rule:** Available = On-hand − Quality hold − Reserved, so 100 − 10 − 30 = 60.

Two kinds of staff use it:

| Who | Can do | Everyday picture |
|---|---|---|
| **Sales** (`sales1`) | **Reserve:** promise free boxes to an order | Put a "kept for this customer" note on boxes |
| | **Cancel:** drop the part of an order not shipped yet | Take the notes off, so the boxes are free again |
| **Warehouse** (`warehouse1`) | **Dispatch:** ship promised boxes | Load the boxes onto the truck |

Each person can only do their own job. The program checks this every time, not just on the screen.

---

## Start it (Windows, about 5 minutes)

You need **Python 3.11 or newer** ([python.org](https://www.python.org/downloads/)). When installing it, tick **"Add Python to PATH"**. Nothing else is needed: no paid service and no separate database to install.

Open a terminal (for example VS Code → Terminal → New Terminal) and type these lines one at a time:

```bash
# 1. Get the project
git clone https://github.com/meet-palan/Stock_info_Software.git
cd Stock_info_Software

# 2. Create a private Python space for this project and switch it on
python -m venv .venv
.venv\Scripts\activate
# (on Mac or Linux:  source .venv/bin/activate)

# 3. Install the exact versions the project uses
pip install -r requirements.txt

# 4. Fill the storeroom with the starting stock
python -m app.seed

# 5. Start the program
uvicorn app.api:app --reload
```

Then open **http://127.0.0.1:8000** in your web browser.

To stop the program, press **Ctrl + C** in the terminal.

### Everyday commands

| I want to... | Type this |
|---|---|
| Start the program | `uvicorn app.api:app --reload` |
| Put everything back to the starting stock | Click **Reset demo** on the page (click twice to confirm), or type `python -m app.seed` and refresh |
| Run all the automatic checks | `pytest` |
| Print the six-event results table | `python -m app.scenario` |
| See and try every action without the page | Open http://127.0.0.1:8000/docs |

---

## Demo users

There are no passwords. Pick the user from the **"Acting as"** box at the top right of the page.

| User name | Job | Allowed to |
|---|---|---|
| `sales1` | Sales | Reserve, Cancel |
| `warehouse1` | Warehouse | Dispatch |

Every button is shown to everyone on purpose. If you click something your job doesn't allow, the program refuses it and explains why. That shows the check really happens on the server.

---

## Using the page

1. **Pick a user** at the top right. Next to it, **Reset demo** puts everything back to the starting stock; click it twice to confirm.
2. **Look at the four coloured boxes:** on-hand, quality hold, reserved and available.
3. **Look at the Orders table:** each order has a coloured bar for shipped, promised, cancelled and still waiting.
4. **Fill in one of the three forms** (Reserve, Dispatch, Cancel):
   - **Request ID:** a receipt number you choose, for example `R-01`. Each new action needs a new one.
   - **Order:** which customer order.
   - **Quantity:** how many boxes. For Cancel, leave it empty to cancel everything not yet shipped.
   - **Allow partial** (Reserve only): if not enough boxes are free, promise what there is and keep the rest waiting.
5. **Read the answer in "Last response":**
   - 🟩 **Green:** done.
   - 🟨 **Amber:** duplicate. This receipt number was already used, so the first answer is shown again and nothing changes.
   - 🟥 **Red:** refused, with the reason. Nothing changes.
6. **Check the Audit log** at the bottom. It gets one line per successful action: who, receipt number, order, action, boxes and time.

**"Send the last request again"** repeats your last action with the same receipt number. Use it to see that a repeated click never ships twice.

---

## The six events from the assignment

Run these in order, starting from fresh stock (click **Reset demo**, or run `python -m app.seed`):

| # | Who | Form | Request ID | Order | Qty | What happens | On-hand | Held | Reserved | Available |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | sales1 | Reserve | R-01 | O-101 | 50 | Accepted | 100 | 10 | 80 | 10 |
| 2 | sales1 | Reserve, **Allow partial** ticked | R-02 | O-102 | 25 | Only 10 free: 10 reserved, **15 left waiting** | 100 | 10 | 90 | 0 |
| 3 | warehouse1 | Dispatch | D-01 | O-101 | 20 | 20 boxes shipped | 80 | 10 | 70 | 0 |
| 4 | warehouse1 | Press **Send the last request again** | D-01 | O-101 | 20 | **Duplicate:** first answer shown, nothing changes | 80 | 10 | 70 | 0 |
| 5 | sales1 | Cancel (quantity empty) | C-01 | O-101 | all | 30 unshipped boxes cancelled and freed | 80 | 10 | 40 | 30 |
| 6 | sales1 | Reserve, **Allow partial** ticked | R-03 | O-102 | 15 | The 15 waiting boxes now fit | 80 | 10 | 55 | 15 |

**At the end:**
- **O-100:** 30 reserved.
- **O-101:** 20 shipped, 30 cancelled.
- **O-102:** all 25 reserved.

The full results, with every order after every event, are in [docs/trace.md](docs/trace.md). That file is produced by the real program, and an automatic check fails if it ever stops matching.

---

## How the tricky parts are handled

| Problem | What could go wrong | How the tool prevents it |
|---|---|---|
| **Two people click at the same moment** | Both see 15 free, both promise 10, so 20 are promised but only 15 exist | The database is **locked before checking** (`BEGIN IMMEDIATE`), like one key to the storeroom. The second request waits, then sees only 5 left and is refused with `INSUFFICIENT_AVAILABLE`. Either order may win. |
| **The same click arrives twice** (screen froze, page retried) | 20 boxes shipped twice | Each receipt number is saved with a "fingerprint" of its details and the original answer. The same receipt with the same details returns the **original answer** marked `duplicate: true`, plus today's numbers shown separately. The same receipt with different details is refused (`REQUEST_ID_CONFLICT`). |
| **The wrong person acts** | Sales ships, or Warehouse promises | The program looks up the user's job in its own list and refuses with `FORBIDDEN`, even if someone skips the page. |
| **It crashes halfway through** | Order changed but no audit line, so the numbers disagree | **All or nothing:** every action is one database transaction. If any part fails, everything is undone. |
| **The computer is switched off** | Data lost | Everything is saved in the file `stock.db` and is still there after a restart. |
| **"Who changed this?"** | No record | An **audit log** line for every accepted change: who, receipt number, order, action, quantity, time. Refused and duplicate requests add nothing. |

### When the tool says no

Every refusal gives a short code, a plain message and the details. **Nothing in the storeroom changes.**

| Code | Means | HTTP code |
|---|---|---|
| `VALIDATION_ERROR` | The input doesn't make sense (quantity not a whole number above 0, blank receipt number, unknown field) | 422 |
| `UNKNOWN_USER` | No user given, or the user doesn't exist | 401 |
| `FORBIDDEN` | Your job doesn't allow this action | 403 |
| `ORDER_NOT_FOUND` | No such order | 404 |
| `INSUFFICIENT_AVAILABLE` | Not enough free boxes | 409 |
| `EXCEEDS_OPEN_QUANTITY` | Reserving more than the order still needs | 409 |
| `EXCEEDS_RESERVED` | Shipping more than is promised to that order | 409 |
| `EXCEEDS_UNDISPATCHED` | Cancelling more than is unshipped (shipped boxes can't be cancelled) | 409 |
| `NOTHING_TO_CANCEL` | The order is already fully shipped or cancelled | 409 |
| `REQUEST_ID_CONFLICT` | The receipt number was already used with different details | 409 |

---

## Automatic checks (tests)

Type `pytest`. All **168 checks** should pass in about 10–20 seconds. Each test builds its own temporary storeroom, so your real data is never touched.

| Test file | What it proves |
|---|---|
| `tests/test_scenario.py` | The six events give exactly the numbers above, every order is right after every event, the basic rules always hold, and `docs/trace.md` matches the program |
| `tests/test_concurrency.py` | 15 free with two requests of 10 at once: exactly one wins, every time (repeated 25 times). Bigger races never over-promise, and a repeated click at the same moment ships once |
| `tests/test_reliability.py` | Every required refusal (shipping too many, reserving beyond the order, cancelling shipped boxes, wrong person, receipt reused with new details) leaves **everything** unchanged. A crash halfway is fully undone, and data survives a restart |
| `tests/test_permissions.py` | Sales can't ship, Warehouse can't reserve or cancel, unknown users are refused |
| `tests/test_duplicate.py` | A repeated receipt returns the saved answer and changes nothing |
| `tests/test_api.py` | Everything above works the same through the web connection, with the right error codes |
| `tests/test_reserve.py`, `test_dispatch_cancel.py`, `test_read.py`, `test_seed.py`, `test_db.py` | The basics of each part |

---

## What is in the project

```
app/
  service.py      ← ALL the rules live here: permissions, checks, stock maths, duplicates, audit
  api.py          ← the web connection: receives requests from the page and passes them to service.py
  static/index.html ← the web page you see in the browser
  db.py           ← opens the database file
  schema.sql      ← the shape of the database tables
  seed.py         ← puts back the starting stock (python -m app.seed)
  scenario.py     ← runs the six events and prints the results table
tests/            ← the 168 automatic checks
docs/
  trace.md        ← the six-event results, made by the program
  WRITEUP.md      ← the ~1,000-word write-up: design, decisions, time spent, limits, AI use
  architecture.png ← the architecture diagram (shown below)
  Setup_Instructions.pdf ← step-by-step setup guide with screenshots
requirements.txt  ← exact versions of everything the project uses
```

### How the pieces connect

![How the stock tool is built](docs/architecture.png)

The same picture in text form:

```
  Web page (index.html)
        │  sends: who you are + what you want
        ▼
  Web connection (api.py)        checks the input is the right shape
        │
        ▼
  Rules (service.py)             permission → input → duplicate? → stock maths
        │                        → update order → audit line → save receipt
        │                        all inside ONE locked, all-or-nothing step
        ▼
  Database file (stock.db)       stock, orders, users, requests, audit_log
```

The page and the web connection contain **no rules**. That's why nobody can get round a check by skipping the page.

### The database tables

| Table | Holds | Main columns |
|---|---|---|
| `stock` | The single stock row for M-01 at W-01 | on_hand, held |
| `orders` | Each customer order | order_id, ordered, reserved, dispatched, cancelled |
| `users` | The demo staff | username, role (SALES or WAREHOUSE) |
| `requests` | Every accepted receipt number, used to spot duplicates | request_id, action, fingerprint, saved response, actor, time |
| `audit_log` | One line per accepted change | actor, request_id, order_id, action, quantity, time |

"Reserved" and "available" are **calculated** each time, not stored separately, so they can never drift out of step:
- Reserved = the sum of all orders' reserved boxes.
- Available = on-hand − held − reserved.
- Open (per order) = ordered − reserved − dispatched − cancelled.

---

## Web connection reference (API)

Every request is JSON. Actions need an `X-User` header with the user name.

| Method | Address | Who | Body |
|---|---|---|---|
| GET | `/stock` | anyone | – |
| GET | `/orders`, `/orders/{id}` | anyone | – |
| GET | `/audit` | anyone | – |
| GET | `/users` | anyone | – |
| POST | `/reset` | anyone (demo only) | – (back to the starting stock; clears orders' progress, receipts and the audit log) |
| POST | `/reserve` | Sales | `{"request_id": "R-01", "order_id": "O-101", "quantity": 50, "allow_partial": false}` |
| POST | `/dispatch` | Warehouse | `{"request_id": "D-01", "order_id": "O-101", "quantity": 20}` |
| POST | `/cancel` | Sales | `{"request_id": "C-01", "order_id": "O-101"}` (add `"quantity"` to cancel only part) |

**A successful answer** gives the result (status `ACCEPTED` or `PARTIAL`, quantities, `duplicate` true or false), plus the order and stock as they are **now**.

**A refusal** looks like this:
```json
{"error": {"code": "EXCEEDS_RESERVED", "message": "Requested 31 but only 30 is reserved on O-100.", "details": {"requested": 31, "reserved": 30}}}
```

Full interactive documentation: http://127.0.0.1:8000/docs (while the program is running).

---

## Why these tools

| Tool | Why |
|---|---|
| **Python** | Easy to read, almost like English, and free |
| **SQLite** | The database is a single file. Nothing to install, free, and it has real locking and all-or-nothing transactions, which is exactly what stops overselling |
| **FastAPI** | A small, popular way to build the web connection. It checks input types and writes the API documentation page automatically |
| **pytest** | The standard Python tool for automatic checks |
| **Plain HTML page** | No extra frameworks to learn, and it works in any browser |

## Known limits

- One product and one warehouse, as the assignment asks.
- Demo login only: you pick a user from a list, with no passwords. A real system would need proper sign-in.
- The **Reset demo** button lets anyone wipe the data back to the start. It is there for demonstrations and would be removed in a real system.
- SQLite lets one change happen at a time. That is perfect at this size; a big company would use a database server.
- No new stock arriving, no damage releases, no prices or invoices. These are outside the assignment.
