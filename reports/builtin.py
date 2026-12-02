"""Ready-made reports. Each one takes a ReportQuery (period + options) and returns a table:
{"headers": [...], "rows": [[...] or {"cells": [...], "bold": True}], "totals": [...], "notes": "...", "sheets": [extra Excel sheets]}.
Dates in the output are shown as week and day numbers (Day 1 = Monday)."""
from collections import defaultdict
from datetime import date, timedelta
from django.conf import settings
from django.db.models import F, Sum
from django.utils import timezone
from farm.utils import DAY_NAMES, monday, week_day, week_label

REPORTS, BY_KEY = [], {}
VARIETY = "grading__receiving__harvest__planting__variety"

def report(key, title, group, perm, description, period="next_4", options=(), uses_period=True):
    def wrap(fn):
        r = {"key": key, "title": title, "group": group, "perm": perm, "description": description, "period": period,
             "options": list(options), "uses_period": uses_period, "fn": fn}
        REPORTS.append(r); BY_KEY[key] = r
        return fn
    return wrap

class ReportQuery:
    def __init__(self, period, opts):
        self.period, self.opts = period, opts
        self.start, self.end, self.weeks = period.start, period.end, period.weeks
    def opt(self, k, default=""): return self.opts.get(k) or default

# ---------- option choices ----------
def _customers(): from sales.models import Customer; return [("", "All customers")] + [(str(c.pk), c.name) for c in Customer.objects.order_by("name")]
def _varieties(): from farm.models import Variety; return [("", "All varieties")] + [(str(v.pk), v.name) for v in Variety.objects.order_by("name")]
MEASURE = ("measure", "Show", lambda: [("stems", "Stems"), ("boxes", "Boxes"), ("value", "Value")])
CUSTOMER = ("customer", "Customer", _customers)
def _grades(): from farm.models import Grade; return [("", "All grades")] + [(str(g.pk), g.name) for g in Grade.objects.order_by("name")]
GRADE_OPT = ("grade", "Grade", _grades)
SPLIT = ("split", "Grades", lambda: [("1", "Show each grade"), ("0", "Varieties only")])
def _vg(l, q):
    """Variety label, with the grade when the report splits by grade."""
    return f"{l.variety.name} · {l.grade.name}" if q.opt("split", "1") == "1" else l.variety.name
VARIETY_OPT = ("variety", "Variety", _varieties)

def pct(a, b): return round(a * 100 / b, 1) if b else 0
def dayname(n): return f"Day {n} · {DAY_NAMES[n - 1][:3]}"

def _lines(q):
    from sales.models import OrderLine
    qs = (OrderLine.objects.exclude(order__status="CANCELLED").filter(order__week_start__range=(q.start, q.end))
          .select_related("order__customer", "variety", "grade"))
    if q.opt("customer").isdigit(): qs = qs.filter(order__customer_id=q.opt("customer"))
    if q.opt("variety").isdigit(): qs = qs.filter(variety_id=q.opt("variety"))
    if q.opt("grade").isdigit(): qs = qs.filter(grade_id=q.opt("grade"))
    return qs

def _measure(l, m):
    return l.boxes_ordered if m == "boxes" else round(float(l.value), 2) if m == "value" else l.stems

# ====================== SALES ======================
@report("bookings_customer_variety", "Varieties booked per customer", "Sales",
        "sales.view_order", "How each variety and grade has been booked by each customer: as a customer × variety grid, week by week, or by delivery day (Day 1–7).",
        options=[MEASURE, ("layout", "Layout", lambda: [("matrix", "Customers × varieties"), ("weekly", "Customer and variety, by week"),
                                                        ("daily", "Customer and variety, by day (Day 1–7)"), ("variety", "Variety, then its customers")]),
                 SPLIT, CUSTOMER, VARIETY_OPT, GRADE_OPT])
