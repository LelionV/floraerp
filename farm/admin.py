from django.contrib import admin
from . import models as m

@admin.register(m.Site)
class SiteAdmin(admin.ModelAdmin):
    list_display = ("name", "location")

@admin.register(m.Farm)
class FarmAdmin(admin.ModelAdmin):
    list_display = ("name", "site", "area_ha")

@admin.register(m.Block)
class BlockAdmin(admin.ModelAdmin):
    list_display = ("code", "farm", "structure", "area_m2")
    list_filter = ("structure", "farm")

@admin.register(m.Variety)
class VarietyAdmin(admin.ModelAdmin):
    list_display = ("name", "species", "colour", "vase_life_days", "stems_per_bunch")
    search_fields = ("name", "colour")

admin.site.register([m.PlantSpecies, m.Grade, m.RejectReason])
