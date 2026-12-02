from django.contrib import admin
from . import models as m

class LocationInline(admin.TabularInline):
    model = m.StorageLocation
    extra = 0

@admin.register(m.ColdRoom)
class ColdRoomAdmin(admin.ModelAdmin):
    list_display = ("name", "site", "target_temp_c", "capacity_boxes", "is_active")
    inlines = [LocationInline]

@admin.register(m.TemperatureReading)
class ReadingAdmin(admin.ModelAdmin):
    list_display = ("room", "temperature_c", "humidity_pct", "recorded_at")
    list_filter = ("room",)