def bookings_customer_variety(q):
    m, layout = q.opt("measure", "stems"), q.opt("layout", "matrix")
    unit = {"stems": "stems", "boxes": "boxes", "value": "value"}[m]
    lines = list(_lines(q))
    if layout == "matrix":
        cell, vs, cs = defaultdict(float), {}, {}
        for l in lines:
            k = _vg(l, q); cell[(l.order.customer_id, k)] += _measure(l, m); vs[k] = k; cs[l.order.customer_id] = l.order.customer.name
        vids = sorted(vs, key=lambda i: vs[i]); cids = sorted(cs, key=lambda i: cs[i])
        rows = [[cs[c]] + [_n(cell[(c, v)]) for v in vids] + [_n(sum(cell[(c, v)] for v in vids))] for c in cids]
        totals = ["Total"] + [_n(sum(cell[(c, v)] for c in cids)) for v in vids] + [_n(sum(cell.values()))]
        return {"headers": ["Customer"] + [vs[v] for v in vids] + ["Total"], "rows": rows, "totals": totals,
                "notes": f"{unit.title()} booked, delivery {q.period.label}. Cancelled orders are left out.", "heat": True}
    if layout == "variety":
        by, rows = defaultdict(lambda: defaultdict(lambda: [0, 0, 0.0, set()])), []
        for l in lines:
            a = by[_vg(l, q)][l.order.customer.name]; a[0] += l.boxes_ordered; a[1] += l.stems; a[2] += float(l.value); a[3].add(l.order_id)
        for v in sorted(by):
            tb = sum(a[1] for a in by[v].values())
            rows.append({"cells": [v, "", sum(a[0] for a in by[v].values()), tb, round(sum(a[2] for a in by[v].values()), 2), 100, len(by[v])], "bold": True})
            for c, a in sorted(by[v].items(), key=lambda kv: -kv[1][1]):
                rows.append(["", c, a[0], a[1], round(a[2], 2), pct(a[1], tb), len(a[3])])
        return {"headers": ["Variety · grade" if q.opt("split", "1") == "1" else "Variety", "Customer", "Boxes", "Stems", "Value", "% of variety", "Customers (variety) / orders (customer)"], "rows": rows,
                "totals": ["Total", "", sum(l.boxes_ordered for l in lines), sum(l.stems for l in lines), round(sum(float(l.value) for l in lines), 2), "", ""],
                "notes": f"Each variety with the customers that booked it, largest first. Delivery {q.period.label}."}
    cols = q.weeks if layout == "weekly" else list(range(1, 8))
    key = (lambda l: l.order.week_start) if layout == "weekly" else (lambda l: l.order.requested_delivery.isoweekday() if l.order.requested_delivery else 0)
    if layout == "daily" and any(not l.order.requested_delivery for l in lines): cols = cols + [0]
    cell = defaultdict(float)
    for l in lines: cell[(l.order.customer.name, _vg(l, q), key(l))] += _measure(l, m)
    pairs = sorted({(c, v) for c, v, _ in cell})
    rows, cur = [], None
    for c, v in pairs:
        if c != cur:
            cur = c
            rows.append({"cells": [c, "All varieties"] + [_n(sum(cell[(c, vv, k)] for cc, vv in pairs if cc == c)) for k in cols]
                         + [_n(sum(cell[(c, vv, k)] for cc, vv in pairs if cc == c for k in cols))], "bold": True})
        rows.append(["", v] + [_n(cell[(c, v, k)]) for k in cols] + [_n(sum(cell[(c, v, k)] for k in cols))])
    heads = [week_label(w, year=True) for w in cols] if layout == "weekly" else [dayname(d) if d else "Day not set" for d in cols]
    totals = ["Total", ""] + [_n(sum(cell[(c, v, k)] for c, v in pairs)) for k in cols] + [_n(sum(cell.values()))]
    return {"headers": ["Customer", "Variety · grade" if q.opt("split", "1") == "1" else "Variety"] + heads + ["Total"], "rows": rows, "totals": totals,
            "notes": f"{unit.title()} booked, delivery {q.period.label}." + (" Day columns add up every week in the period." if layout == "daily" and len(q.weeks) > 1 else "")}

