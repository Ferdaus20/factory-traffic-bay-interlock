# API Reference — Factory Traffic & Bay Interlock System

Base URL (local): `http://127.0.0.1:8000/api`

All requests and responses are JSON. Errors return HTTP 400 with
`{"error": "..."}` (or serializer field errors), and 404 with
`{"error": "junction not found"}`.

## Health

```
GET /health
→ 200 {"status": "ok", "service": "factory-traffic-bay-interlock"}
```

## Junctions

```
GET /junctions/
→ 200 [ {junction}, ... ]

POST /junctions/
{"name": "Junction B", "initial_axis": "EW"}     # initial_axis: "NS" (default) or "EW"
→ 201 {junction}

GET /junctions/:id/
→ 200 {
  "id": 1, "name": "Junction A", "mode": "AUTOMATIC", "phase": "NS_GREEN",
  "desired_signals": {"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "RED", "WEST": "RED"},
  "actual_signals":  {"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "RED", "WEST": "RED"},
  "queues": {"NORTH": 1, "SOUTH": 0, "EAST": 0, "WEST": 0},
  "scores": {"NS": 2.0, "EW": 0.0},
  "phase_due_at": "2026-12-07T14:05:35+06:00",
  "pending_axis": null, "controller_status": "ONLINE",
  "manual_direction": null, "manual_expires_at": null,
  "emergency_direction": null, "last_sequence_no": 3
}
```

`mode` is one of `AUTOMATIC | MANUAL | EMERGENCY | DEGRADED`.
`phase` is one of `NS_GREEN | EW_GREEN | NS_YELLOW | EW_YELLOW | ALL_RED`.
`scores` are the scheduling scores for the two axes (see README section 2).

## Commands (intents only — no raw signal writes)

```
POST /junctions/:id/commands
{"command": "MANUAL_GREEN_REQUEST", "direction": "EAST"}
→ 200 {"status": "ok", "mode": "MANUAL", "direction": "EAST",
       "expires_at": "...", "message": "safe transition started: ..."}

POST /junctions/:id/commands
{"command": "EMERGENCY_PREEMPT", "direction": "NORTH"}
→ 200 {"status": "ok", "mode": "EMERGENCY", "direction": "NORTH", "message": "..."}

POST /junctions/:id/commands
{"command": "RETURN_TO_AUTOMATIC"}
→ 200 {"status": "ok", "mode": "AUTOMATIC", "message": "Returned to AUTOMATIC from EMERGENCY"}
```

Errors: unknown command, missing/invalid `direction`, or manual control
during an active emergency → HTTP 400 with `{"error": "..."}`.

## Telemetry (idempotent ingestion)

```
POST /telemetry/events
{
  "event_id": "evt-001",            # required, unique — re-sends are deduplicated
  "vehicle_id": "TRK-101",          # required
  "vehicle_type": "TRUCK",          # EMERGENCY | TRUCK | FORKLIFT | EMPLOYEE_VEHICLE
  "event_type": "VEHICLE_ARRIVED", # or VEHICLE_CLEARED
  "direction": "NORTH",             # optional, default NORTH
  "sequence_no": 42,                # optional, default 0
  "timestamp": "2026-12-07T10:00:00+06:00",  # optional, default now
  "junction_id": 1                  # optional, default Junction A (or "junction": "Junction A")
}
→ 200 {"duplicate": false, "event_id": "evt-001", "out_of_order": false,
       "emergency_preempt": null, "junction": {...}}

# Re-send the same event_id:
→ 200 {"duplicate": true, "event_id": "evt-001",
       "message": "duplicate event_id, already processed — not counted again", ...}

# Malformed payload (e.g. bad vehicle_type, missing vehicle_id):
→ 400 {"error": "vehicle_type must be one of [...]"}
```

An `EMERGENCY` arrival triggers emergency preemption immediately; the
response then includes `emergency_preempt` with the transition message.

## Vehicle helper (per-junction, server generates event_id)

```
POST /junctions/:id/vehicles
{"vehicle_id": "FL-7", "vehicle_type": "FORKLIFT",
 "event_type": "VEHICLE_ARRIVED", "direction": "EAST"}
→ 200 (same shape as telemetry)
```

## Controller simulation

```
POST /controller/ack
{"status": "ACK", "junction_id": 1}              # actual = desired
{"status": "ACK", "delay_ms": 6000, "junction_id": 1}  # >5000 ms → timeout, DEGRADED
{"status": "NACK", "junction_id": 1}             # command rejected → DEGRADED
{"status": "OFFLINE", "junction_id": 1}          # holds last actual signals → DEGRADED
→ 200 {"status": "ACK" | "NACK" | "OFFLINE" | "DEGRADED", "message": "...", "junction": {...}}
```

`junction_id` (or `"junction": "Junction A"`) is optional; Junction A is
the default.

## Audit history (append-only)

```
GET /junctions/:id/history?event_type=VEHICLE_ARRIVED&direction=NORTH&mode=AUTOMATIC&limit=100
→ 200 [
  {"id": 12, "event_type": "VEHICLE_ARRIVED", "direction": "NORTH",
   "mode": "AUTOMATIC", "message": "TRUCK TRK-101 vehicle arrived at NORTH (seq 42)",
   "details": {...}, "created_at": "2026-12-07T14:05:35+06:00"},
  ...
]
```

Filters are optional and combine. `limit` defaults to 100 (max 500).
Entries are newest first and can never be edited or deleted through the API.
