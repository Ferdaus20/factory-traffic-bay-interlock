# Factory Floor Traffic & Bay Interlock System

CSI Smart Tech — Full-Stack Developer Intern Technical Assessment
(Junction A, with Junctions B–D supported dynamically)

A full-stack operator console for factory junctions: a Django + Django REST
Framework backend with a framework-agnostic domain engine, SQLite
persistence, and a React (Vite) frontend that polls the API every 2 seconds.

**Author:** Md Ferdaus Sardar — B.Sc. in CSE (7th Semester), Sylhet
Engineering College (SUST), CGPA 3.35 · GitHub: https://github.com/Ferdaus20

## Quick start

```bash
# Backend (port 8000) — needs Python 3.11+
cd backend
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver 127.0.0.1:8000

# Frontend (port 5173) — needs Node 20+
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The backend seeds **Junction A** on the first
request. No PostgreSQL/MySQL server is needed (SQLite by default — see
section 4 for why, and how to swap it).

## Live Demo (deployment)

**There is no live demo URL yet — the form's Live Demo field is blank
until one is deployed, and no URL has been invented.**

To deploy one yourself, follow [DEPLOY.md](DEPLOY.md): backend on
Render (free tier, `render.yaml` + gunicorn in this repo) and frontend
on Vercel (`frontend/vercel.json`), with `VITE_API_URL` set in Vercel
to the Render backend URL + `/api`. The backend already allows any
`https://*.vercel.app` origin, so you do not need the Vercel URL in
advance.

Two things to know before you share the link: Render's free tier
sleeps after ~15 minutes idle, so the first visit takes about 50
seconds to wake up; and SQLite on Render free tier is ephemeral —
data (extra junctions, queues, audit history) resets on redeploy or
restart, and Junction A is re-seeded on startup. That is expected for
this demo, not a bug. See DEPLOY.md for the full notes.

Verify it works: `python3 scripts/smoke_test.py` (backend must be running).
It runs 19 checks — telemetry dedup, out-of-order sequences, malformed
payloads, queue floor at 0, manual/emergency arbitration, controller
ACK/NACK/OFFLINE/delayed ACK, dynamic junction creation, history filtering.
See [TESTING.md](TESTING.md).

## API at a glance

Base: `http://127.0.0.1:8000/api` — full reference in [API.md](API.md) and in
`postman/CSI_Factory_Traffic_Bay_Interlock.postman_collection.json`.

| Method & path | Purpose |
|---|---|
| `GET /health` | Liveness check |
| `GET /junctions/` · `POST /junctions` | List / create a junction dynamically (not hardcoded to Junction A) |
| `GET /junctions/:id/` | State: mode, phase, desired vs actual signals, queues, scores, controller status |
| `POST /junctions/:id/commands` | Intents only: `MANUAL_GREEN_REQUEST`, `RETURN_TO_AUTOMATIC`, `EMERGENCY_PREEMPT` |
| `POST /telemetry/events` | Idempotent vehicle events (`VEHICLE_ARRIVED` / `VEHICLE_CLEARED`) |
| `POST /junctions/:id/vehicles` | Convenience arrive/clear helper (server generates `event_id`) |
| `POST /controller/ack` | Simulate controller `ACK` / `NACK` / `OFFLINE` / delayed ACK |
| `GET /junctions/:id/history?event_type=&direction=&mode=` | Filterable, append-only audit log |

---

## 1. Architecture & Concurrency Strategy

**Layers (separated on purpose):**

```
React console (frontend/src) ──poll 2s──▶ REST API (traffic/views.py, thin)
                                              │
                                   Service layer (traffic/services.py)
                                              │  intents only, never raw states
                    ┌──────────────────────────┴──────────────────────────┐
            Domain engine (backend/core/engine.py)              Persistence (traffic/models.py)
            pure Python, no Django imports:                     Junction / AuditLog /
            phases, signals, scoring, transitions             TelemetryEvent in SQLite
```

- **Transport layer:** REST (JSON). MQTT is *not* implemented (see section 5).
- **Domain engine:** `backend/core/engine.py` is framework-agnostic — the
  state machine, signal derivation, and scoring run with no HTTP and no
  database, and are covered by unit tests (`python manage.py test traffic`).
- **Persistence layer:** Django models in SQLite. Junction mode, queues,
  desired/actual signals, and the audit log survive restarts.
- **Controller adapter:** simulated through `POST /api/controller/ack` —
  there is no real PLC hardware in this submission (see section 5).

**Concurrency — how races are prevented:**

