"""Pure-Python domain engine: signals, state machine, scheduling.

Safety invariants (non-negotiable, see README section 2):
  1. No conflicting greens: NORTH+SOUTH and EAST+WEST are never GREEN together.
  2. Mandatory clearance: GREEN -> YELLOW (5s) -> ALL_RED (2s) -> GREEN.
     Direct GREEN -> GREEN is forbidden.
  3. No direct state writes: callers submit intents (request_axis / commands),
     never raw signal states.
  4. Desired vs actual: tracked separately by the caller (Django layer);
     this engine only ever computes the *desired* signals for a phase.

Phases: NS_GREEN, NS_YELLOW, ALL_RED, EW_GREEN, EW_YELLOW.
ALL_RED carries a ``pending_axis`` ("NS" or "EW") saying which axis goes
GREEN next; the YELLOW phase already implies its axis (NS_YELLOW -> EW
next, EW_YELLOW -> NS next).

Times are datetimes; the engine never sleeps. Callers pass ``now`` in and
read ``phase_due_at`` out — timers are timestamps, not blocking sleeps.
"""

from __future__ import annotations

from datetime import datetime, timedelta

DIRECTIONS = ("NORTH", "SOUTH", "EAST", "WEST")
AXES = {"NS": ("NORTH", "SOUTH"), "EW": ("EAST", "WEST")}
AXIS_OF_DIRECTION = {"NORTH": "NS", "SOUTH": "NS", "EAST": "EW", "WEST": "EW"}

YELLOW_SECONDS = 5
ALL_RED_SECONDS = 2
GREEN_SECONDS = 15          # default green time in AUTOMATIC mode
MANUAL_OVERRIDE_SECONDS = 120

VEHICLE_PRIORITY = {
    "EMERGENCY": 10,
    "TRUCK": 6,
    "FORKLIFT": 4,
    "EMPLOYEE_VEHICLE": 1,
}
VEHICLE_TYPES = tuple(VEHICLE_PRIORITY.keys())


def signals_for_phase(phase: str) -> dict:
    """Desired signals for a phase. Raises ValueError on unknown phase."""
    if phase == "NS_GREEN":
        return {"NORTH": "GREEN", "SOUTH": "GREEN", "EAST": "RED", "WEST": "RED"}
    if phase == "EW_GREEN":
        return {"NORTH": "RED", "SOUTH": "RED", "EAST": "GREEN", "WEST": "GREEN"}
    if phase == "NS_YELLOW":
        return {"NORTH": "YELLOW", "SOUTH": "YELLOW", "EAST": "RED", "WEST": "RED"}
    if phase == "EW_YELLOW":
        return {"NORTH": "RED", "SOUTH": "RED", "EAST": "YELLOW", "WEST": "YELLOW"}
    if phase == "ALL_RED":
        return {d: "RED" for d in DIRECTIONS}
    raise ValueError(f"unknown phase: {phase!r}")


def validate_signals(signals: dict) -> None:
    """Raise ValueError if NORTH+SOUTH and EAST+WEST are GREEN together."""
    ns_green = signals.get("NORTH") == "GREEN" and signals.get("SOUTH") == "GREEN"
    ew_green = signals.get("EAST") == "GREEN" and signals.get("WEST") == "GREEN"
    if ns_green and ew_green:
        raise ValueError("conflicting greens: NS and EW cannot be GREEN together")
    # A single direction GREEN without its opposite is also invalid here:
    # our phases always switch a whole axis together.
    for axis, dirs in AXES.items():
        vals = [signals.get(d) for d in dirs]
        if vals[0] != vals[1]:
            raise ValueError(f"axis {axis} signals disagree: {vals}")


def axis_of_phase(phase: str) -> str | None:
    if phase in ("NS_GREEN", "NS_YELLOW"):
        return "NS"
    if phase in ("EW_GREEN", "EW_YELLOW"):
        return "EW"
    return None  # ALL_RED — see pending_axis


def other_axis(axis: str) -> str:
    return "EW" if axis == "NS" else "NS"


def new_state(now: datetime, axis: str = "NS") -> dict:
    """Fresh junction state dict (plain data, no Django)."""
    phase = "NS_GREEN" if axis == "NS" else "EW_GREEN"
    signals = signals_for_phase(phase)
    validate_signals(signals)
    return {
        "phase": phase,
        "desired_signals": dict(signals),
        "actual_signals": dict(signals),
        "queues": {d: 0 for d in DIRECTIONS},
        "wait_started_at": {d: None for d in DIRECTIONS},
        "phase_started_at": now,
        "phase_due_at": now + timedelta(seconds=GREEN_SECONDS),
        "pending_axis": None,
        "mode": "AUTOMATIC",
        "controller_status": "ONLINE",
    }


