from datetime import date
from django.conf import settings
from django.db import models
from audit.context import audit_ctx
from farm.utils import monday, next_code, week_day, week_label

CURRENCIES = [("USD", "USD"), ("EUR", "EUR"), ("GBP", "GBP"), ("KES", "KES")]
INCOTERMS = [(i, i) for i in ("FOB", "FCA", "CIP", "CIF", "DAP", "EXW")]

class Customer(models.Model):
    PREFIX = "CUS"
    TYPES = [("WHOLESALER", "Wholesaler"), ("RETAILER", "Retailer / supermarket"), ("AUCTION", "Auction"), ("FLORIST", "Florist / event")]
    LIST = ["code", "name", "customer_type", "contact_person", "phone", "country", "currency", "payment_terms_days"]
    code = models.CharField(max_length=20, unique=True, blank=True)
    name = models.CharField(max_length=120)
    customer_type = models.CharField(max_length=12, choices=TYPES, default="WHOLESALER")
    contact_person = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    billing_address = models.TextField(blank=True)
    delivery_address = models.TextField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    country = models.CharField(max_length=60, blank=True)
    tax_pin = models.CharField("Tax / VAT number", max_length=40, blank=True)
    currency = models.CharField(max_length=3, choices=CURRENCIES, default="USD")
    payment_terms_days = models.PositiveIntegerField(default=30)
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    incoterm = models.CharField(max_length=3, choices=INCOTERMS, default="FOB")
    preferred_box_type = models.CharField(max_length=2, choices=[("QB", "Quarter"), ("HB", "Half"), ("FB", "Full")], default="HB")
    packing_notes = models.TextField("Packing & labelling requirements", blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    def save(self, *a, **kw):
        if not self.code: self.code = next_code(Customer, self.PREFIX)
        super().save(*a, **kw)
    def __str__(self): return f"{self.name}"

class Order(models.Model):
    PREFIX = "ORD"
    STATUSES = [("DRAFT", "Draft"), ("CONFIRMED", "Confirmed"), ("ALLOCATED", "Fully allocated"), ("SHIPPED", "Shipped"), ("CANCELLED", "Cancelled")]
    LIST = ["code", "customer", "status", "requested_delivery", "week_start", "destination", "incoterm", "customer_po"]
    code = models.CharField(max_length=20, unique=True, blank=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="orders")
    customer_po = models.CharField("Customer PO number", max_length=40, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="DRAFT")
    order_date = models.DateField(default=date.today)
    week_start = models.DateField("Delivery week (Monday)", null=True, blank=True)
    requested_delivery = models.DateField("Delivery date", null=True, blank=True)
    destination = models.CharField("Destination (airport / city)", max_length=80, blank=True)
    incoterm = models.CharField(max_length=3, choices=INCOTERMS, blank=True)
    currency = models.CharField(max_length=3, choices=CURRENCIES, blank=True)
    delivery_instructions = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    standing_order = models.ForeignKey("sales.StandingOrder", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders", editable=False)
    def save(self, *a, **kw):
        if not self.code: self.code = next_code(Order, self.PREFIX)
        if self.requested_delivery: self.week_start = self.requested_delivery
        if self.week_start: self.week_start = monday(self.week_start)
        self.incoterm = self.incoterm or self.customer.incoterm
        self.currency = self.currency or self.customer.currency
        super().save(*a, **kw)
    @property
    def week_label(self): return f"{week_label(self.week_start)} · day not set" if self.week_start else ""
    @property
    def delivery_label(self):
        """'Week 45 · Day 2' (Day 1 = Monday)."""
        d = self.requested_delivery
        return week_day(d) if d else self.week_label
    @property
    def days_to_delivery(self): return (self.requested_delivery - date.today()).days if self.requested_delivery else None
    @property
    def boxes_ordered(self): return sum(l.boxes_ordered for l in self.lines.all())
    @property
    def boxes_allocated(self): return self.boxes.count()
    @property
    def pct(self):
        b = self.boxes_ordered
        return min(100, int(self.boxes_allocated * 100 / b)) if b else 0
    @property
    def total_value(self): return sum(l.value for l in self.lines.all())

    def auto_allocate(self, user):
        """Fill each line with the oldest matching boxes (FIFO) from the cold store."""
        from packhouse.models import Box
        n = 0
        for line in self.lines.select_related("variety", "grade"):
            need = line.boxes_ordered - line.allocated
            if need <= 0: continue
            boxes = Box.objects.filter(status="COLD_ROOM", order_line__isnull=True, grading__grade=line.grade,
                                       grading__receiving__harvest__planting__variety=line.variety).order_by("stored_at")[:need]
            for b in boxes:
                b.order, b.order_line = self, line
                b.move("ALLOCATED", user, f"Allocated to {self.code}")
                n += 1
        self.refresh_status(user)
        return n

    def refresh_status(self, user=None):
        """Keep Confirmed / Fully allocated in step with the boxes actually allocated."""
        lines = list(self.lines.all())
        done = bool(lines) and all(l.allocated >= l.boxes_ordered for l in lines)
        new = "ALLOCATED" if done and self.status in ("DRAFT", "CONFIRMED") else "CONFIRMED" if not done and self.status == "ALLOCATED" else self.status
        if new != self.status:
            self.status = new
            with audit_ctx(user, "Allocation changed"): self.save()
    def __str__(self): return f"{self.code} · {self.customer}"

class OrderLine(models.Model):
    LIST = ["order", "variety", "grade", "stem_length_cm", "boxes_ordered", "bunches_per_box", "stems_per_bunch", "price_per_stem"]
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    variety = models.ForeignKey("farm.Variety", on_delete=models.PROTECT)
    grade = models.ForeignKey("farm.Grade", on_delete=models.PROTECT)
    stem_length_cm = models.PositiveIntegerField(default=50)
    boxes_ordered = models.PositiveIntegerField(default=1)
    bunches_per_box = models.PositiveIntegerField(default=10)
    stems_per_bunch = models.PositiveIntegerField(default=10)
    price_per_stem = models.DecimalField(max_digits=8, decimal_places=3, default=0)
    @property
    def allocated(self): return self.allocated_boxes.count()
    @property
    def pct(self): return min(100, int(self.allocated * 100 / self.boxes_ordered)) if self.boxes_ordered else 0
    @property
    def stems(self): return self.boxes_ordered * self.bunches_per_box * self.stems_per_bunch
    @property
    def value(self): return self.stems * self.price_per_stem
    def __str__(self): return f"{self.order.code} · {self.variety} {self.grade} ×{self.boxes_ordered}"

Customer.SECTIONS = [("Who they are", ["name", "customer_type", "is_active", "contact_person", "email", "phone"]),
                     ("Addresses", ["billing_address", "delivery_address", "city", "country"]),
                     ("Commercial terms", ["tax_pin", "currency", "payment_terms_days", "credit_limit", "incoterm"]),
                     ("Packing", ["preferred_box_type", "packing_notes"])]


# ---------------- price lists ----------------
class PriceList(models.Model):
    """Prices per stem by variety (optionally grade and stem length) for a customer, a customer type or everyone, for a run of weeks.
    The most specific list wins: customer > customer type > everyone; then the latest start."""
    LIST = ["name", "customer", "customer_type", "currency", "valid_from", "valid_to", "is_active"]
    name = models.CharField(max_length=120)
    customer = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.CASCADE, related_name="price_lists", help_text="Leave empty for a list that applies to everyone (or to a customer type).")
    customer_type = models.CharField(max_length=12, choices=Customer.TYPES, blank=True, help_text="Used when no customer is set.")
    currency = models.CharField(max_length=3, choices=CURRENCIES, default="USD")
    valid_from = models.DateField("Valid from (week)", null=True, blank=True)
    valid_to = models.DateField("Valid to (week)", null=True, blank=True)
    is_active = models.BooleanField(default=True)
    notes = models.CharField(max_length=200, blank=True)
    class Meta: ordering = ["name"]
    @property
    def applies_to(self):
        return str(self.customer) if self.customer_id else (f"{dict(Customer.TYPES).get(self.customer_type, self.customer_type)} customers" if self.customer_type else "Everyone")
    def __str__(self): return self.name

class PriceListItem(models.Model):
    price_list = models.ForeignKey(PriceList, on_delete=models.CASCADE, related_name="items")
    variety = models.ForeignKey("farm.Variety", on_delete=models.CASCADE)
    grade = models.ForeignKey("farm.Grade", null=True, blank=True, on_delete=models.CASCADE, help_text="Empty = any grade")
    stem_length_cm = models.PositiveIntegerField(null=True, blank=True, help_text="Empty = any length")
    price_per_stem = models.DecimalField(max_digits=8, decimal_places=3)
    class Meta: ordering = ["variety__name", "grade__name", "stem_length_cm"]
    def __str__(self): return f"{self.price_list} · {self.variety} {self.grade or 'any grade'} {self.stem_length_cm or ''} = {self.price_per_stem}"

# ---------------- standing orders ----------------
class StandingOrder(models.Model):
    """A repeat order: the same lines every week (or every N weeks) on a fixed day. Orders are generated a few weeks ahead."""
    PREFIX = "SO"
    LIST = ["code", "customer", "day_no", "every_weeks", "first_week", "last_week", "is_active"]
    DAYS = [(i, f"Day {i} · {n}") for i, n in enumerate(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], 1)]
    code = models.CharField(max_length=20, unique=True, blank=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="standing_orders")
    day_no = models.PositiveSmallIntegerField("Delivery day", choices=DAYS, default=1)
    every_weeks = models.PositiveSmallIntegerField("Every N weeks", default=1)
    first_week = models.DateField("First week (Monday)")
    last_week = models.DateField("Last week (Monday)", null=True, blank=True)
    customer_po = models.CharField("Customer PO", max_length=40, blank=True, help_text="{week} is replaced by the week number, e.g. PO-{week}")
    destination = models.CharField(max_length=80, blank=True)
    delivery_instructions = models.TextField(blank=True)
    order_status = models.CharField("Orders are created as", max_length=10, choices=[("CONFIRMED", "Confirmed"), ("DRAFT", "Draft")], default="CONFIRMED")
    is_active = models.BooleanField("Active", default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ["customer__name", "day_no"]
    def save(self, *a, **kw):
        if not self.code: self.code = next_code(StandingOrder, self.PREFIX)
        self.first_week = monday(self.first_week)
        if self.last_week: self.last_week = monday(self.last_week)
        super().save(*a, **kw)
    def due_in(self, week):
        """True if this standing order delivers in the week starting `week` (a Monday)."""
        if week < self.first_week or (self.last_week and week > self.last_week): return False
        return ((week - self.first_week).days // 7) % max(self.every_weeks, 1) == 0
    @property
    def boxes(self): return sum(l.boxes for l in self.lines.all())
    @property
    def schedule_label(self):
        e = "every week" if self.every_weeks == 1 else f"every {self.every_weeks} weeks"
        return f"Day {self.day_no}, {e}"
    def __str__(self): return f"{self.code} · {self.customer}"

class StandingOrderLine(models.Model):
    standing_order = models.ForeignKey(StandingOrder, on_delete=models.CASCADE, related_name="lines")
    variety = models.ForeignKey("farm.Variety", on_delete=models.PROTECT)
    grade = models.ForeignKey("farm.Grade", on_delete=models.PROTECT)
    boxes = models.PositiveIntegerField(default=1)
    stem_length_cm = models.PositiveIntegerField(null=True, blank=True)
    bunches_per_box = models.PositiveIntegerField(default=10)
    price_per_stem = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True, help_text="Empty = take it from the price list")
    def __str__(self): return f"{self.standing_order.code} · {self.variety} {self.grade} ×{self.boxes}"
