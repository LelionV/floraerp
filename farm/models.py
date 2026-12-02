from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

class Site(models.Model):
    name = models.CharField(max_length=80, unique=True)
    location = models.CharField(max_length=120, blank=True)
    def __str__(self): return self.name

class Farm(models.Model):
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="farms")
    name = models.CharField(max_length=80)
    area_ha = models.DecimalField("Area (ha)", max_digits=8, decimal_places=2, default=0)
    def __str__(self): return f"{self.name} ({self.site})"

class Block(models.Model):
    STRUCTURES = [("GREENHOUSE", "Greenhouse"), ("TUNNEL", "Tunnel"), ("SHADENET", "Shade net"), ("OPEN", "Open field")]
    LIST = ["code", "farm", "structure", "area_m2"]
    farm = models.ForeignKey(Farm, on_delete=models.PROTECT, related_name="blocks")
    code = models.CharField(max_length=20, unique=True)
    structure = models.CharField(max_length=12, choices=STRUCTURES, default="GREENHOUSE")
    area_m2 = models.PositiveIntegerField("Area (m²)", default=0)
    def __str__(self): return self.code

class PlantSpecies(models.Model):
    CATEGORIES = [("CUT", "Cut flower"), ("FOLIAGE", "Foliage / filler"), ("POTTED", "Potted / ornamental"),
                  ("SUMMER", "Summer flower"), ("CUTTING", "Cuttings / propagation")]
    common_name = models.CharField(max_length=80, unique=True)
    botanical_name = models.CharField(max_length=120, blank=True)
    category = models.CharField(max_length=10, choices=CATEGORIES, default="CUT")
    class Meta: verbose_name_plural = "plant species"
    def __str__(self): return self.common_name

class Variety(models.Model):
    LIST = ["name", "species", "colour", "reject_rate_pct", "days_to_harvest", "stems_per_plant_per_week", "harvest_interval_days"]
    species = models.ForeignKey(PlantSpecies, null=True, blank=True, on_delete=models.SET_NULL, related_name="varieties")
    name = models.CharField(max_length=80, unique=True)
    colour = models.CharField(max_length=40, blank=True)
    stem_length_min_cm = models.PositiveIntegerField(default=40)
    stem_length_max_cm = models.PositiveIntegerField(default=80)
    vase_life_days = models.PositiveIntegerField(default=10)
    stems_per_bunch = models.PositiveIntegerField(default=10)
    days_to_harvest = models.PositiveIntegerField("Days planting to first harvest", default=90)
    reject_rate_pct = models.DecimalField("Reject rate %", max_digits=5, decimal_places=2, default=10, validators=[MinValueValidator(0), MaxValueValidator(99)],
                                          help_text="Share of stems cut that are expected to be rejected at grading. Used in the forecast, not to add plants.")
    harvest_period_weeks = models.PositiveIntegerField("Harvest period (weeks)", default=26)
    stems_per_plant_per_week = models.DecimalField(max_digits=5, decimal_places=2, default=0.25)
    ramp_weeks = models.PositiveIntegerField("Ramp-up / ramp-down weeks", default=2)
    harvest_interval_days = models.PositiveIntegerField("Harvest every N days", default=1, validators=[MinValueValidator(1), MaxValueValidator(30)],
                                                        help_text="1 = cut every day, 2 = every other day, 3 = every third day ...")
    class Meta: verbose_name_plural = "varieties"
    def __str__(self): return self.name

class Grade(models.Model):
    name = models.CharField(max_length=40, unique=True)
    min_stem_length_cm = models.PositiveIntegerField(default=0)
    min_stem_weight_g = models.PositiveBigIntegerField(default=0)
    def __str__(self): return self.name

class RejectReason(models.Model):
    name = models.CharField(max_length=80, unique=True)
    def __str__(self): return self.name

Variety.SECTIONS = [("Plant", ["species", "name", "colour"]), ("Stem and vase life", ["stem_length_min_cm", "stem_length_max_cm", "stems_per_bunch", "vase_life_days"]),
                    ("Production planning", ["reject_rate_pct", "days_to_harvest", "stems_per_plant_per_week", "harvest_period_weeks", "ramp_weeks", "harvest_interval_days"])]

class VarietyGrade(models.Model):
    """Expected grade mix of a variety: the share of its sellable stems (after rejects) that falls in each grade."""
    variety = models.ForeignKey(Variety, on_delete=models.CASCADE, related_name="grade_mix")
    grade = models.ForeignKey(Grade, on_delete=models.CASCADE, related_name="variety_mix")
    share_pct = models.DecimalField("Share of sellable stems %", max_digits=5, decimal_places=1, validators=[MinValueValidator(0), MaxValueValidator(100)])
    class Meta:
        unique_together = ("variety", "grade")
        ordering = ["variety__name", "-share_pct"]
    def __str__(self): return f"{self.variety} · {self.grade} {self.share_pct}%"
