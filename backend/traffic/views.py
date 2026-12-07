"""HTTP layer (thin): validate input, call services, return JSON.

No business logic lives here — no signal writes, no sleep() calls, no
state-machine decisions. All of that is in ``services.py`` / ``core/engine.py``.
"""

from datetime import timedelta

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core import engine
from . import services
from .models import AuditLog, Junction
from .serializers import (
    CommandSerializer, ControllerAckSerializer, JunctionCreateSerializer,
    JunctionSerializer, TelemetrySerializer, VehicleSerializer,
)


def _get_junction_or_404(pk):
    try:
        return Junction.objects.get(pk=pk)
    except Junction.DoesNotExist:
        return None


@api_view(["GET"])
def health(request):
    return Response({"status": "ok", "service": "factory-traffic-bay-interlock"})


@api_view(["GET", "POST"])
def junctions_list(request):
    if request.method == "GET":
        services.tick_all()
        junctions = Junction.objects.all().order_by("id")
        return Response([services.junction_to_dict(j) for j in junctions])

    ser = JunctionCreateSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    name = ser.validated_data["name"]
    axis = ser.validated_data["initial_axis"]
    if Junction.objects.filter(name=name).exists():
        return Response({"error": f"a junction named {name!r} already exists"},
                        status=status.HTTP_400_BAD_REQUEST)
    now = timezone.now()
    junction = Junction.objects.create(
        name=name, mode="AUTOMATIC",
        phase="NS_GREEN" if axis == "NS" else "EW_GREEN",
        desired_signals=engine.signals_for_phase("NS_GREEN" if axis == "NS" else "EW_GREEN"),
        actual_signals=engine.signals_for_phase("NS_GREEN" if axis == "NS" else "EW_GREEN"),
        queues={d: 0 for d in engine.DIRECTIONS},
        wait_started_at={d: None for d in engine.DIRECTIONS},
        priority_by_axis={"NS": 0, "EW": 0},
        phase_started_at=now,
        phase_due_at=now + timedelta(seconds=engine.GREEN_SECONDS),
        controller_status="ONLINE",
    )
    services.log_event(junction, "JUNCTION_CREATED", message=f"{name} created (initial axis {axis})")
    return Response(services.junction_to_dict(junction), status=status.HTTP_201_CREATED)


@api_view(["GET"])
def junction_detail(request, pk):
    services.tick_all()
    junction = _get_junction_or_404(pk)
    if junction is None:
        return Response({"error": "junction not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(services.junction_to_dict(junction))


@api_view(["POST"])
def junction_command(request, pk):
    junction = _get_junction_or_404(pk)
    if junction is None:
        return Response({"error": "junction not found"}, status=status.HTTP_404_NOT_FOUND)
    ser = CommandSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    try:
        result = services.apply_command(
            junction, ser.validated_data["command"],
            ser.validated_data.get("direction"), timezone.now())
    except ValueError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    junction.refresh_from_db()
    result["junction"] = services.junction_to_dict(junction)
    return Response(result)


@api_view(["POST"])
def telemetry_events(request):
    ser = TelemetrySerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    try:
        result = services.apply_telemetry(dict(ser.validated_data), timezone.now())
    except ValueError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Junction.DoesNotExist:
        return Response({"error": "junction not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(result)


@api_view(["POST"])
def junction_vehicle(request, pk):
    """Convenience helper: arrive/clear a vehicle without building a full
    telemetry envelope (the server generates the event_id). Telemetry
    remains the primary ingestion path."""
    junction = _get_junction_or_404(pk)
    if junction is None:
        return Response({"error": "junction not found"}, status=status.HTTP_404_NOT_FOUND)
    ser = VehicleSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    import uuid

    payload = {
        "event_id": f"veh-{uuid.uuid4().hex[:12]}",
        "vehicle_id": ser.validated_data["vehicle_id"],
        "vehicle_type": ser.validated_data["vehicle_type"],
        "event_type": ser.validated_data["event_type"],
        "direction": ser.validated_data["direction"],
        "sequence_no": 0,
        "timestamp": None,
        "junction_id": junction.id,
    }
    try:
        result = services.apply_telemetry(payload, timezone.now())
    except ValueError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(result)


@api_view(["POST"])
def controller_ack(request):
    ser = ControllerAckSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=status.HTTP_400_BAD_REQUEST)
    try:
        result = services.apply_controller_ack(dict(ser.validated_data), timezone.now())
    except ValueError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Junction.DoesNotExist:
        return Response({"error": "junction not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(result)


@api_view(["GET"])
def junction_history(request, pk):
    junction = _get_junction_or_404(pk)
    if junction is None:
        return Response({"error": "junction not found"}, status=status.HTTP_404_NOT_FOUND)
    qs = AuditLog.objects.filter(junction=junction)
    if request.GET.get("event_type"):
        qs = qs.filter(event_type=request.GET["event_type"])
    if request.GET.get("direction"):
        qs = qs.filter(direction=request.GET["direction"])
    if request.GET.get("mode"):
        qs = qs.filter(mode=request.GET["mode"])
    limit = request.GET.get("limit", "100")
    try:
        limit = max(1, min(500, int(limit)))
    except ValueError:
        limit = 100
    entries = qs.order_by("-created_at")[:limit]
    return Response([
        {
            "id": e.id,
            "event_type": e.event_type,
            "direction": e.direction,
            "mode": e.mode,
            "message": e.message,
            "details": e.details,
            "created_at": e.created_at.isoformat(),
        }
        for e in entries
    ])
