from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from audit.context import audit_ctx
from farm.utils import next_code, week_day

ORDER = ["BOXED", "COLD_ROOM", "ALLOCATED", "SHIPPED", "DISPATCHED"]

class Receiving(models.Model):
    harvest = models.ForeignKey("production.Harvest", on_delete=models.PROTECT, related_name="receipts")
    stems_received = models.PositiveIntegerField()
    stems_rejected = models.PositiveIntegerField(default=0)
    reject_reason = models.ForeignKey("farm.RejectReason", null=True, blank=True, on_delete=models.SET_NULL)
    received_at = models.DateTimeField(auto_now_add=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    client_ref = models.CharField(max_length=60, blank=True, db_index=True, editable=False)   # phone app retry guard
    def __str__(self): return f"Receipt #{self.pk} ({self.stems_received})"

class Grading(models.Model):
    receiving = models.ForeignKey(Receiving, on_delete=models.PROTECT, related_name="gradings")
    grade = models.ForeignKey("farm.Grade", on_delete=models.PROTECT)
    stems = models.PositiveIntegerField()
    def __str__(self): return f"#{self.pk} {self.grade} × {self.stems}"

class Box(models.Model):
    PREFIX = "BX"
    STATES = [(s, s.replace("_", " ").title()) for s in ORDER + ["WRITTEN_OFF"]]
    TYPES = [("QB", "Quarter box"), ("HB", "Half box"), ("FB", "Full box")]
    LIST = ["code", "grading", "box_type", "bunches", "status", "location", "order", "shipment", "label_status"]
    code = models.CharField(max_length=20, unique=True, blank=True)
    grading = models.ForeignKey(Grading, on_delete=models.PROTECT, related_name="boxes")
    box_type = models.CharField(max_length=2, choices=TYPES, default="HB")
    bunches = models.PositiveIntegerField(default=10)
    stems_per_bunch = models.PositiveIntegerField(default=10)
    status = models.CharField(max_length=12, choices=STATES, default="BOXED")
    location = models.ForeignKey("coldstore.StorageLocation", null=True, blank=True, on_delete=models.SET_NULL, related_name="boxes")
    stored_at = models.DateTimeField(null=True, blank=True, editable=False)
    order = models.ForeignKey("sales.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="boxes")
    order_line = models.ForeignKey("sales.OrderLine", null=True, blank=True, on_delete=models.SET_NULL, related_name="allocated_boxes")
    shipment = models.ForeignKey("exports.Shipment", null=True, blank=True, on_delete=models.SET_NULL, related_name="boxes")
    created_at = models.DateTimeField(auto_now_add=True)
    label_printed_at = models.DateTimeField(null=True, blank=True, editable=False)
    label_printed_for = models.CharField(max_length=30, blank=True, editable=False)   # order code on the label when it was printed
    class Meta:
        permissions = [("view_surplus", "Can view cold-store surplus")]
        verbose_name_plural = "boxes"
    def __str__(self): return self.code

    @property
    def stems(self): return self.bunches * self.stems_per_bunch
    @property
    def variety(self): return self.grading.receiving.harvest.planting.variety
    @property
    def days_in_store(self): return (timezone.now() - self.stored_at).days if self.stored_at and self.status == "COLD_ROOM" else None

    def _check_location(self):
        loc = self.location
        if loc:
            if not loc.room.is_active: raise ValueError(f"{loc.room} is not active.")
            if loc.boxes.exclude(pk=self.pk).count() >= loc.capacity_boxes: raise ValueError(f"{loc} is full.")
    def clean(self):
        try: self._check_location()
        except ValueError as e: raise ValidationError({"location": str(e)})

    def save(self, *a, **kw):
        new = self._state.adding
        if not self.code: self.code = next_code(Box, self.PREFIX)
        super().save(*a, **kw)
        if new: BoxEvent.objects.create(box=self, status=self.status, quantity=self.stems)

    def next_status(self):
        if self.status not in ORDER: return None
        i = ORDER.index(self.status)
        return ORDER[i + 1] if i + 1 < len(ORDER) else None

    def move(self, status, user, reason="", client_ref=""):
        if status != self.next_status(): raise ValueError(f"Cannot move {self.status} to {status}.")
        note = str(self.location or "")
        if status == "COLD_ROOM":
            if not self.location_id: raise ValueError("Choose a cold-store location first.")
            self._check_location(); self.stored_at = timezone.now(); note = str(self.location)
        if status == "ALLOCATED" and not self.order_id: raise ValueError("Assign an order to this box first.")
        if status == "SHIPPED":
            if not self.shipment_id: raise ValueError("Assign a shipment to this box first.")
            self.location = None
        self.status = status
        with audit_ctx(user, reason or f"Status changed to {status}"): self.save()
        BoxEvent.objects.create(box=self, status=status, quantity=self.stems, user=user, note=note, client_ref=client_ref)
        if status == "COLD_ROOM" and getattr(settings, "AUTO_ALLOCATE", True):
            from sales.availability import allocate_arrival
            allocate_arrival(self, user)

    def relocate(self, location, user, reason="", client_ref=""):
        """Move a box between cold-store locations without changing its status."""
        if self.status not in ("COLD_ROOM", "ALLOCATED"): raise ValueError("Only boxes in the cold store can be moved between locations.")
        old = str(self.location or "no location")
        self.location = location
        self._check_location()
        with audit_ctx(user, reason or f"Moved from {old}"): self.save()
        BoxEvent.objects.create(box=self, status=self.status, quantity=self.stems, user=user, note=f"{old} → {location}"[:120], client_ref=client_ref)

    def write_off(self, user, reason, client_ref=""):
        """Take a box out of stock for good (damaged, expired, rejected). A reason is required."""
        if not reason: raise ValueError("A reason is required to write a box off.")
        if self.status in ("SHIPPED", "DISPATCHED", "WRITTEN_OFF"): raise ValueError(f"A {self.get_status_display().lower()} box can't be written off.")
        order = self.order
        self.status, self.location, self.order, self.order_line = "WRITTEN_OFF", None, None, None
        with audit_ctx(user, reason): self.save()
        BoxEvent.objects.create(box=self, status="WRITTEN_OFF", quantity=self.stems, user=user, note=f"Written off: {reason}"[:120], client_ref=client_ref)
        if order: order.refresh_status(user)

    @staticmethod
    def _wk(d):
        y, w, _ = d.isocalendar()
        return f"{w:02d}/{y % 100:02d}"
    @property
    def planting_week(self): return self._wk(self.grading.receiving.harvest.planting.planted_on)
    @property
    def harvest_week(self): return self._wk(self.grading.receiving.harvest.harvested_on)
    @property
    def harvest_batch(self): return self.grading.receiving.harvest.batch_code
    @property
    def label_status(self):
        if not self.label_printed_at: return "Not printed"
        return "Printed" if self.label_printed_for == (self.order.code if self.order_id else "") else "Reprint: allocation changed"

    def trace(self):
        g = self.grading; h = g.receiving.harvest; p = h.planting; f = p.block.farm
        rows = [("Box", f"{self.code} ({self.get_box_type_display()})"), ("Shipment", self.shipment), ("Order", self.order),
                ("Cold store", self.location), ("Grade", g.grade), ("Harvest", f"{week_day(h.harvested_on)} · batch {h.batch_code}"),
                ("Block", f"{p.block.code} · {p.block.get_structure_display()}"), ("Planting", f"{p.code} (bed {p.bed_reference or '—'})"),
                ("Variety", p.variety), ("Farm", f.name), ("Site", f.site.name)]
        return [(k, str(v)) for k, v in rows if v]

class BoxEvent(models.Model):
    LIST = ["at", "box", "status", "quantity", "user", "note"]
    box = models.ForeignKey(Box, on_delete=models.CASCADE, related_name="events")
    status = models.CharField(max_length=12)
    quantity = models.PositiveIntegerField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=120, blank=True)
    client_ref = models.CharField(max_length=60, blank=True, db_index=True)   # set by the mobile app so a resent scan is not applied twice
    def __str__(self): return f"{self.box} → {self.status}"

Box.SECTIONS = [("Contents", ["grading", "box_type", "bunches", "stems_per_bunch"]), ("Where it is", ["location", "order", "order_line", "shipment"])]