1. **Per-junction re-entrant lock.** Every state change goes through one
   `threading.RLock` per junction id (`services.get_lock`). All events for
   the same junction serialize; different junctions proceed in parallel.
   It must be an `RLock`, not a `Lock`: telemetry ingestion legitimately
   calls the command path (emergency preemption) while already holding the
   lock, and a plain `Lock` deadlocked the server permanently on exactly
   that path during testing.
2. **Lock ordering (learned the hard way).** The lock is always taken
   *before* any DB transaction opens. An earlier version opened a
   transaction (and wrote a recovery row) before taking the lock, while the
   ticker held the lock and waited on the database — a classic lock-order
   deadlock that froze the server. The order is now: resolve junction
   (read-only) → take lock → open transaction → work → commit.
3. **DB transaction per change.** Each command/telemetry write runs inside
   one `transaction.atomic()` block, so a state change and its audit-log
   row commit together or not at all.
4. **No `select_for_update()`.** Deliberately removed: on SQLite, Django
   implements it with `BEGIN IMMEDIATE`, which takes a write lock even for
   reads and deadlocked against the ticker during testing. The in-memory
   per-junction lock is the row lock here. On PostgreSQL/MySQL, re-adding
   `select_for_update()` inside the lock is a one-line change.
5. **No background ticker.** The 1-second ticker thread
   (`traffic/ticker.py`) is present but intentionally *not started* (see
   `traffic/apps.py`). It caused the same SQLite write-lock deadlock.
   The state machine does not need it: every junction read calls
   `tick_all()`, and the frontend polls every 2 seconds, so phases advance
   on every poll. Re-enable it only on PostgreSQL/MySQL.
6. **SQLite in WAL mode** (`PRAGMA journal_mode=WAL`, plus a 30 s busy
   timeout) so readers do not block the single writer.

---

## 2. Scheduling & State Machine

**Phases and the mandatory clearance sequence:**

```
NS_GREEN ──(switch requested)──▶ NS_YELLOW (5 s) ──▶ ALL_RED (2 s) ──▶ EW_GREEN
EW_GREEN ──(switch requested)──▶ EW_YELLOW (5 s) ──▶ ALL_RED (2 s) ──▶ NS_GREEN
```

- **No conflicting greens:** `signals_for_phase()` only ever produces whole
  axes, and `validate_signals()` raises if NORTH+SOUTH and EAST+WEST were
  ever GREEN together. Verified by unit test.
- **No direct state writes:** clients submit intents only
  (`MANUAL_GREEN_REQUEST`, `RETURN_TO_AUTOMATIC`, `EMERGENCY_PREEMPT`,
  telemetry events). Desired signals are always *derived* from the phase
  by the engine — the API has no endpoint that sets a signal.
- **Desired vs actual:** `desired_signals` change when the phase changes;
  `actual_signals` change only when the (simulated) controller ACKs.
  If they diverge while the controller is not ONLINE, the junction enters
  `DEGRADED` (fail-safe: it holds its last actual signals). An ACK that
  makes them match again restores `AUTOMATIC`.
- **Timers never block:** there is no `sleep()` in any HTTP handler.
  Timers are timestamps (`phase_due_at`); `tick()` only moves a phase
  forward when its due time has passed.

**Scheduling formula** (per axis, evaluated when a GREEN phase ends):

```
score = queue_size * 2 + priority_weight + wait_time_seconds / 10 + starvation_bonus
```

- `queue_size`: vehicles queued on that axis (both directions).
- `priority_weight`: highest vehicle-priority weight queued on the axis —
  EMERGENCY 10, TRUCK 6, FORKLIFT 4, EMPLOYEE_VEHICLE 1.
- `wait_time_seconds`: longest current wait on the axis, from when the
  first vehicle in that direction arrived.
- `starvation_bonus`: +5 if any vehicle on the axis has waited more than
  60 seconds.

The axis with the higher score goes GREEN next; ties hold the current axis.
Scores are returned by `GET /api/junctions/:id/` so the console can show
why a switch happened.

**Emergency preemption & manual override (arbitration policy):**

- **Emergency:** an `EMERGENCY` vehicle arrival (telemetry) or an
  `EMERGENCY_PREEMPT` command immediately starts the safe
  YELLOW → ALL_RED → GREEN sequence for the emergency direction.
- **Manual override:** `MANUAL_GREEN_REQUEST` holds one direction GREEN
  for up to **120 seconds**, then automatically returns to `AUTOMATIC`
  (`MANUAL_EXPIRED` is logged).
- **Conflicting operator commands:** the last valid command wins, and the
  overridden command is written to the audit log.
- **Emergency during MANUAL:** emergency wins. The manual direction is
  suspended (stored as `suspended_manual_direction`) and logged
  (`MANUAL_SUSPENDED`). `RETURN_TO_AUTOMATIC` clears the emergency and
  resumes `AUTOMATIC` — the manual override is *not* restored.
