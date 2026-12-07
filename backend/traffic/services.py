"""Service layer: the only place that changes junction state.

Rules enforced here (never in views directly):
  * Every state change goes through a per-junction re-entrant lock and a
    DB transaction, so events arriving milliseconds apart cannot corrupt
    the state machine. Deliberately NO ``select_for_update()``: on SQLite
    Django implements it with BEGIN IMMEDIATE, which takes a write lock
    even for reads — that escalated into a permanent write-lock deadlock
    with the ticker thread during testing, so row locking is replaced by
    the in-memory per-junction lock (on PostgreSQL/MySQL, re-adding
    ``select_for_update()`` inside the lock is the one-line change).
  * Signals are never written directly by a client — only intents/commands
    are accepted, and desired signals are always derived from the phase by
    the pure domain engine (``core.engine``).
  * Every change is written to the immutable audit log.
  * No ``sleep()`` anywhere: timers are timestamps (``phase_due_at``).
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core import engine
from .models import AuditLog, Junction, TelemetryEvent

# RLock (not Lock): apply_telemetry() legitimately calls apply_command()
# while already holding the junction lock (emergency preemption), so the
# lock must be re-entrant in the same thread — a plain Lock would deadlock.
_LOCKS: dict[int, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def get_lock(junction_id: int) -> threading.RLock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(junction_id, threading.RLock())


def log_event(junction, event_type, direction=None, mode=None, message="", details=None):
    AuditLog.objects.create(
        junction=junction,
        event_type=event_type,
        direction=direction,
        mode=mode or junction.mode,
        message=message[:500],
        details=details or {},
    )


# ---------------------------------------------------------------- helpers

def _parse_iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    dt = parse_datetime(str(value))
    if dt is not None and timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    return dt


def _iso(dt):
    return dt.isoformat() if dt else None


def _state_from(junction: Junction) -> dict:
    return {
        "phase": junction.phase,
        "desired_signals": dict(junction.desired_signals or {}),
        "actual_signals": dict(junction.actual_signals or {}),
        "queues": {d: int((junction.queues or {}).get(d, 0)) for d in engine.DIRECTIONS},
        "wait_started_at": {
            d: _parse_iso((junction.wait_started_at or {}).get(d))
            for d in engine.DIRECTIONS
        },
        "phase_started_at": junction.phase_started_at,
        "phase_due_at": junction.phase_due_at,
        "pending_axis": junction.pending_axis,
        "mode": junction.mode,
        "controller_status": junction.controller_status,
    }


def _apply_state(junction: Junction, state: dict) -> None:
    junction.phase = state["phase"]
    junction.desired_signals = dict(state["desired_signals"])
    junction.queues = dict(state["queues"])
    junction.wait_started_at = {
        d: _iso(state["wait_started_at"].get(d)) for d in engine.DIRECTIONS
    }
    junction.phase_started_at = state.get("phase_started_at")
    junction.phase_due_at = state.get("phase_due_at")
    junction.pending_axis = state.get("pending_axis")
    # actual_signals are NOT copied from desired here — they only change
    # when the (simulated) controller acknowledges, see tick_junction().


def junction_to_dict(junction: Junction, now=None) -> dict:
    now = now or timezone.now()
    state = _state_from(junction)
    scores = {
        axis: engine.score_for_axis_detailed(
            state["queues"], state["wait_started_at"], axis, now,
            (junction.priority_by_axis or {}).get(axis, 0),
        )
        for axis in ("NS", "EW")
    }
    return {
        "id": junction.id,
        "name": junction.name,
        "mode": junction.mode,
        "phase": junction.phase,
        "desired_signals": junction.desired_signals,
        "actual_signals": junction.actual_signals,
        "queues": junction.queues,
        "wait_started_at": junction.wait_started_at,
        "scores": scores,
        "phase_due_at": junction.phase_due_at.isoformat() if junction.phase_due_at else None,
        "pending_axis": junction.pending_axis,
        "controller_status": junction.controller_status,
        "manual_direction": junction.manual_direction,
        "manual_expires_at": junction.manual_expires_at.isoformat() if junction.manual_expires_at else None,
        "emergency_direction": junction.emergency_direction,
        "last_sequence_no": junction.last_sequence_no,
        "updated_at": junction.updated_at.isoformat() if junction.updated_at else None,
    }


def scores_for(junction: Junction, now=None) -> dict:
    return junction_to_dict(junction, now=now)["scores"]


# ---------------------------------------------------------------- seed / recovery

# Seed/recovery runs ONCE per process. It must not run on every tick or
# inside a request transaction: the old code did both, and a mid-transition
# junction (perfectly normal during operation) was "recovered" every
# second, fighting the state machine and deadlocking against the ticker.
_SEEDED = False


def ensure_seed_junction() -> Junction:
    """Seed Junction A on startup, with crash recovery (README section 3).

    If a junction is found mid-transition (YELLOW / ALL_RED / pending axis)
    after a restart, it is forced to ALL_RED and resumes AUTOMATIC — the
    safe state — and a RECOVERY audit event is written. Runs once per
    process; later calls just return the existing junction (no writes).
    """
    global _SEEDED
    if _SEEDED:
        try:
            return Junction.objects.get(name="Junction A")
        except Junction.DoesNotExist:
            _SEEDED = False  # fresh database (e.g. test runner) — re-seed
    now = timezone.now()
    with transaction.atomic():
        junction, created = Junction.objects.get_or_create(
            name="Junction A",
            defaults={
                "mode": "AUTOMATIC",
                "phase": "NS_GREEN",
                "desired_signals": engine.signals_for_phase("NS_GREEN"),
                "actual_signals": engine.signals_for_phase("NS_GREEN"),
                "queues": {d: 0 for d in engine.DIRECTIONS},
                "wait_started_at": {d: None for d in engine.DIRECTIONS},
                "priority_by_axis": {"NS": 0, "EW": 0},
                "phase_started_at": now,
                "phase_due_at": now + timedelta(seconds=engine.GREEN_SECONDS),
                "controller_status": "ONLINE",
            },
        )
        if created:
            log_event(junction, "JUNCTION_CREATED", message="Junction A seeded on startup")
            _SEEDED = True
            return junction
        if junction.phase in ("NS_YELLOW", "EW_YELLOW", "ALL_RED") or junction.pending_axis:
            axis = junction.pending_axis or engine.axis_of_phase(junction.phase) or "NS"
            junction.phase = "ALL_RED"
            junction.desired_signals = engine.signals_for_phase("ALL_RED")
            junction.actual_signals = engine.signals_for_phase("ALL_RED")
            junction.pending_axis = axis
            junction.mode = "AUTOMATIC"
            junction.manual_direction = None
            junction.manual_expires_at = None
            junction.emergency_direction = None
            junction.phase_started_at = now
            junction.phase_due_at = now + timedelta(seconds=engine.ALL_RED_SECONDS)
            junction.save()
            log_event(
                junction, "RECOVERY",
                message=f"Recovered mid-transition after restart: forced ALL_RED, "
                        f"will resume AUTOMATIC on {axis}",
                details={"recovered_phase": "ALL_RED", "pending_axis": axis},
            )
        _SEEDED = True
    return junction


# ---------------------------------------------------------------- ticking

def tick_junction(junction: Junction, now=None) -> list[str]:
    """Advance one junction to ``now``. Caller must hold its lock.

    Handles: manual-override expiry, engine phase transitions, AUTOMATIC
    scheduling (score-based), and desired/actual divergence (DEGRADED).
    Returns human-readable notes (also written to the audit log).
    """
    now = now or timezone.now()
    notes: list[str] = []
    state = _state_from(junction)
    # Snapshot so we only write to SQLite when something actually changed.
    # (Writing every tick, even with no change, caused "database is locked"
    # collisions between the ticker thread and request threads.)
    before = (
        junction.phase, junction.mode, junction.controller_status,
        junction.pending_axis, junction.phase_due_at,
        tuple(sorted((junction.desired_signals or {}).items())),
        tuple(sorted((junction.actual_signals or {}).items())),
        tuple(sorted((junction.queues or {}).items())),
        junction.manual_direction, junction.emergency_direction,
    )

    # 1. Manual override expiry (120s) -> back to AUTOMATIC.
    if junction.mode == "MANUAL" and junction.manual_expires_at and now >= junction.manual_expires_at:
        junction.mode = "AUTOMATIC"
        junction.manual_direction = None
        junction.manual_expires_at = None
        notes.append("manual override expired after 120s, returned to AUTOMATIC")
        log_event(junction, "MANUAL_EXPIRED", mode="AUTOMATIC",
                  message="Manual override expired after 120s, returned to AUTOMATIC")

    # 2. Advance the phase machine (YELLOW -> ALL_RED -> GREEN).
    for note in engine.tick(state, now):
        notes.append(note)
        log_event(junction, "PHASE_CHANGE", mode=junction.mode, message=note,
                  details={"phase": state["phase"]})
    _apply_state(junction, state)

    # 3. GREEN phase due: schedule the next axis (AUTOMATIC) or hold.
    if state["phase"] in ("NS_GREEN", "EW_GREEN") and state["phase_due_at"] and now >= state["phase_due_at"]:
        current_axis = engine.axis_of_phase(state["phase"])
        if junction.mode == "AUTOMATIC":
            nxt = engine.decide_next_axis(
                state["queues"], state["wait_started_at"], current_axis, now,
                junction.priority_by_axis or {},
            )
            if nxt != current_axis:
                for note in engine.request_axis(state, nxt, now):
                    notes.append(note)
                log_event(junction, "SCHEDULED_SWITCH", mode="AUTOMATIC",
                          message=f"Scheduler chose {nxt} (scores {scores_for(junction, now)})",
                          details={"scores": scores_for(junction, now)})
            else:
                state["phase_due_at"] = now + timedelta(seconds=engine.GREEN_SECONDS)
                notes.append(f"holding {current_axis} GREEN (highest score)")
        else:
            # MANUAL / EMERGENCY / DEGRADED hold their green until told otherwise.
            state["phase_due_at"] = now + timedelta(seconds=engine.GREEN_SECONDS)
        _apply_state(junction, state)

    # 4. Desired vs actual: the controller is the only thing that moves actual.
    if junction.controller_status == "ONLINE":
        if junction.actual_signals != junction.desired_signals:
            junction.actual_signals = dict(junction.desired_signals)
            if junction.mode == "DEGRADED":
                junction.mode = "AUTOMATIC"
                notes.append("controller back online, signals match, left DEGRADED")
                log_event(junction, "RECOVERED", mode="AUTOMATIC",
                          message="Controller acknowledged, desired == actual, left DEGRADED")
    else:
        if junction.actual_signals != junction.desired_signals and junction.mode != "DEGRADED":
            junction.mode = "DEGRADED"
            notes.append("desired != actual and controller is not ONLINE, entered DEGRADED")
            log_event(junction, "DEGRADED", mode="DEGRADED",
                      message="Desired and actual signals diverged (controller not ONLINE)",
                      details={"desired": junction.desired_signals,
                               "actual": junction.actual_signals})

    after = (
        junction.phase, junction.mode, junction.controller_status,
        junction.pending_axis, junction.phase_due_at,
        tuple(sorted((junction.desired_signals or {}).items())),
        tuple(sorted((junction.actual_signals or {}).items())),
        tuple(sorted((junction.queues or {}).items())),
        junction.manual_direction, junction.emergency_direction,
    )
    if after != before:
        junction.save()
    return notes


def tick_all(now=None):
    """Tick every junction once (called on read requests and by the ticker)."""
    ensure_seed_junction()
    now = now or timezone.now()
    for junction in Junction.objects.all():
        with get_lock(junction.id):
            with transaction.atomic():
                try:
                    fresh = Junction.objects.get(pk=junction.pk)
                except Junction.DoesNotExist:
                    continue
                tick_junction(fresh, now)


# ---------------------------------------------------------------- commands

def apply_command(junction: Junction, command: str, direction: str | None, now=None) -> dict:
    """Apply an operator intent. Never accepts a raw signal state.

    Policies (see README section 2):
      * Conflicting operator commands: last valid command wins, and the
        overridden one is written to the audit log.
      * EMERGENCY during MANUAL: emergency wins, the manual direction is
        suspended (stored) and logged; RETURN_TO_AUTOMATIC clears the
        emergency and resumes AUTOMATIC (manual is not restored).
      * Manual override expires after 120s, then auto-returns to AUTOMATIC.
    """
    now = now or timezone.now()
    command = (command or "").upper()
    if command not in ("MANUAL_GREEN_REQUEST", "RETURN_TO_AUTOMATIC", "EMERGENCY_PREEMPT"):
        raise ValueError(f"unknown command: {command!r}")

    with get_lock(junction.id):
        with transaction.atomic():
            junction = Junction.objects.get(pk=junction.pk)
            tick_junction(junction, now)
            state = _state_from(junction)

            if command == "RETURN_TO_AUTOMATIC":
                prev = junction.mode
                junction.mode = "AUTOMATIC"
                junction.manual_direction = None
                junction.manual_expires_at = None
                junction.emergency_direction = None
                junction.suspended_manual_direction = None
                log_event(junction, "RETURN_TO_AUTOMATIC", mode="AUTOMATIC",
                          message=f"Returned to AUTOMATIC from {prev}")
                junction.save()
                return {"status": "ok", "mode": "AUTOMATIC", "message": f"Returned to AUTOMATIC from {prev}"}

            if direction not in engine.DIRECTIONS:
                raise ValueError("direction is required and must be NORTH, SOUTH, EAST or WEST")
            axis = engine.AXIS_OF_DIRECTION[direction]

            if command == "MANUAL_GREEN_REQUEST":
                if junction.mode == "EMERGENCY":
                    raise ValueError("cannot take manual control while EMERGENCY is active — return to AUTOMATIC first")
                prev_mode, prev_dir = junction.mode, junction.manual_direction
                junction.mode = "MANUAL"
                junction.manual_direction = direction
                junction.manual_expires_at = now + timedelta(seconds=engine.MANUAL_OVERRIDE_SECONDS)
                notes = engine.request_axis(state, axis, now)
                _apply_state(junction, state)
                junction.save()
                log_event(junction, "MANUAL_GREEN_REQUEST", direction=direction, mode="MANUAL",
                          message=f"Manual override: {direction} GREEN for up to 120s "
                                  f"(replaces {prev_mode}/{prev_dir}) — {'; '.join(notes)}")
                return {"status": "ok", "mode": "MANUAL", "direction": direction,
                        "expires_at": junction.manual_expires_at.isoformat(),
                        "message": "; ".join(notes)}

            # EMERGENCY_PREEMPT
            if junction.mode == "MANUAL" and junction.manual_direction:
                junction.suspended_manual_direction = junction.manual_direction
                log_event(junction, "MANUAL_SUSPENDED", direction=junction.manual_direction,
                          mode="EMERGENCY",
                          message="Emergency preemption suspended the manual override")
            junction.mode = "EMERGENCY"
            junction.emergency_direction = direction
            junction.manual_direction = None
            junction.manual_expires_at = None
            notes = engine.request_axis(state, axis, now)
            _apply_state(junction, state)
            junction.save()
            log_event(junction, "EMERGENCY_PREEMPT", direction=direction, mode="EMERGENCY",
                      message=f"Emergency preemption for {direction} — {'; '.join(notes)}")
            return {"status": "ok", "mode": "EMERGENCY", "direction": direction,
                    "message": "; ".join(notes)}


# ---------------------------------------------------------------- telemetry

def apply_telemetry(payload: dict, now=None) -> dict:
    """Ingest one telemetry event. Idempotent by event_id, queue-safe.

    Returns {"duplicate": bool, ...}. Raises ValueError on malformed input
    (the view turns that into HTTP 400).
    """
    now = now or timezone.now()
    event_id = payload.get("event_id")
    vehicle_id = payload.get("vehicle_id")
    vehicle_type = payload.get("vehicle_type")
    event_type = payload.get("event_type")
    direction = payload.get("direction", "NORTH")
    sequence_no = payload.get("sequence_no", 0)
    timestamp_raw = payload.get("timestamp")

    if not event_id or not isinstance(event_id, str):
        raise ValueError("event_id is required (string)")
    if not vehicle_id or not isinstance(vehicle_id, str):
        raise ValueError("vehicle_id is required (string)")
    if vehicle_type not in engine.VEHICLE_TYPES:
        raise ValueError(f"vehicle_type must be one of {list(engine.VEHICLE_TYPES)}")
    if event_type not in ("VEHICLE_ARRIVED", "VEHICLE_CLEARED"):
        raise ValueError("event_type must be VEHICLE_ARRIVED or VEHICLE_CLEARED")
    if direction not in engine.DIRECTIONS:
        raise ValueError("direction must be NORTH, SOUTH, EAST or WEST")
    try:
        sequence_no = int(sequence_no)
    except (TypeError, ValueError):
        raise ValueError("sequence_no must be an integer")
    timestamp = _parse_iso(timestamp_raw) if timestamp_raw else now
    if timestamp is None:
        raise ValueError("timestamp is not a valid ISO datetime")

    # Lock ordering (deadlock fix): resolve the junction read-only, take
    # the per-junction lock FIRST, and only then open the DB transaction.
    # The old code opened a transaction (and even wrote a recovery row)
    # before taking the lock, while the ticker held the lock and waited
    # on the database — a classic lock-order deadlock.
    junction_id = payload.get("junction_id")
    junction_name = payload.get("junction")
    if junction_id:
        junction = Junction.objects.get(pk=junction_id)
    elif junction_name:
        junction = Junction.objects.get(name=junction_name)
    else:
        junction = ensure_seed_junction()

    with get_lock(junction.id):
        with transaction.atomic():
            junction = Junction.objects.get(pk=junction.pk)

            # Idempotency: a re-sent event_id is recognised, never re-counted.
            existing = TelemetryEvent.objects.filter(event_id=event_id).first()
            if existing:
                return {"duplicate": True, "event_id": event_id,
                        "message": "duplicate event_id, already processed — not counted again",
                        "junction": junction_to_dict(junction, now)}

            tick_junction(junction, now)

            out_of_order = sequence_no < junction.last_sequence_no
            junction.last_sequence_no = max(junction.last_sequence_no, sequence_no)

            queues = dict(junction.queues or {d: 0 for d in engine.DIRECTIONS})
            wait_started = dict(junction.wait_started_at or {d: None for d in engine.DIRECTIONS})
            priority = dict(junction.priority_by_axis or {"NS": 0, "EW": 0})
            axis = engine.AXIS_OF_DIRECTION[direction]

            if event_type == "VEHICLE_ARRIVED":
                if queues.get(direction, 0) == 0:
                    wait_started[direction] = now.isoformat()
                queues[direction] = int(queues.get(direction, 0)) + 1
                priority[axis] = max(priority.get(axis, 0), engine.VEHICLE_PRIORITY[vehicle_type])
            else:  # VEHICLE_CLEARED — queues never go below 0
                if int(queues.get(direction, 0)) <= 0:
                    log_event(junction, "QUEUE_UNDERFLOW_BLOCKED", direction=direction,
                              message=f"CLEAR for {vehicle_id} ignored: queue for {direction} is already 0")
                    queues[direction] = 0
                else:
                    queues[direction] = int(queues[direction]) - 1
                    if queues[direction] == 0:
                        wait_started[direction] = None
                        priority[axis] = 0

            junction.queues = queues
            junction.wait_started_at = wait_started
            junction.priority_by_axis = priority
            junction.save()

            TelemetryEvent.objects.create(
                event_id=event_id, junction=junction, vehicle_id=vehicle_id,
                vehicle_type=vehicle_type, direction=direction,
                sequence_no=sequence_no, timestamp=timestamp,
            )
            log_event(junction, event_type, direction=direction,
                      message=f"{vehicle_type} {vehicle_id} {event_type.lower().replace('_', ' ')} "
                              f"at {direction} (seq {sequence_no})"
                              + (" — out of order, accepted safely" if out_of_order else ""),
                      details={"event_id": event_id, "vehicle_id": vehicle_id,
                               "vehicle_type": vehicle_type, "sequence_no": sequence_no,
                               "out_of_order": out_of_order})

            # Emergency arrival pre-empts immediately (safe transition).
            emergency_note = None
            if event_type == "VEHICLE_ARRIVED" and vehicle_type == "EMERGENCY":
                result = apply_command(junction, "EMERGENCY_PREEMPT", direction, now)
                emergency_note = result.get("message")

            junction.refresh_from_db()
            return {"duplicate": False, "event_id": event_id,
                    "out_of_order": out_of_order,
                    "emergency_preempt": emergency_note,
                    "junction": junction_to_dict(junction, now)}


# ---------------------------------------------------------------- controller ack

def apply_controller_ack(payload: dict, now=None) -> dict:
    """Simulate a PLC/signal controller response: ACK, NACK, OFFLINE, or a
    delayed ACK (delay_ms). A delayed ACK over 5000 ms counts as a timeout
    and puts the junction in DEGRADED — desired != actual is not ignored.
    """
    now = now or timezone.now()
    status = (payload.get("status") or "").upper()
    if status not in ("ACK", "NACK", "OFFLINE"):
        raise ValueError("status must be ACK, NACK or OFFLINE")
    try:
        delay_ms = int(payload.get("delay_ms") or 0)
    except (TypeError, ValueError):
        raise ValueError("delay_ms must be an integer")

    # Lock ordering (same deadlock fix as telemetry): resolve read-only,
    # take the per-junction lock FIRST, then open the DB transaction.
    junction_id = payload.get("junction_id")
    junction_name = payload.get("junction")
    if junction_id:
        junction = Junction.objects.get(pk=junction_id)
    elif junction_name:
        junction = Junction.objects.get(name=junction_name)
    else:
        junction = ensure_seed_junction()

    with get_lock(junction.id):
        with transaction.atomic():
            junction = Junction.objects.get(pk=junction.pk)
            if status == "ACK":
                if delay_ms > 5000:
                    junction.controller_status = "DEGRADED"
                    log_event(junction, "CONTROLLER_TIMEOUT", mode="DEGRADED",
                              message=f"ACK arrived after {delay_ms} ms (>5000 ms timeout) — DEGRADED",
                              details={"delay_ms": delay_ms})
                    junction.save()
                    return {"status": "DEGRADED", "message": f"ACK timeout after {delay_ms} ms",
                            "junction": junction_to_dict(junction, now)}
                junction.controller_status = "ONLINE"
                junction.actual_signals = dict(junction.desired_signals)
                if junction.mode == "DEGRADED":
                    junction.mode = "AUTOMATIC"
                junction.save()
                log_event(junction, "CONTROLLER_ACK", mode=junction.mode,
                          message=f"Controller ACK (delay {delay_ms} ms): actual = desired",
                          details={"delay_ms": delay_ms})
                return {"status": "ACK", "message": "Controller acknowledged, actual = desired",
                        "junction": junction_to_dict(junction, now)}
            if status == "NACK":
                junction.controller_status = "DEGRADED"
                if junction.mode != "DEGRADED":
                    junction.mode = "DEGRADED"
                junction.save()
                log_event(junction, "CONTROLLER_NACK", mode="DEGRADED",
                          message="Controller NACK: command rejected, entered DEGRADED")
                return {"status": "NACK", "message": "Controller rejected the command — DEGRADED",
                        "junction": junction_to_dict(junction, now)}
            # OFFLINE
            junction.controller_status = "OFFLINE"
            if junction.mode != "DEGRADED":
                junction.mode = "DEGRADED"
            junction.save()
            log_event(junction, "CONTROLLER_OFFLINE", mode="DEGRADED",
                      message="Controller OFFLINE: holding last actual signals, DEGRADED")
            return {"status": "OFFLINE", "message": "Controller offline — holding last actual signals",
                    "junction": junction_to_dict(junction, now)}
