"""Planning calendar: everything that is planned or happened, by week (rows) and day number (columns, Day 1 = Monday)."""
from collections import defaultdict
from datetime import date, timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, F, Sum
from django.shortcuts import render
from farm.utils import DAY_NAMES, monday, nearest_week, week_day, week_label

# key, label, permission, colour
LAYERS = [
    ("deliveries", "Order deliveries", "sales.view_order", "#c23a6b"),
    ("shipments", "Shipments (departures)", "exports.view_shipment", "#7a3fb0"),
    ("harvests", "Harvested batches", "production.view_harvest", "#1f7a4d"),
    ("harvest_plan", "Harvest due (batches ahead)", "production.view_harvest", "#5c8a2e"),
    ("packed", "Packed boxes", "packhouse.view_box", "#2f6db0"),
    ("forecast", "Harvest forecast (per week)", "production.view_harvestforecast", "#5c8a2e"),
    ("plantings", "Planting and first harvest", "production.view_planting", "#a8660b"),
    ("treatments", "Treatments and pre-harvest intervals", "production.view_croptreatment", "#9b1c1c"),
]

def build_calendar(u, start, n, on, variety=""):
    """Calendar data shared by the web page and the desktop API: (grid of weeks with Day 1-7 events, weeks)."""
    end = start + timedelta(weeks=n) - timedelta(days=1)
    colour = {l[0]: l[3] for l in LAYERS}
    day_ev, week_ev = defaultdict(list), defaultdict(list)
    def add(d, kind, text, url="", sub=""):
        day_ev[d].append({"kind": kind, "text": text, "url": url, "sub": sub, "c": colour[kind]})

    if "deliveries" in on:
        from sales.models import Order
        qs = Order.objects.exclude(status="CANCELLED").filter(week_start__range=(start, end)).select_related("customer").prefetch_related("lines", "boxes")
        if variety: qs = qs.filter(lines__variety_id=variety).distinct()
        for o in qs.order_by("customer__name"):
            boxes = sum(l.boxes_ordered for l in o.lines.all()); alloc = len(o.boxes.all())
            sub = f"{boxes} boxes · {alloc} allocated" + (f" · {o.destination}" if o.destination else "")
            if o.requested_delivery: add(o.requested_delivery, "deliveries", f"{o.customer.name}", f"/order/{o.pk}/", f"{o.code} · {sub}")
            else: week_ev[o.week_start].append({"kind": "deliveries", "text": f"{o.customer.name} (no day)", "url": f"/order/{o.pk}/", "sub": sub, "c": colour["deliveries"]})
    if "shipments" in on:
        from exports.models import Shipment
        from django.utils import timezone
        for s in Shipment.objects.filter(etd__date__range=(start, end)).select_related("customer").annotate(nb=Count("boxes")):
            t = timezone.localtime(s.etd)
            add(t.date(), "shipments", f"{s.code} {t:%H:%M}", f"/shipment/{s.pk}/packing-list/", f"{s.customer or ''} · {s.airline} {s.flight_no} · {s.nb} boxes".strip(" ·"))
    if "harvests" in on:
        from production.models import Harvest
        qs = Harvest.objects.filter(harvested_on__range=(start, end))
        if variety: qs = qs.filter(planting__variety_id=variety)
        for r in qs.values("harvested_on", "planting__variety__name").annotate(t=Sum("stems"), n=Count("pk")).order_by("harvested_on", "-t"):
            add(r["harvested_on"], "harvests", f"{r['planting__variety__name']}: {r['t']:,} cut", f"/harvest/?day={r['harvested_on'].isoformat()}",
                f"{r['n']} batch{'es' if r['n'] != 1 else ''}")
    if "harvest_plan" in on:
        from production.harvest_plan import plan_range
        for d, x in sorted(plan_range(max(start, date.today()), end).items()):
            add(d, "harvest_plan", f"{x['plantings']} planting{'s' if x['plantings'] != 1 else ''} due", f"/harvest/?day={d.isoformat()}", f"about {x['stems']:,} stems")
    if "packed" in on:
        from packhouse.models import Box
        from django.db.models.functions import TruncDate
        qs = Box.objects.filter(created_at__date__range=(start, end))
        if variety: qs = qs.filter(grading__receiving__harvest__planting__variety_id=variety)
        for r in qs.annotate(d=TruncDate("created_at")).values("d", "grading__receiving__harvest__planting__variety__name").annotate(n=Count("pk")).order_by("d", "-n"):
            add(r["d"], "packed", f"{r['grading__receiving__harvest__planting__variety__name']}: {r['n']} boxes", "/m/packhouse.box/")
    if "plantings" in on:
        from production.models import Planting
        qs = Planting.objects.select_related("variety", "block")
        if variety: qs = qs.filter(variety_id=variety)
        for p in qs.filter(planted_on__range=(start, end)):
            add(p.planted_on, "plantings", f"Plant {p.code}", f"/m/production.planting/{p.pk}/edit/", f"{p.variety} · {p.block} · {p.plants_count:,} plants")
        for p in qs.exclude(stage="RETIRED"):
            if start <= p.first_harvest_date <= end:
                add(p.first_harvest_date, "plantings", f"Harvest starts {p.code}", "/forecast/", f"{p.variety} · {p.block}")
    if "treatments" in on:
        from production.models import CropTreatment
        qs = CropTreatment.objects.select_related("planting__block", "planting__variety")
        if variety: qs = qs.filter(planting__variety_id=variety)
        for t in qs.filter(applied_on__range=(start - timedelta(days=60), end)):
            if start <= t.applied_on <= end:
                add(t.applied_on, "treatments", f"{t.get_kind_display()}: {t.product or t.planting.code}", f"/m/production.croptreatment/{t.pk}/edit/",
                    f"{t.planting.code} · {t.planting.block}" + (f" · PHI {t.pre_harvest_interval_days} d" if t.pre_harvest_interval_days else ""))
            if t.pre_harvest_interval_days and start <= t.safe_from <= end:
                add(t.safe_from, "treatments", f"Safe to harvest {t.planting.code}", "", f"after {t.product or t.get_kind_display()}")

    weeks = [start + timedelta(weeks=i) for i in range(n)]
    summary = {}
    if "forecast" in on or "deliveries" in on:
        from sales.availability import matrix
        _, rows, totals = matrix(start, 0, n - 1)
        vname = None
        if variety:
            from farm.models import Variety
            vname = Variety.objects.filter(pk=variety).values_list("name", flat=True).first()
            rows = [r for r in rows if r["name"] == vname]
            totals = [{k: sum(r["cells"][i][k] for r in rows) for k in ("forecast", "gross", "actual", "booked", "open")} for i in range(len(weeks))]
        for i, w in enumerate(weeks):
            top = sorted(((r["name"], r["cells"][i]["forecast"]) for r in rows if r["cells"][i]["forecast"]), key=lambda x: -x[1])[:4]
            summary[w] = {**totals[i], "top": top}

    today = date.today()
    grid = []
    for w in weeks:
        days = []
        for i in range(7):
            d = w + timedelta(days=i)
            ev = day_ev.get(d, [])
            days.append({"d": d, "n": i + 1, "ev": ev[:7], "more": ev[7:], "today": d == today, "past": d < today})
        grid.append({"w": w, "label": week_label(w), "days": days, "sum": summary.get(w), "undated": week_ev.get(w, []), "now": w == monday(today)})
    return grid, weeks

