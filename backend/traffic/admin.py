from django.contrib import admin

from .models import AuditLog, Junction, TelemetryEvent

admin.site.register(Junction)
admin.site.register(AuditLog)
admin.site.register(TelemetryEvent)
