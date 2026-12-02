from django.contrib import admin
from . import models as m

@admin.register(m.Box)
class BoxAdmin(admin.ModelAdmin):
    list_display = ("code", "box_type", "bunches", "status", "location", "order", "shipment")
    list_filter = ("status", "box_type")
    search_fields = ("code",)
    readonly_fields = ("stored_at",)

@admin.register(m.BoxEvent)
class BoxEventAdmin(admin.ModelAdmin):
    list_display = ("box", "status", "quantity", "user", "at", "note")
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False

admin.site.register([m.Receiving, m.Grading])