def _n(x): return round(x, 2) if isinstance(x, float) and x != int(x) else int(x)

@report("daily_order_load", "Daily order load (Day 1–7)", "Sales", "sales.view_order",
        "Orders, customers, boxes and stems due on each delivery day, so the packhouse can plan the week.", options=[VARIETY_OPT])
def daily_order_load(q):
    agg = defaultdict(lambda: {"orders": set(), "customers": set(), "varieties": set(), "boxes": 0, "stems": 0, "value": 0.0})
    for l in _lines(q):
        d = l.order.requested_delivery
        a = agg[(l.order.week_start, d.isoweekday() if d else 0)]
        a["orders"].add(l.order_id); a["customers"].add(l.order.customer_id); a["varieties"].add(l.variety_id)
        a["boxes"] += l.boxes_ordered; a["stems"] += l.stems; a["value"] += float(l.value)
    rows = []
    for w in q.weeks:
        days = [(d, agg[(w, d)]) for d in range(1, 8)] + ([(0, agg[(w, 0)])] if (w, 0) in agg else [])
        for d, a in days:
            rows.append([week_label(w, year=True), dayname(d) if d else "Day not set", len(a["orders"]), len(a["customers"]), len(a["varieties"]), a["boxes"], a["stems"], round(a["value"], 2)])
        rows.append({"cells": [week_label(w, year=True), "Week total", len({o for d, a in days for o in a["orders"]}), len({c for d, a in days for c in a["customers"]}),
                               len({v for d, a in days for v in a["varieties"]}), sum(a["boxes"] for _, a in days), sum(a["stems"] for _, a in days), round(sum(a["value"] for _, a in days), 2)], "bold": True})
    return {"headers": ["Week", "Day", "Orders", "Customers", "Varieties", "Boxes", "Stems", "Value"], "rows": rows,
            "notes": "Value is in each order's own currency, added together."}

@report("sales_by_customer", "Sales by customer", "Sales", "sales.view_order",
        "Orders, boxes, stems and value per customer, with their share of the total.", period="last_4")
def sales_by_customer(q):
    agg = defaultdict(lambda: {"orders": set(), "boxes": 0, "stems": 0, "value": 0.0, "varieties": set(), "grades": defaultdict(int)})
    cust = {}
    for l in _lines(q):
        c = l.order.customer; cust[c.pk] = c; a = agg[c.pk]
        a["orders"].add(l.order_id); a["boxes"] += l.boxes_ordered; a["stems"] += l.stems; a["value"] += float(l.value); a["varieties"].add(l.variety_id)
        a["grades"][l.grade.name] += l.stems
    ts = sum(a["stems"] for a in agg.values())
    rows = [[cust[k].name, cust[k].get_customer_type_display(), cust[k].country, len(a["orders"]), len(a["varieties"]), a["boxes"], a["stems"], round(a["value"], 2),
             cust[k].currency, round(a["value"] / a["stems"], 3) if a["stems"] else 0, pct(a["stems"], ts),
             ", ".join(f"{g} {pct(n, a['stems'])}%" for g, n in sorted(a["grades"].items(), key=lambda kv: -kv[1]))] for k, a in sorted(agg.items(), key=lambda kv: -kv[1]["stems"])]
    return {"headers": ["Customer", "Type", "Country", "Orders", "Varieties", "Boxes", "Stems", "Value", "Currency", "Avg price / stem", "% of stems", "Grades booked"], "rows": rows,
            "totals": ["Total", "", "", sum(r[3] for r in rows), "", sum(r[5] for r in rows), ts, "", "", "", 100 if rows else 0, ""]}

@report("sales_by_variety", "Sales by variety", "Sales", "sales.view_order",
        "Boxes, stems and value per variety (and grade), how many customers took it and who took the most.", period="last_4", options=[SPLIT, CUSTOMER, GRADE_OPT])
