from django.db import models
from farm.utils import next_code

class Shipment(models.Model):
    PREFIX = "SH"
    STATUSES = [("PLANNED", "Planned"), ("LOADED", "Loaded"), ("DISPATCHED", "Dispatched")]
    LIST = ["code", "customer", "destination", "airline", "flight_no", "awb", "etd", "status"]
    code = models.CharField(max_length=20, unique=True, blank=True)
    customer = models.ForeignKey("sales.Customer", null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=STATUSES, default="PLANNED")
    destination = models.CharField(max_length=80, blank=True)
    airline = models.CharField(max_length=60, blank=True)
    flight_no = models.CharField(max_length=20, blank=True)
    awb = models.CharField("AWB", max_length=30, blank=True)
    etd = models.DateTimeField("Planned departure", null=True, blank=True)
    phytosanitary_no = models.CharField(max_length=40, blank=True)
    export_permit_no = models.CharField(max_length=40, blank=True)
    vehicle_reg = models.CharField("Truck registration", max_length=20, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    def save(self, *a, **kw):
        if not self.code: self.code = next_code(Shipment, self.PREFIX)
        super().save(*a, **kw)
    def __str__(self): return self.code

Shipment.SECTIONS = [("Consignee", ["customer", "destination"]), ("Flight", ["airline", "flight_no", "awb", "etd", "status"]),
                     ("Documents and transport", ["phytosanitary_no", "export_permit_no", "vehicle_reg", "dispatched_at"]), ("Notes", ["notes"])]
