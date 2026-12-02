from django.contrib import admin
from . import models as m

@admin.register(m.Planting)
class PlantingAdmin(admin.ModelAdmin):
    list_display = ("code", "block", "variety", "stage", "plants_count", "planted_on")
    list_filter = ("stage", "variety")
    search_fields = ("code", "bed_reference")
    readonly_fields = ("plants_count",)

@admin.register(m.CropTreatment)
class CropTreatmentAdmin(admin.ModelAdmin):
    list_display = ("planting", "kind", "product", "applied_on", "pre_harvest_interval_days")
    list_filter = ("kind",)

@admin.register(m.HarvestForecast)
class HarvestForecastAdmin(admin.ModelAdmin):
    list_display = ("planting", "week_start", "expected_stems")
    list_filter = ("week_start",)

@admin.register(m.Harvest)
class HarvestAdmin(admin.ModelAdmin):
    list_display = ("planting", "harvested_on", "stems", "recorded_by")
    date_hierarchy = "harvested_on"