- **Manual during EMERGENCY:** rejected with HTTP 400 — return to
  AUTOMATIC first.

**Telemetry ingestion:**

- `POST /api/telemetry/events` accepts `VEHICLE_ARRIVED` /
  `VEHICLE_CLEARED` with `event_id`, `vehicle_id`, `vehicle_type`,
  `sequence_no`, `timestamp`, and optional `direction` (default `NORTH`)
  and `junction_id`/`junction` (default: Junction A).
- **Malformed payloads** (missing/invalid fields, bad vehicle type or
  direction) are rejected with HTTP 400 and change nothing.
- **Idempotency:** `event_id` is unique. A re-sent event returns HTTP 200
  with `duplicate: true` and is *not* counted again.
- **Out-of-order sequences:** accepted safely and flagged
  (`out_of_order: true`); `last_sequence_no` only ever moves forward.
- **Queues never go below 0:** a CLEAR on an empty queue is ignored and
  logged as `QUEUE_UNDERFLOW_BLOCKED`.

---

## 3. Crash Recovery Protocol

What is persisted (SQLite, `traffic/models.py`): junction mode, phase,
desired/actual signals, per-direction queues, wait-start times, priority
weights, pending axis, manual/emergency state, controller status, the full
append-only audit log, and every ingested telemetry `event_id` (so a
restart cannot double-count a re-sent event).

**On startup** (`services.ensure_seed_junction`, run once per process on
the first request):

1. If Junction A does not exist, it is seeded in `AUTOMATIC` / `NS_GREEN`.
2. If it exists **mid-transition** (YELLOW, ALL_RED, or a pending axis)
   after a kill, it is forced to `ALL_RED` — the safe state — with its
   pending axis remembered, then resumes `AUTOMATIC` after the 2-second
   clearance. A `RECOVERY` audit event is written.
3. Queues and mode are restored exactly as persisted; nothing is silently
   reset to zero.

**If killed mid-transition:** the worst case is a junction found in
YELLOW/ALL_RED on restart, which step 2 handles. A kill mid-*write* is
contained by the per-change transaction (section 1): the state change and
its audit row commit together, so the database is never left half-updated.
In-flight HTTP requests at kill time are lost (no request journal) — a
client that got no response should re-send its telemetry event, which is
safe because ingestion is idempotent by `event_id`.

**Known limit:** recovery runs once per process. If the process is killed
and restarted twice in a row without any request in between, the second
start sees the already-recovered `ALL_RED` state and resumes normally —
that is the intended behaviour, not a bug.

---

## 4. Assumptions / Questions / Requirement Issues

1. **SQLite instead of PostgreSQL/MySQL.** The spec allows SQLite, and it
   lets the project run anywhere with no database server. Trade-off: a
   single-writer lock, which is why the ticker was disabled and
   `select_for_update()` removed (section 1). Swap `DATABASES` in
   `backend/config/settings.py` for PostgreSQL/MySQL in production; no
   model code depends on SQLite.
2. **Telemetry has no `direction` or `junction` in the spec's field list.**
   The spec lists `event_id, vehicle_id, vehicle_type, sequence_no,
   timestamp` only — but scheduling needs a direction and a junction.
   Assumption: `direction` is an optional field (default `NORTH`) and
   `junction_id`/`junction` are optional (default: Junction A). If the
   intended design was one endpoint per junction, the payload would need
   those fields anyway.
3. **Telemetry has no `junction` in the URL** (`POST /api/telemetry/events`
   is junction-agnostic), so the junction is taken from the payload as
   above. The `POST /api/junctions/:id/vehicles` helper exists for
   per-junction arrival/clearance without a full telemetry envelope.
4. **Green time is fixed at 15 s** in AUTOMATIC mode; the spec fixes only
   YELLOW (5 s) and ALL_RED (2 s). A real deployment would tune green
   time per junction/time of day.
5. **Priority weight in scoring** uses the highest-priority vehicle queued
   on the axis. Queue entries do not store individual vehicle types after
   arrival (only counts), so when the last vehicle of an axis clears, the
   axis priority resets to 0. Storing a per-vehicle queue table would fix
   this properly (see section 5).
6. **Controller simulation is coarse:** ACK/NACK/OFFLINE are manual
   operator actions, not a real PLC protocol. A delayed ACK over 5000 ms
   counts as a timeout (`CONTROLLER_TIMEOUT`, DEGRADED). There is no
   automatic controller heartbeat.
7. **No authentication.** The API is an internal assessment demo; anyone
   with the URL can send commands. Production would need auth and
   per-operator permissions (especially for manual override).
