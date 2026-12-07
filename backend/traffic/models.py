"""Persistence layer: junction state + immutable audit log + telemetry dedup.

Everything the domain engine needs to survive a restart lives here in
SQLite. No model stores a raw signal state written by a client — signals
are always derived from the phase by the domain engine.
"""

from django.db import models

MODES = ("AUTOMATIC", "MANUAL", "EMERGENCY", "DEGRADED")
PHASES = ("NS_GREEN", "EW_GREEN", "NS_YELLOW", "EW_YELLOW", "ALL_RED")
CONTROLLER_STATUSES = ("ONLINE", "OFFLINE", "DEGRADED")
VEHICLE_TYPES = ("EMERGENCY", "TRUCK", "FORKLIFT", "EMPLOYEE_VEHICLE")
DIRECTIONS = ("NORTH", "SOUTH", "EAST", "WEST")
EVENT_TYPES = ("VEHICLE_ARRIVED", "VEHICLE_CLEARED")


class Junction(models.Model):
    """One factory junction (Junction A is seeded on startup; B, C, D are
    created dynamically via POST /api/junctions)."""

    name = models.CharField(max_length=100, unique=True)
    mode = models.CharField(max_length=20, default="AUTOMATIC")
    phase = models.CharField(max_length=20, default="NS_GREEN")
    # Desired vs actual signals, tracked separately (safety invariant 4).
    desired_signals = models.JSONField(default=dict)
    actual_signals = models.JSONField(default=dict)
    # Queue counts per direction, e.g. {"NORTH": 2, "SOUTH": 0, ...}
    queues = models.JSONField(default=dict)
    # ISO timestamps of when the current queue wait started, per direction
    # (None when the queue is empty). Used for wait time / starvation.
    wait_started_at = models.JSONField(default=dict)
    # Highest vehicle-priority weight currently queued, per axis ("NS"/"EW").
    priority_by_axis = models.JSONField(default=dict)
    phase_started_at = models.DateTimeField(null=True, blank=True)
    phase_due_at = models.DateTimeField(null=True, blank=True)
    pending_axis = models.CharField(max_length=10, null=True, blank=True)
    controller_status = models.CharField(max_length=20, default="ONLINE")
    manual_direction = models.CharField(max_length=20, null=True, blank=True)
    manual_expires_at = models.DateTimeField(null=True, blank=True)
    emergency_direction = models.CharField(max_length=20, null=True, blank=True)
    suspended_manual_direction = models.CharField(max_length=20, null=True, blank=True)
    last_sequence_no = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.mode}, {self.phase})"


class AuditLog(models.Model):
    """Immutable audit log. There is no update/delete API for this model —
    entries are append-only, so history can be trusted after an incident."""

    junction = models.ForeignKey(
        Junction, on_delete=models.CASCADE, related_name="history"
    )
    event_type = models.CharField(max_length=60)
    direction = models.CharField(max_length=20, null=True, blank=True)
    mode = models.CharField(max_length=20, null=True, blank=True)
    message = models.CharField(max_length=500, blank=True)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.created_at}] {self.junction.name} {self.event_type}"


class TelemetryEvent(models.Model):
    """One ingested telemetry event. ``event_id`` is unique — that is what
    makes ingestion idempotent: a re-sent event is recognised, not re-counted."""

    event_id = models.CharField(max_length=200, unique=True)
    junction = models.ForeignKey(
        Junction, on_delete=models.CASCADE, related_name="telemetry_events"
    )
    vehicle_id = models.CharField(max_length=200)
    vehicle_type = models.CharField(max_length=30)
    direction = models.CharField(max_length=20, default="NORTH")
    sequence_no = models.IntegerField(default=0)
    timestamp = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.event_id} {self.vehicle_type} {self.vehicle_id}"
