"""Harvest forecast: when a planting becomes available and how much it gives, week by week."""
from datetime import timedelta
from farm.utils import monday

def curve(i, n, ramp):
    """Share of full production in harvest week i of n: builds up over `ramp` weeks and tapers off at the end."""
    if not ramp: return 1.0
    return min(1.0, (i + 1) / (ramp + 1), (n - i) / (ramp + 1))

def forecast_planting(p):
    """[(week Monday, stems)] from the planting date, the variety's days to harvest, yield and success rate."""
    v, start = p.variety, monday(p.first_harvest_date)
    base = p.productive_plants * float(v.stems_per_plant_per_week)
    return [(start + timedelta(weeks=i), round(base * curve(i, v.harvest_period_weeks, v.ramp_weeks))) for i in range(v.harvest_period_weeks)]

def rebuild(p):
    """Replace the generated cultivation-schedule rows of a planting. Rows edited by hand are kept as they are."""
    from .models import HarvestForecast
    HarvestForecast.objects.filter(planting=p, auto=True).delete()
    if p.stage == "RETIRED": return 0
    manual = set(HarvestForecast.objects.filter(planting=p).values_list("week_start", flat=True))
    rows = [HarvestForecast(planting=p, week_start=w, expected_stems=s, auto=True) for w, s in forecast_planting(p) if s > 0 and w not in manual]
    HarvestForecast.objects.bulk_create(rows)
    return len(rows)