@login_required
def calendar(request):
    u = request.user
    layers = [l for l in LAYERS if u.has_perm(l[2])]
    if not layers: raise PermissionDenied
    g = request.GET
    try: start = monday(date.fromisoformat(g["start"]))
    except (KeyError, ValueError): start = monday(date.today()) - timedelta(weeks=1)
    if g.get("wk", "").isdigit():
        try: start = monday(nearest_week(g["wk"]))
        except ValueError as e: messages.error(request, str(e))
    n = min(max(int(g["weeks"]) if g.get("weeks", "").isdigit() else 6, 1), 13)
    on = set(g.getlist("show")) if "filtered" in g else {l[0] for l in layers}
    on &= {l[0] for l in layers}
    variety = g.get("variety", "") if g.get("variety", "").isdigit() else ""
    grid, weeks = build_calendar(u, start, n, on, variety)
    today = date.today()
    from farm.models import Variety
    return render(request, "calendar.html", {
        "grid": grid, "layers": [(k, n_, c, k in on) for k, n_, _, c in layers], "show_forecast": "forecast" in on, "days": [(i + 1, DAY_NAMES[i]) for i in range(7)],
        "start": start, "n": n, "prev": start - timedelta(weeks=n), "next": start + timedelta(weeks=n), "this": monday(today) - timedelta(weeks=1),
        "title": f"{week_label(weeks[0], year=True)} to {week_label(weeks[-1], year=True)}", "today_label": week_day(today),
        "varieties": Variety.objects.order_by("name").values_list("pk", "name"), "variety": variety,
        "can_order": u.has_perm("sales.add_order"), "can_harvest": u.has_perm("production.add_harvest")})