def sales_by_variety(q):
    agg = defaultdict(lambda: {"boxes": 0, "stems": 0, "value": 0.0, "cust": defaultdict(int), "v": None})
    for l in _lines(q):
        a = agg[_vg(l, q)]; a["v"] = l.variety; a["name"] = _vg(l, q); a["boxes"] += l.boxes_ordered; a["stems"] += l.stems; a["value"] += float(l.value); a["cust"][l.order.customer.name] += l.stems
    ts = sum(a["stems"] for a in agg.values())
    rows = []
    for a in sorted(agg.values(), key=lambda a: -a["stems"]):
        top = max(a["cust"].items(), key=lambda kv: kv[1]) if a["cust"] else ("", 0)
        rows.append([a["name"], a["v"].colour, len(a["cust"]), a["boxes"], a["stems"], round(a["value"], 2), round(a["value"] / a["stems"], 3) if a["stems"] else 0,
                     pct(a["stems"], ts), f"{top[0]} ({pct(top[1], a['stems'])}%)"])
    return {"headers": ["Variety · grade" if q.opt("split", "1") == "1" else "Variety", "Colour", "Customers", "Boxes", "Stems", "Value", "Avg price / stem", "% of stems", "Biggest customer"], "rows": rows,
            "totals": ["Total", "", "", sum(r[3] for r in rows), ts, round(sum(r[5] for r in rows), 2), "", 100 if rows else 0, ""]}

@report("order_fulfilment", "Order fulfilment", "Sales", "sales.view_order",
        "Every order in the period: boxes ordered, allocated and shipped, and how complete it is.", period="this_week", options=[CUSTOMER])
def order_fulfilment(q):
    from sales.models import Order
    qs = Order.objects.exclude(status="CANCELLED").filter(week_start__range=(q.start, q.end)).select_related("customer").prefetch_related("lines", "boxes")
    if q.opt("customer").isdigit(): qs = qs.filter(customer_id=q.opt("customer"))
    rows = []
    for o in sorted(qs, key=lambda o: (o.requested_delivery or o.week_start, o.customer.name)):
        ordered = sum(l.boxes_ordered for l in o.lines.all()); boxes = list(o.boxes.all())
        shipped = sum(1 for b in boxes if b.status in ("SHIPPED", "DISPATCHED"))
        rows.append([o.code, o.customer.name, o.delivery_label, o.get_status_display(), ordered, len(boxes), shipped, max(ordered - len(boxes), 0), pct(len(boxes), ordered), round(float(o.total_value), 2), o.currency])
    return {"headers": ["Order", "Customer", "Delivery", "Status", "Boxes ordered", "Allocated", "Shipped", "Short", "% allocated", "Value", "Currency"], "rows": rows,
            "totals": ["Total", "", "", "", sum(r[4] for r in rows), sum(r[5] for r in rows), sum(r[6] for r in rows), sum(r[7] for r in rows), pct(sum(r[5] for r in rows), sum(r[4] for r in rows)), "", ""]}

# ====================== PRODUCTION / HARVEST ======================
@report("forecast_harvest_bookings", "Forecast, harvest and bookings", "Production", "production.view_harvestforecast",
        "Per variety: stems forecast, actually harvested, booked by customers and still open.", period="next_4")
def forecast_harvest_bookings(q):
    from production.models import Harvest, HarvestForecast
    from farm.models import Variety
    fc = dict(HarvestForecast.objects.filter(week_start__range=(q.start, q.end)).values_list("planting__variety").annotate(t=Sum("expected_stems")))
    hv = dict(Harvest.objects.filter(harvested_on__range=(q.start, q.end)).values_list("planting__variety").annotate(t=Sum("stems")))
    bk = defaultdict(int)
    for l in _lines(q): bk[l.variety_id] += l.stems
    names = dict(Variety.objects.values_list("pk", "name"))
    rows = []
    for v in sorted(set(fc) | set(hv) | set(bk), key=lambda i: names.get(i, "")):
        f, h, b = fc.get(v, 0), hv.get(v, 0), bk.get(v, 0)
        rows.append([names.get(v, "?"), f, h, pct(h, f) if h else "", b, f - b, pct(b, f)])
    t = [sum(r[i] for r in rows) for i in (1, 2, 4, 5)]
    return {"headers": ["Variety", "Forecast stems", "Harvested", "% of forecast harvested", "Booked", "Open (forecast − booked)", "% sold"], "rows": rows,
            "totals": ["Total", t[0], t[1], pct(t[1], t[0]) if t[1] else "", t[2], t[3], pct(t[2], t[0])]}

