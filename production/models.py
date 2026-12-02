from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from farm.utils import week_day, week_label

class Planting(models.Model):
    STAGES = [("PROPAGATION", "Propagation"), ("VEGETATIVE", "Vegetative"), ("FLOWERING", "Flowering"),
              ("HARVESTING", "Harvesting"), ("RETIRED", "Retired")]
    LIST = ["code", "block", "variety", "plants_required", "planted_on", "first_harvest_date", "stage"]
    code = models.CharField(max_length=30, unique=True)
    block = models.ForeignKey("farm.Block", on_delete=models.PROTECT, related_name="plantings")
    variety = models.ForeignKey("farm.Variety", on_delete=models.PROTECT, related_name="plantings")
    bed_reference = models.CharField(max_length=40, blank=True)
    plants_required = models.PositiveIntegerField("Plants", default=0, help_text="Plants in this planting. No buffer is added: 200 means 200.")
    plants_count = models.PositiveIntegerField("Plants planted", default=0, editable=False)   # same as plants_required (kept for older data and reports)
    propagation_source = models.CharField("Source (supplier / mother block / tissue culture)", max_length=120, blank=True)
    planted_on = models.DateField()
    expected_first_harvest = models.DateField(null=True, blank=True)
    stage = models.CharField(max_length=12, choices=STAGES, default="VEGETATIVE")
    harvest_interval_days = models.PositiveIntegerField("Harvest every N days", null=True, blank=True, help_text="Leave empty to use the variety's setting.")
    notes = models.TextField(blank=True)
    @property
    def interval(self): return self.harvest_interval_days or self.variety.harvest_interval_days or 1
    def save(self, *a, **kw):
        if self.plants_required: self.plants_count = self.plants_required       # planted as entered; rejects are forecast per stem, not added as plants
        super().save(*a, **kw)
    @property
    def buffer_plants(self): return 0
    @property
    def productive_plants(self): return self.plants_required or self.plants_count
    @property
    def first_harvest_date(self): return self.expected_first_harvest or self.planted_on + timedelta(days=self.variety.days_to_harvest)
    def __str__(self): return self.code

class CropTreatment(models.Model):
    KINDS = [("FERTIGATION", "Fertigation"), ("FUNGICIDE", "Fungicide"), ("INSECTICIDE", "Insecticide"),
             ("PRUNING", "Pruning / disbudding"), ("SCOUTING", "Pest & disease scouting"), ("OTHER", "Other")]
    LIST = ["planting", "kind", "product", "dose", "applied_on", "pre_harvest_interval_days", "applied_by"]
    planting = models.ForeignKey(Planting, on_delete=models.CASCADE, related_name="treatments")
    kind = models.CharField(max_length=12, choices=KINDS)
    product = models.CharField(max_length=120, blank=True)
    dose = models.CharField(max_length=60, blank=True)
    applied_on = models.DateField()
    pre_harvest_interval_days = models.PositiveIntegerField(default=0)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    notes = models.TextField(blank=True)
    @property
    def safe_from(self): return self.applied_on + timedelta(days=self.pre_harvest_interval_days)
    def __str__(self): return f"{self.get_kind_display()} · {self.planting} · {self.applied_on}"

class Harvest(models.Model):
    """One harvest batch: a cut of one planting on one day. A planting can give several batches a day."""
    LIST = ["batch_code", "planting", "harvested_on", "stems", "recorded_by"]
    planting = models.ForeignKey(Planting, on_delete=models.PROTECT, related_name="harvests")
    harvested_on = models.DateField("Harvest day")
    batch_code = models.CharField("Batch", max_length=24, blank=True, db_index=True, editable=False)
    stems = models.PositiveIntegerField()
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    client_ref = models.CharField(max_length=60, blank=True, db_index=True, editable=False)   # set by the phone app so a resent batch is not saved twice
    def clean(self):
        if self.planting_id and self.harvested_on:
            for t in self.planting.treatments.all():
                if t.applied_on <= self.harvested_on < t.safe_from:
                    raise ValidationError(f"{self.planting} is inside the pre-harvest interval for {t.product or t.get_kind_display()} until {week_day(t.safe_from)}.")
    def save(self, *a, **kw):
        if not self.batch_code: self.batch_code = next_batch_code(self.harvested_on)
        super().save(*a, **kw)
    def __str__(self): return f"{self.batch_code or self.planting} · {self.planting} · {week_day(self.harvested_on, short=True)} · {self.stems} stems"

def next_batch_code(day):
    """HB-26W45-D2-03 = the 3rd harvest batch of Week 45, Day 2, 2026."""
    y, w, d = day.isocalendar()
    prefix = f"HB-{y % 100:02d}W{w:02d}-D{d}-"
    n = Harvest.objects.filter(batch_code__startswith=prefix).count() + 1
    while Harvest.objects.filter(batch_code=f"{prefix}{n:02d}").exists(): n += 1
    return f"{prefix}{n:02d}"

class HarvestForecast(models.Model):
    """Cultivation schedule: stems a planting is expected to give in a given week."""
    LIST = ["planting", "week_start", "expected_stems", "notes"]
    planting = models.ForeignKey(Planting, on_delete=models.CASCADE, related_name="forecasts")
    week_start = models.DateField("Week starting (Monday)")
    expected_stems = models.PositiveIntegerField()
    notes = models.CharField(max_length=160, blank=True)
    auto = models.BooleanField(default=False, editable=False)   # generated from the planting; editing a row makes it manual
    class Meta:
        unique_together = ("planting", "week_start")
        verbose_name = "cultivation schedule entry"
        verbose_name_plural = "cultivation schedule"
        ordering = ["week_start"]
    def save(self, *a, **kw):
        from farm.utils import monday
        self.week_start = monday(self.week_start)
        super().save(*a, **kw)
    def __str__(self): return f"{self.planting} · {week_label(self.week_start)} · {self.expected_stems}"

Planting.SECTIONS = [("Where and what", ["code", "block", "variety", "bed_reference", "plants_required"]), ("Timing", ["planted_on", "expected_first_harvest", "stage", "harvest_interval_days"]),
                     ("Source and notes", ["propagation_source", "notes"])]
