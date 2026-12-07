from rest_framework import serializers

from core import engine
from .models import Junction


class JunctionCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    initial_axis = serializers.ChoiceField(choices=["NS", "EW"], default="NS")


class JunctionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Junction
        fields = [
            "id", "name", "mode", "phase", "desired_signals", "actual_signals",
            "queues", "wait_started_at", "phase_due_at", "pending_axis",
            "controller_status", "manual_direction", "manual_expires_at",
            "emergency_direction", "last_sequence_no", "updated_at",
        ]


class CommandSerializer(serializers.Serializer):
    command = serializers.ChoiceField(
        choices=["MANUAL_GREEN_REQUEST", "RETURN_TO_AUTOMATIC", "EMERGENCY_PREEMPT"]
    )
    direction = serializers.ChoiceField(
        choices=list(engine.DIRECTIONS), required=False, allow_null=True, default=None
    )


class TelemetrySerializer(serializers.Serializer):
    event_id = serializers.CharField(max_length=200)
    vehicle_id = serializers.CharField(max_length=200)
    vehicle_type = serializers.ChoiceField(choices=list(engine.VEHICLE_TYPES))
    event_type = serializers.ChoiceField(choices=["VEHICLE_ARRIVED", "VEHICLE_CLEARED"])
    direction = serializers.ChoiceField(choices=list(engine.DIRECTIONS), default="NORTH")
    sequence_no = serializers.IntegerField(default=0)
    timestamp = serializers.CharField(required=False, allow_null=True, default=None)
    junction_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    junction = serializers.CharField(max_length=100, required=False, allow_null=True, default=None)


class VehicleSerializer(serializers.Serializer):
    vehicle_id = serializers.CharField(max_length=200)
    vehicle_type = serializers.ChoiceField(choices=list(engine.VEHICLE_TYPES))
    event_type = serializers.ChoiceField(choices=["VEHICLE_ARRIVED", "VEHICLE_CLEARED"])
    direction = serializers.ChoiceField(choices=list(engine.DIRECTIONS), default="NORTH")


class ControllerAckSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ACK", "NACK", "OFFLINE"])
    delay_ms = serializers.IntegerField(default=0, min_value=0)
    junction_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    junction = serializers.CharField(max_length=100, required=False, allow_null=True, default=None)