@report("harvest_batches", "Harvest batches", "Production", "production.view_harvest",
        "Every batch cut in the period, day by day: planting, stems, and how much of it is packed.", period="last_week", options=[VARIETY_OPT])
def harvest_batches(q):
    from production.harvesting import unpacked
    from production.models import Harvest
    qs = Harvest.objects.filter(harvested_on__range=(q.start, q.end)).select_related("planting__variety", "planting__block", "recorded_by").prefetch_related("receipts").order_by("harvested_on", "batch_code")
    if q.opt("variety").isdigit(): qs = qs.filter(planting__variety_id=q.opt("variety"))
    rows = []
    for h in qs:
        left = unpacked(h)
        rows.append([h.batch_code, week_day(h.harvested_on), h.planting.code, h.planting.variety.name, h.planting.block.code, h.stems, h.stems - left, left, str(h.recorded_by or "")])
    return {"headers": ["Batch", "Harvested", "Planting", "Variety", "Block", "Stems", "At packhouse", "Still to pack", "Recorded by"], "rows": rows,
            "totals": ["Total", "", "", "", "", sum(r[5] for r in rows), sum(r[6] for r in rows), sum(r[7] for r in rows), ""]}

@report("grade_forecast", "Grade forecast against bookings", "Production", "production.view_harvestforecast",
        "Per variety and grade: stems to cut, expected rejects, sellable forecast, what customers booked, what is still open, and who booked it.",
        period="next_4", options=[VARIETY_OPT])
def grade_forecast(q):
    from production.grade_forecast import by_grade
    weeks, grades, vrows = by_grade(q.start, len(q.weeks), q.opt("variety") or None)
    who = defaultdict(lambda: defaultdict(int))
    for l in _lines(q): who[(l.variety_id, l.grade_id)][l.order.customer.name] += l.stems
    rows = []
    for r in vrows:
        cut = sum(c["gross"] for c in r["cells"]); rej = sum(c["reject"] for c in r["cells"]); sell = sum(c["sellable"] for c in r["cells"])
        rows.append({"cells": [r["v"].name, "All grades", cut, rej, sell, sum(c["booked"] for c in r["cells"]), sell - sum(c["booked"] for c in r["cells"]),
                               f"{r['reject_pct']}% rejects · mix {r['source']}"], "bold": True})
        for g in grades:
            f = sum(c["grades"][g.pk]["forecast"] for c in r["cells"]); b = sum(c["grades"][g.pk]["booked"] for c in r["cells"])
            if not (f or b): continue
            cust = who[(r["v"].pk, g.pk)]
            rows.append(["", g.name, "", "", f, b, f - b, ", ".join(f"{k} {v:,}" for k, v in sorted(cust.items(), key=lambda kv: -kv[1]))])
    return {"headers": ["Variety", "Grade", "Stems to cut", "Expected rejects", "Sellable forecast", "Booked", "Open", "Booked by"], "rows": rows,
            "notes": "Sellable = stems to cut less the variety's reject rate, split by its grade mix (Forecast → Grade mix). Open below zero = booked beyond the forecast."}

@report("forecast_accuracy", "Forecast accuracy", "Production", "production.view_harvestforecast",
        "Forecast against stems actually cut, per variety and week, with the yield that would have matched.", period="last_4")
