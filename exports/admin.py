from django.contrib import admin
from .models import Shipment

@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ("code", "customer", "destination", "airline", "flight_no", "awb", "status")
    list_filter = ("status",)
    search_fields = ("code", "awb")