8. **Manual override expiry is 120 s** (my choice — the spec requires an
   expiry policy but does not give a number).
9. **Deadline note:** the assessment form's stated deadline (7 Dec 2026,
   12:00 pm) had passed when this was submitted, but the form was still
   accepting submissions and the spec explicitly says partial submissions
   are fully accepted and evaluated.

---

## 5. Implementation Status & Next Steps

**Implemented and tested (19/19 smoke checks + 4/4 unit tests pass):**

- Framework-agnostic domain engine (`backend/core/`) with safety
  invariants, scoring, and the YELLOW → ALL_RED → GREEN sequence.
- Full REST API: junctions (list/create/detail), commands, idempotent
  telemetry, vehicle helper, controller ACK simulation, filterable audit
  history, health check. CORS enabled for the React dev server.
- Concurrency: per-junction re-entrant lock + one transaction per change;
  duplicate/out-of-order/malformed telemetry handling; queues floored at 0.
- Emergency preemption (including via telemetry arrival), manual override
  with 120 s expiry, arbitration policies as documented in section 2.
- Crash recovery: persisted state + `ALL_RED` recovery on restart +
  `RECOVERY` audit event.
- React Operator Console: live intersection (desired vs actual signals,
  queues, mode, controller status), polling every 2 s, control/simulation
  panel (arrivals, clearance, emergency, manual override, ACK/NACK/
  OFFLINE/delayed ACK), 1-click Concurrent Stress Test (truck + forklift +
  emergency + manual override fired together), filterable audit history,
  junction switching and creation, loading/disabled states, error banner
  when the backend is offline.
- Postman collection (`postman/`) and API docs (`API.md`).

**Partial / not implemented (honest list):**

- **MQTT:** not implemented. Transport is REST only.
- **WebSocket / SSE:** not implemented — the frontend polls every 2 s
  instead. This is sufficient for the demo and avoids a second server.
- **Background ticker:** implemented in `traffic/ticker.py` but disabled
  by default (section 1) — phases advance on read requests instead.
- **No real PLC hardware:** the controller is simulated, as the spec allows.
- **No live demo / deployed URL yet:** the app was tested locally only
  (backend on :8000, frontend on :5173). Deployment config for
  Render + Vercel is now in the repo (`render.yaml`, `frontend/vercel.json`,
  [DEPLOY.md](DEPLOY.md)), but no URL exists until someone runs those
  steps. The submission form's live-demo field is left blank rather
  than inventing a URL.
- **No per-vehicle queue table:** queues are counts per direction (see
  assumption 5). **No auth** (see assumption 7).

**What I would build next, in order:**

1. Per-vehicle queue records (vehicle id, type, arrival time per queue
   slot) so priority/scoring and clearance are exact, not count-based.
2. WebSocket push for signal changes (keeping polling as fallback).
3. MQTT transport alongside REST, using the same domain engine.
4. Re-enable the ticker + `select_for_update()` on PostgreSQL.
5. Authentication and an operator role for manual override.
6. Deploy backend + frontend using [DEPLOY.md](DEPLOY.md) (Render/Vercel)
   and fill in the live-demo URL — the config is done, the actual
   deploy is still to be run.

---

## 6. AI / Tool Usage

This assessment code was built with **Muse (Meta's AI assistant)**,
working from the task PDF (`Factory_Traffic_Bay_Interlock_Assessment.docx.pdf`).

- **What the AI did:** read the spec; scaffolded the Django + DRF project
  and the React + Vite frontend; wrote the pure-Python domain engine
  (state machine, scoring), the service layer (telemetry dedup, commands,
  controller simulation, crash recovery), the API views, the Operator
  Console UI, the Postman collection, and this README. It also ran the
  tests, found and fixed two real bugs during testing (a non-reentrant
  lock that deadlocked emergency preemption, and a lock-ordering deadlock
  with the background ticker), and documented both fixes here.
- **What the user did:** provided the task specification; reviewed the
  code and the submission; runs the project and submits the form himself.
  The user did not write this assessment code by hand — it was
  AI-assisted, as disclosed here, and the user is responsible for
  understanding it and for answering any follow-up questions about it.
- **What was not AI-generated:** the user's own earlier projects linked
  from his CV (Django + React attendance/pet-shop apps, Python plant
  disease agent, Arduino/ESP32 practice projects) are his own work, and
  are not part of this submission.

**Note on honesty in this submission:** no skill or project is claimed
here that the author does not have. In particular, this project does not
use or claim LoRa, DHT22, MQ-137, HX711, or Raspberry Pi, and it is not
presented as a built IoT poultry system.