def forecast_accuracy(q):
    from production.grade_forecast import accuracy
    weeks, rows = accuracy(q.start, len(q.weeks))
    out = [[r["v"].name] + [f"{c['act']:,} / {c['fc']:,}" if (c["fc"] or c["act"]) else "" for c in r["cells"]] + [r["fc"], r["act"], r["accuracy"] if r["accuracy"] is not None else "", r["bias"] if r["bias"] is not None else "", r["yield_now"], r["yield_suggest"] or ""] for r in rows]
    return {"headers": ["Variety"] + [week_label(w, year=True) + " (cut / fc)" for w in weeks] + ["Forecast", "Cut", "Accuracy %", "Bias %", "Yield now", "Suggested yield"], "rows": out,
            "notes": "Bias + = the forecast was too high. Apply a suggested yield on Forecast → Accuracy."}

@report("daily_harvest", "Daily harvest (Day 1–7)", "Production", "production.view_harvest",
        "Stems cut each day, per variety, against the week's forecast.", period="last_week", options=[VARIETY_OPT])
def daily_harvest(q):
    from production.models import Harvest, HarvestForecast
    qs = Harvest.objects.filter(harvested_on__range=(q.start, q.end))
    fq = HarvestForecast.objects.filter(week_start__range=(q.start, q.end))
    if q.opt("variety").isdigit(): qs = qs.filter(planting__variety_id=q.opt("variety")); fq = fq.filter(planting__variety_id=q.opt("variety"))
    cell = defaultdict(int)
    for r in qs.values("planting__variety__name", "harvested_on").annotate(t=Sum("stems")):
        cell[(r["planting__variety__name"], monday(r["harvested_on"]), r["harvested_on"].isoweekday())] += r["t"]
    fc = {(r["planting__variety__name"], r["week_start"]): r["t"] for r in fq.values("planting__variety__name", "week_start").annotate(t=Sum("expected_stems"))}
    names = sorted({k[0] for k in cell} | {k[0] for k in fc})
    rows = []
    for w in q.weeks:
        for v in names:
            days = [cell[(v, w, d)] for d in range(1, 8)]
            if any(days) or fc.get((v, w)):
                rows.append([week_label(w, year=True), v] + days + [sum(days), fc.get((v, w), 0), pct(sum(days), fc.get((v, w), 0)) if fc.get((v, w)) else ""])
    return {"headers": ["Week", "Variety"] + [dayname(d) for d in range(1, 8)] + ["Week total", "Forecast", "% of forecast"], "rows": rows,
            "totals": ["Total", ""] + [sum(r[2 + i] for r in rows) for i in range(8)] + [sum(r[10] for r in rows), ""]}

@report("harvest_by_block", "Harvest by block and planting", "Production", "production.view_harvest",
        "Stems harvested per planting and block, stems per m² and against forecast.", period="last_4")
def harvest_by_block(q):
    from production.models import Harvest, HarvestForecast, Planting
    hv = dict(Harvest.objects.filter(harvested_on__range=(q.start, q.end)).values_list("planting").annotate(t=Sum("stems")))
    fc = dict(HarvestForecast.objects.filter(week_start__range=(q.start, q.end)).values_list("planting").annotate(t=Sum("expected_stems")))
    rows = []
    for p in Planting.objects.filter(pk__in=set(hv) | set(fc)).select_related("block__farm", "variety").order_by("block__code", "code"):
        h, f, a = hv.get(p.pk, 0), fc.get(p.pk, 0), p.block.area_m2
        rows.append([p.block.code, p.block.farm.name, p.code, p.variety.name, p.get_stage_display(), h, f, pct(h, f) if f else "", round(h / a, 2) if a else ""])
    return {"headers": ["Block", "Farm", "Planting", "Variety", "Stage", "Harvested stems", "Forecast stems", "% of forecast", "Stems per m²"], "rows": rows,
            "totals": ["Total", "", "", "", "", sum(r[5] for r in rows), sum(r[6] for r in rows), pct(sum(r[5] for r in rows), sum(r[6] for r in rows)), ""]}

