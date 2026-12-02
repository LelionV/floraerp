"""Daily harvest plan. A planting is cut in batches every N days (variety or planting setting), not once a week.
Next due = last batch day + N (or the first harvest day when nothing has been cut yet).
Expected stems for a batch = the week's forecast spread over 7 days × the days since the last batch."""
from datetime import timedelta
from django.db.models import Max, Sum
from farm.utils import monday

def _window(p):
    first = p.first_harvest_date
    return first, first + timedelta(weeks=p.variety.harvest_period_weeks) - timedelta(days=1)

def daily_rate(p, day, forecast=None):
    """Stems a planting builds up per day in the week of `day`."""
    from .models import HarvestForecast
    wk = monday(day)
    f = forecast.get((p.pk, wk)) if forecast is not None else HarvestForecast.objects.filter(planting=p, week_start=wk).aggregate(t=Sum("expected_stems"))["t"]
    return (f or 0) / 7

def _forecast_map(plantings, start, end):
    from .models import HarvestForecast
    return {(r["planting"], r["week_start"]): r["t"] for r in HarvestForecast.objects.filter(planting__in=plantings, week_start__range=(monday(start), end))
            .values("planting", "week_start").annotate(t=Sum("expected_stems"))}

def due_days(p, start, end, last=None):
    """The days from start to end on which planting p is due a batch, following its interval from the last cut."""
    first, stop = _window(p)
    n = p.interval
    nxt = (last + timedelta(days=n)) if last else first
    while nxt < start: nxt += timedelta(days=n)            # missed days roll forward, still on the planting's rhythm
    out = []
    while nxt <= end:
        if first <= nxt <= stop: out.append(nxt)
        nxt += timedelta(days=n)
    return out

def plan_for_day(day):
    """Every active planting that is in harvest on `day`: whether it is due, overdue or not yet, what it should give and what was cut."""
    from .models import Harvest, Planting
    qs = list(Planting.objects.exclude(stage="RETIRED").select_related("variety", "block"))
    qs = [p for p in qs if _window(p)[0] <= day <= _window(p)[1] + timedelta(days=p.interval)]
    fc = _forecast_map(qs, day - timedelta(days=31), day)
    before = dict(Harvest.objects.filter(planting__in=qs, harvested_on__lt=day).values_list("planting").annotate(m=Max("harvested_on")))
    today = {}
    for h in Harvest.objects.filter(planting__in=qs, harvested_on=day).order_by("pk"): today.setdefault(h.planting_id, []).append(h)
    rows = []
    for p in qs:
        last, n = before.get(p.pk), p.interval
        due_on = (last + timedelta(days=n)) if last else p.first_harvest_date
        since = (day - last).days if last else n
        expected = round(daily_rate(p, day, fc) * max(since, 1))
        cut = today.get(p.pk, [])
        late = (day - due_on).days
        status = "done" if cut else "overdue" if late > 0 else "due" if late == 0 else "not_due"
        rows.append({"p": p, "last": last, "due_on": due_on, "late": late, "interval": n, "expected": expected, "batches": cut,
                     "cut": sum(h.stems for h in cut), "status": status})
    order = {"overdue": 0, "due": 1, "done": 2, "not_due": 3}
    return sorted(rows, key=lambda r: (order[r["status"]], r["p"].variety.name, r["p"].code))

def plan_range(start, end):
    """{day: {"plantings": n due, "stems": expected}} for future days, from each planting's last batch and interval."""
    from .models import Harvest, Planting
    qs = list(Planting.objects.exclude(stage="RETIRED").select_related("variety"))
    fc = _forecast_map(qs, start, end)
    last = dict(Harvest.objects.filter(planting__in=qs, harvested_on__lt=start).values_list("planting").annotate(m=Max("harvested_on")))
    out = {}
    for p in qs:
        prev = last.get(p.pk)
        for d in due_days(p, start, end, prev):
            since = (d - prev).days if prev else p.interval
            o = out.setdefault(d, {"plantings": 0, "stems": 0})
            o["plantings"] += 1; o["stems"] += round(daily_rate(p, d, fc) * max(since, 1))
            prev = d
    return out


def week_strip(day, today):
    """Day 1-7 of the week of `day`: batches and stems cut on past days, plantings due and stems expected on future days."""
    from farm.utils import DAY_NAMES
    from .models import Harvest
    w = monday(day)
    future = plan_range(max(today + timedelta(days=1), w), w + timedelta(days=6))
    done = {}
    for h in Harvest.objects.filter(harvested_on__range=(w, w + timedelta(days=6))).values("harvested_on", "stems"):
        x = done.setdefault(h["harvested_on"], [0, 0]); x[0] += 1; x[1] += h["stems"]
    out = []
    for i in range(7):
        d = w + timedelta(days=i)
        b, st = done.get(d, [0, 0])
        out.append({"d": d, "n": i + 1, "name": DAY_NAMES[i][:3], "batches": b, "stems": st,
                    "due": future.get(d, {}).get("plantings", 0) if d > today else None, "expected": future.get(d, {}).get("stems", 0) if d > today else None,
                    "on": d == day, "today": d == today})
    return out

def recent_batches(today, days=14, limit=60):
    """Batches of the last `days` days with how much is at the packhouse, still to pack and boxed."""
    from .harvesting import unpacked
    from .models import Harvest
    out = []
    for h in (Harvest.objects.filter(harvested_on__gte=today - timedelta(days=days)).select_related("planting__variety", "planting__block")
              .prefetch_related("receipts__gradings__boxes").order_by("-harvested_on", "-pk")[:limit]):
        left = unpacked(h)
        out.append({"h": h, "left": left, "boxes": sum(len(g.boxes.all()) for r in h.receipts.all() for g in r.gradings.all()), "received": h.stems - left})
    return out
