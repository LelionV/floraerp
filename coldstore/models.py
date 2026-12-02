from decimal import Decimal
from django.conf import settings
from django.db import models
from django.utils import timezone

class ColdRoom(models.Model):
    site = models.ForeignKey("farm.Site", on_delete=models.PROTECT)
    name = models.CharField(max_length=60, unique=True)
    target_temp_c = models.DecimalField("Target °C", max_digits=4, decimal_places=1, default=Decimal("2.0"))
    min_temp_c = models.DecimalField("Min °C", max_digits=4, decimal_places=1, default=Decimal("0.0"))
    max_temp_c = models.DecimalField("Max °C", max_digits=4, decimal_places=1, default=Decimal("4.0"))
    capacity_boxes = models.PositiveIntegerField(default=500)
    is_active = models.BooleanField(default=True)
    def occupied(self):
        from packhouse.models import Box
        return Box.objects.filter(location__room=self).count()
    def __str__(self): return self.name

class StorageLocation(models.Model):
    LIST = ["room", "label", "capacity_boxes"]
    room = models.ForeignKey(ColdRoom, on_delete=models.CASCADE, related_name="locations")
    label = models.CharField("Rack / bay / position", max_length=30)
    capacity_boxes = models.PositiveIntegerField(default=12)
    class Meta: unique_together = ("room", "label")
    def __str__(self): return f"{self.room.name} / {self.label}"

class TemperatureReading(models.Model):
    LIST = ["room", "temperature_c", "humidity_pct", "recorded_at", "recorded_by"]
    room = models.ForeignKey(ColdRoom, on_delete=models.CASCADE, related_name="readings")
    temperature_c = models.DecimalField("Temp °C", max_digits=4, decimal_places=1)
    humidity_pct = models.DecimalField("Humidity %", max_digits=4, decimal_places=1, null=True, blank=True)
    recorded_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    @property
    def in_range(self): return self.room.min_temp_c <= self.temperature_c <= self.room.max_temp_c
    def __str__(self): return f"{self.room} {self.temperature_c}°C"

def overview():
    out = []
    for r in ColdRoom.objects.filter(is_active=True):
        occ, last = r.occupied(), r.readings.order_by("-recorded_at").first()
        out.append({"room": r, "occupied": occ, "capacity": r.capacity_boxes, "last": last,
                    "pct": min(100, int(occ * 100 / r.capacity_boxes)) if r.capacity_boxes else 0,
                    "ok": last.in_range if last else None})
    return out

ColdRoom.SECTIONS = [("Room", ["site", "name", "is_active"]), ("Temperature and capacity", ["target_temp_c", "min_temp_c", "max_temp_c", "capacity_boxes"])]