@report("plantings", "Plantings and expected production", "Production", "production.view_planting",
        "Active plantings: when planted, when harvest starts, plants and the stems forecast in the period.", period="next_13")
def plantings(q):
    from production.models import HarvestForecast, Planting
    fc = dict(HarvestForecast.objects.filter(week_start__range=(q.start, q.end)).values_list("planting").annotate(t=Sum("expected_stems")))
    rows = [[p.code, p.block.code, p.variety.name, week_day(p.planted_on), week_day(p.first_harvest_date), p.plants_count, p.interval,
             p.get_stage_display(), fc.get(p.pk, 0)]
            for p in Planting.objects.exclude(stage="RETIRED").select_related("block", "variety").order_by("variety__name", "planted_on")]
    return {"headers": ["Planting", "Block", "Variety", "Planted", "First harvest", "Plants", "Cut every (days)", "Stage", "Forecast stems in period"],
            "rows": rows, "totals": ["Total", "", "", "", "", sum(r[5] for r in rows), "", "", sum(r[8] for r in rows)]}

@report("treatments", "Crop treatments and pre-harvest intervals", "Production", "production.view_croptreatment",
        "Sprays and other treatments applied in the period, and from when each planting is safe to harvest.", period="last_4")
def treatments(q):
    from production.models import CropTreatment
    qs = CropTreatment.objects.filter(applied_on__range=(q.start, q.end)).select_related("planting__block", "planting__variety", "applied_by").order_by("applied_on")
    today = date.today()
    rows = [[week_day(t.applied_on), t.planting.block.code, t.planting.code, t.planting.variety.name, t.get_kind_display(), t.product, t.dose, t.pre_harvest_interval_days,
             week_day(t.safe_from), "Not yet" if t.safe_from > today else "Yes", str(t.applied_by or "")] for t in qs]
    return {"headers": ["Applied", "Block", "Planting", "Variety", "Treatment", "Product", "Dose", "PHI days", "Safe to harvest from", "Safe now", "Applied by"], "rows": rows}

# ====================== PACKHOUSE / COLD STORE ======================
@report("packhouse_rejects", "Packhouse intake and rejects", "Packhouse", "packhouse.view_receiving",
        "Stems received and rejected per variety, reject rate and the main reasons.", period="last_4")
def packhouse_rejects(q):
    from packhouse.models import Receiving
    qs = Receiving.objects.filter(received_at__date__range=(q.start, q.end)).select_related("harvest__planting__variety", "reject_reason")
    agg, reasons = defaultdict(lambda: [0, 0, defaultdict(int)]), defaultdict(lambda: [0, set()])
    for r in qs:
        a = agg[r.harvest.planting.variety.name]; a[0] += r.stems_received; a[1] += r.stems_rejected
        if r.stems_rejected:
            n = str(r.reject_reason or "No reason given"); a[2][n] += r.stems_rejected; reasons[n][0] += r.stems_rejected; reasons[n][1].add(r.harvest.planting.variety.name)
    rows = [[v, a[0], a[1], a[0] - a[1], pct(a[1], a[0]), max(a[2].items(), key=lambda kv: kv[1])[0] if a[2] else ""] for v, a in sorted(agg.items())]
    tr = sum(r[2] for r in rows)
    return {"headers": ["Variety", "Received", "Rejected", "Accepted", "Reject %", "Main reason"], "rows": rows,
            "totals": ["Total", sum(r[1] for r in rows), tr, sum(r[3] for r in rows), pct(tr, sum(r[1] for r in rows)), ""],
            "sheets": [{"title": "By reason", "headers": ["Reason", "Stems rejected", "% of rejects", "Varieties"],
                        "rows": [[k, v[0], pct(v[0], tr), ", ".join(sorted(v[1]))] for k, v in sorted(reasons.items(), key=lambda kv: -kv[1][0])]}]}

@report("grade_mix", "Grade mix by variety", "Packhouse", "packhouse.view_grading",
        "How graded stems split across grades, per variety.", period="last_4")
