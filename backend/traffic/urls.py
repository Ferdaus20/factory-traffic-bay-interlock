from django.urls import path

from . import views

urlpatterns = [
    path("health", views.health, name="health"),
    path("junctions/", views.junctions_list, name="junctions-list"),
    path("junctions/<int:pk>/", views.junction_detail, name="junction-detail"),
    path("junctions/<int:pk>/commands", views.junction_command, name="junction-command"),
    path("junctions/<int:pk>/vehicles", views.junction_vehicle, name="junction-vehicle"),
    path("junctions/<int:pk>/history", views.junction_history, name="junction-history"),
    path("telemetry/events", views.telemetry_events, name="telemetry-events"),
    path("controller/ack", views.controller_ack, name="controller-ack"),
]
