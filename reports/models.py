from django.conf import settings
from django.db import models

class SavedReport(models.Model):
    """A report built with the report builder: a dataset, groupings, numbers, filters and a period."""
    PERIODS = [("this_week", "This week"), ("next_week", "Next week"), ("last_week", "Last week"), ("next_4", "This + next 3 weeks"),
               ("last_4", "Last 4 weeks"), ("next_13", "Next 13 weeks"), ("last_13", "Last 13 weeks"), ("this_year", "This year to date"), ("fixed", "Fixed weeks")]
    SORTS = [("", "By the groupings"), ("desc", "Largest first"), ("asc", "Smallest first")]
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=240, blank=True)
    dataset = models.CharField(max_length=30)
    dimensions = models.JSONField("Group by", default=list, blank=True)
    measures = models.JSONField("Numbers", default=list, blank=True)
    filters = models.JSONField(default=list, blank=True)            # [[dimension, op, value], ...]
    pivot = models.CharField("Spread across columns", max_length=30, blank=True)
    sort = models.CharField(max_length=5, choices=SORTS, blank=True)
    period = models.CharField(max_length=12, choices=PERIODS, default="next_4")
    week_from = models.DateField(null=True, blank=True)
    week_to = models.DateField(null=True, blank=True)
    shared = models.BooleanField("Everyone can use it", default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="saved_reports")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ["name"]
        permissions = [("run_reports", "Can open the reports")]
    def __str__(self): return self.name