def score_for_axis(queues: dict, wait_started_at: dict, axis: str, now: datetime) -> float:
    """Scheduling score for one axis.

    score = queue_size * 2 + priority_weight + wait_time_seconds / 10
            + starvation_bonus (+5 if any vehicle on the axis waited > 60s)

    ``priority_weight`` here is the highest priority weight among the queued
    vehicles on the axis. The Django layer passes it in via ``queues``-style
    input: see ``score_for_axis_detailed`` for the vehicle-aware version.
    """
    return score_for_axis_detailed(
        queues, wait_started_at, axis, now, highest_priority_weight=0
    )


def score_for_axis_detailed(queues, wait_started_at, axis, now,
                             highest_priority_weight: int = 0) -> float:
    queue_size = sum(int(queues.get(d, 0)) for d in AXES[axis])
    wait_seconds = 0.0
    starvation_bonus = 0.0
    for d in AXES[axis]:
        started = wait_started_at.get(d)
        if started is not None and int(queues.get(d, 0)) > 0:
            waited = max(0.0, (now - started).total_seconds())
            wait_seconds = max(wait_seconds, waited)
            if waited > 60:
                starvation_bonus = 5.0
    return queue_size * 2 + highest_priority_weight + wait_seconds / 10.0 + starvation_bonus


def decide_next_axis(queues, wait_started_at, current_axis, now,
                      highest_priority_by_axis=None) -> str:
    """Which axis should go GREEN next. Higher score wins; ties keep current."""
    highest_priority_by_axis = highest_priority_by_axis or {}
    scores = {
        axis: score_for_axis_detailed(
            queues, wait_started_at, axis, now,
            highest_priority_by_axis.get(axis, 0))
        for axis in ("NS", "EW")
    }
    if scores[other_axis(current_axis)] > scores[current_axis]:
        return other_axis(current_axis)
    return current_axis


def request_axis(state: dict, axis: str, now: datetime) -> list[str]:
    """Request GREEN for ``axis`` via the mandatory safe sequence.

    Returns a list of human-readable transition notes (for the audit log).
    If the axis is already GREEN, this is a no-op. Otherwise:
      GREEN -> YELLOW (5s) -> ALL_RED (2s) -> GREEN (target axis).
    The state moves one step immediately (to YELLOW, or to ALL_RED if it
    was already YELLOW); ``tick`` advances the rest when due.
    Never writes signals directly — it only changes phase + due time, and
    ``desired_signals`` is always derived from the phase.
    """
    if axis not in AXES:
        raise ValueError(f"unknown axis: {axis!r}")
    current_axis = axis_of_phase(state["phase"])
    if state["phase"] in ("NS_GREEN", "EW_GREEN") and current_axis == axis:
        return [f"already GREEN on {axis}, no transition needed"]
    if state["phase"] == "ALL_RED":
        # Already clearing: just retarget the pending axis.
        state["pending_axis"] = axis
        return [f"ALL_RED in progress, retargeted to {axis}"]
    # GREEN (other axis) or YELLOW: move to YELLOW for the current axis.
    yellow_phase = f"{current_axis}_YELLOW" if current_axis else "NS_YELLOW"
    state["phase"] = yellow_phase
    state["desired_signals"] = signals_for_phase(yellow_phase)
    validate_signals(state["desired_signals"])
    state["phase_started_at"] = now
    state["phase_due_at"] = now + timedelta(seconds=YELLOW_SECONDS)
    state["pending_axis"] = axis
    return [f"safe transition started: {yellow_phase} (5s) -> ALL_RED (2s) -> {axis} GREEN"]


def tick(state: dict, now: datetime) -> list[str]:
    """Advance the state machine to ``now``. Returns transition notes.

    No sleeping: only moves a phase forward when its due time has passed.
    A YELLOW phase whose time is up becomes ALL_RED (2s); an ALL_RED whose
    time is up becomes GREEN on its pending axis. GREEN phases are left
    alone here — the caller (scheduler) decides when to request a switch.
    """
    notes: list[str] = []
    due = state.get("phase_due_at")
    if due is None or now < due:
        return notes
    phase = state["phase"]
    if phase in ("NS_YELLOW", "EW_YELLOW"):
        state["phase"] = "ALL_RED"
        state["desired_signals"] = signals_for_phase("ALL_RED")
        state["phase_started_at"] = now
        state["phase_due_at"] = now + timedelta(seconds=ALL_RED_SECONDS)
        notes.append("clearance: YELLOW -> ALL_RED (2s)")
    elif phase == "ALL_RED":
        axis = state.get("pending_axis") or "NS"
        new_phase = "NS_GREEN" if axis == "NS" else "EW_GREEN"
        state["phase"] = new_phase
        state["desired_signals"] = signals_for_phase(new_phase)
        validate_signals(state["desired_signals"])
        state["phase_started_at"] = now
        state["phase_due_at"] = now + timedelta(seconds=GREEN_SECONDS)
        state["pending_axis"] = None
        notes.append(f"clearance complete: ALL_RED -> {new_phase}")
    return notes
