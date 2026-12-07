# Testing

## Unit tests (domain engine, no HTTP)

```bash
cd backend
.venv/bin/python manage.py test traffic
```

4 tests, all passing: no conflicting greens for any phase, the full
GREEN → YELLOW (5 s) → ALL_RED (2 s) → GREEN sequence, starvation bonus
in the scoring formula, and queue size beating an empty axis.

## Smoke test (live API, 19 checks)

```bash
# Backend must be running on http://127.0.0.1:8000 first:
cd backend && .venv/bin/python manage.py runserver 127.0.0.1:8000

# Then, from the project root:
python3 scripts/smoke_test.py
# → "19 passed, 0 failed" (exit code 0)
```

What it checks: health, Junction A seeded, telemetry arrival, duplicate
`event_id` (not double-counted), out-of-order sequence (accepted, flagged),
malformed payload (400), clear on an empty queue (stays 0), manual override,
emergency preempting manual, return to automatic, controller NACK →
DEGRADED, OFFLINE, delayed ACK over 5000 ms → timeout, ACK restoring
ONLINE, emergency vehicle arrival triggering preemption, dynamic creation
of Junction B, and history filtering by event type.

## Frontend build

```bash
cd frontend
npm install
npm run build    # must complete with no errors
npm run dev      # then open http://localhost:5173
```

The console was verified against the live backend (preview server on
:4173 served the built bundle, API on :8000 answered correctly).

## Bugs found and fixed during testing

1. **Non-reentrant lock deadlock.** `get_lock()` created a plain
   `threading.Lock()` while the code (and comments) assumed an `RLock`.
   Telemetry ingestion calls the command path while already holding the
   lock (emergency preemption), so the server froze permanently on the
   first emergency vehicle. Fixed by creating an `RLock`. Reproduced
   in-process with faulthandler before fixing.
2. **Lock-order deadlock with the background ticker.** The ticker took
   the per-junction lock while a request thread held a DB transaction
   and vice versa; SQLite's single-writer lock never cleared. Fixed by
   taking the lock before opening any transaction, running seed/recovery
   once per process instead of on every tick, removing
   `select_for_update()` (SQLite implements it with `BEGIN IMMEDIATE`),
   and leaving the ticker disabled — phases advance on read requests.