def grade_mix(q):
    from packhouse.models import Grading
    cell, grades = defaultdict(int), set()
    for r in Grading.objects.filter(receiving__received_at__date__range=(q.start, q.end)).values("receiving__harvest__planting__variety__name", "grade__name").annotate(t=Sum("stems")):
        cell[(r["receiving__harvest__planting__variety__name"], r["grade__name"])] += r["t"]; grades.add(r["grade__name"])
    grades = sorted(grades); vs = sorted({k[0] for k in cell})
    rows = []
    for v in vs:
        tot = sum(cell[(v, g)] for g in grades)
        rows.append([v] + [f"{cell[(v, g)]:,} ({pct(cell[(v, g)], tot)}%)" if cell[(v, g)] else "" for g in grades] + [tot])
    return {"headers": ["Variety"] + grades + ["Total stems"], "rows": rows,
            "totals": ["Total"] + [sum(cell[(v, g)] for v in vs) for g in grades] + [sum(cell.values())]}

@report("cold_store_stock", "Cold-store stock and ageing", "Cold store", "packhouse.view_box",
        "Boxes in the cold store now, by variety and grade: allocated or free, and how long they have been stored.", uses_period=False)
def cold_store_stock(q):
    from packhouse.models import Box
    now, mx = timezone.now(), settings.COLD_STORE_MAX_DAYS
    agg = defaultdict(lambda: {"boxes": 0, "stems": 0, "alloc": 0, "b": [0, 0, 0, 0], "life": None})
    for b in Box.objects.filter(status__in=["COLD_ROOM", "ALLOCATED"]).select_related("grading__grade", "grading__receiving__harvest__planting__variety"):
        v = b.variety; a = agg[(v.name, b.grading.grade.name)]
        a["boxes"] += 1; a["stems"] += b.stems; a["alloc"] += b.status == "ALLOCATED"
        days = (now - b.stored_at).days if b.stored_at else 0
        a["b"][0 if days <= 2 else 1 if days <= 5 else 2 if days <= mx else 3] += 1
        left = v.vase_life_days - days; a["life"] = left if a["life"] is None else min(a["life"], left)
    rows = [[v, g, a["boxes"], a["stems"], a["alloc"], a["boxes"] - a["alloc"], *a["b"], a["life"]] for (v, g), a in sorted(agg.items())]
    return {"headers": ["Variety", "Grade", "Boxes", "Stems", "Allocated", "Free", "0–2 days", "3–5 days", f"6–{mx} days", f"Over {mx} days", "Least vase life left (days)"],
            "rows": rows, "totals": ["Total", ""] + [sum(r[i] for r in rows) for i in range(2, 10)] + [""]}

# ====================== EXPORT ======================
@report("shipments", "Shipments", "Export", "exports.view_shipment",
        "Shipments departing in the period, with boxes, stems and flight details.", period="this_week")
def shipments(q):
    from exports.models import Shipment
    rows = []
    for s in Shipment.objects.filter(etd__date__range=(q.start, q.end)).select_related("customer").prefetch_related("boxes").order_by("etd"):
        bs = list(s.boxes.all())
        rows.append([s.code, str(s.customer or ""), s.destination, f"{s.airline} {s.flight_no}".strip(), s.awb, _wdt(s.etd), s.get_status_display(), len(bs), sum(b.stems for b in bs)])
    return {"headers": ["Shipment", "Consignee", "Destination", "Flight", "AWB", "Departure", "Status", "Boxes", "Stems"], "rows": rows,
            "totals": ["Total", "", "", "", "", "", "", sum(r[7] for r in rows), sum(r[8] for r in rows)]}

def _wdt(d):
    if not d: return ""
    t = timezone.localtime(d) if timezone.is_aware(d) else d
    return f"{week_day(t)} · {t:%H:%M}"

def run(key, period, opts):
    return BY_KEY[key]["fn"](ReportQuery(period, opts))
