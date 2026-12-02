"""Data sources for the custom report builder. Each dataset is a queryset, a date to filter the period on,
the fields you can group by and the numbers you can add up. Week and day groupings come from the dataset's date
(Day 1 = Monday ... Day 7 = Sunday)."""
from collections import OrderedDict
from django.db.models import Count, DecimalField, ExpressionWrapper, F, IntegerField, Q, Sum
from django.db.models.functions import Coalesce, ExtractIsoWeekDay, ExtractIsoYear, ExtractWeek, TruncDate

STEMS = ExpressionWrapper(F("boxes_ordered") * F("bunches_per_box") * F("stems_per_bunch"), output_field=IntegerField())
VALUE = ExpressionWrapper(F("boxes_ordered") * F("bunches_per_box") * F("stems_per_bunch") * F("price_per_stem"), output_field=DecimalField(max_digits=16, decimal_places=3))
BOX_STEMS = ExpressionWrapper(F("bunches") * F("stems_per_bunch"), output_field=IntegerField())
V = "grading__receiving__harvest__planting__"

def _ds(label, model, perm, date, dims, measures, base=None, ratios=()):
    return {"label": label, "model": model, "perm": perm, "date": date, "dims": OrderedDict(dims), "measures": OrderedDict(measures), "base": base, "ratios": list(ratios)}

# dims: key -> (label, ORM path).  "week" and "day" are added to every dataset from its date.
# measures: key -> (label, aggregate)
DATASETS = OrderedDict([
    ("orderlines", _ds("Orders and bookings (order lines)", "sales.OrderLine", "sales.view_order", ("order__requested_delivery", "order__week_start"), [
        ("customer", ("Customer", "order__customer__name")), ("customer_code", ("Customer code", "order__customer__code")),
        ("customer_type", ("Customer type", "order__customer__customer_type")), ("country", ("Country", "order__customer__country")),
        ("variety", ("Variety", "variety__name")), ("colour", ("Colour", "variety__colour")), ("species", ("Species", "variety__species__common_name")),
        ("grade", ("Grade", "grade__name")), ("stem_length", ("Stem length cm", "stem_length_cm")), ("order", ("Order", "order__code")),
        ("po", ("Customer PO", "order__customer_po")), ("status", ("Order status", "order__status")), ("destination", ("Destination", "order__destination")),
        ("currency", ("Currency", "order__currency")), ("incoterm", ("Incoterm", "order__incoterm")),
    ], [
        ("boxes", ("Boxes", Sum("boxes_ordered"))), ("stems", ("Stems", Sum(STEMS))), ("value", ("Value", Sum(VALUE))),
        ("lines", ("Order lines", Count("pk"))), ("orders", ("Orders", Count("order", distinct=True))), ("customers", ("Customers", Count("order__customer", distinct=True))),
    ], base=lambda qs: qs.exclude(order__status="CANCELLED"), ratios=[("avg_price", "Avg price / stem", "value", "stems")])),
    ("harvests", _ds("Harvests", "production.Harvest", "production.view_harvest", "harvested_on", [
        ("batch", ("Harvest batch", "batch_code")), ("variety", ("Variety", "planting__variety__name")), ("species", ("Species", "planting__variety__species__common_name")),
        ("planting", ("Planting", "planting__code")), ("block", ("Block", "planting__block__code")), ("farm", ("Farm", "planting__block__farm__name")),
        ("site", ("Site", "planting__block__farm__site__name")), ("structure", ("Structure", "planting__block__structure")), ("recorded_by", ("Recorded by", "recorded_by__username")),
    ], [("stems", ("Stems harvested", Sum("stems"))), ("harvests", ("Batches", Count("pk"))), ("plantings", ("Plantings", Count("planting", distinct=True)))])),
    ("forecast", _ds("Harvest forecast", "production.HarvestForecast", "production.view_harvestforecast", "week_start", [
        ("variety", ("Variety", "planting__variety__name")), ("planting", ("Planting", "planting__code")), ("block", ("Block", "planting__block__code")),
        ("farm", ("Farm", "planting__block__farm__name")), ("stage", ("Stage", "planting__stage")),
    ], [("stems", ("Forecast stems", Sum("expected_stems"))), ("plantings", ("Plantings", Count("planting", distinct=True)))])),
    ("receipts", _ds("Packhouse intake", "packhouse.Receiving", "packhouse.view_receiving", "received_at", [
        ("batch", ("Harvest batch", "harvest__batch_code")), ("variety", ("Variety", "harvest__planting__variety__name")), ("block", ("Block", "harvest__planting__block__code")),
        ("planting", ("Planting", "harvest__planting__code")), ("reason", ("Reject reason", "reject_reason__name")), ("received_by", ("Received by", "received_by__username")),
    ], [("received", ("Stems received", Sum("stems_received"))), ("rejected", ("Stems rejected", Sum("stems_rejected"))), ("receipts", ("Receipts", Count("pk")))],
        ratios=[("reject_pct", "Reject %", "rejected", "received")])),
    ("gradings", _ds("Grading", "packhouse.Grading", "packhouse.view_grading", "receiving__received_at", [
        ("variety", ("Variety", "receiving__harvest__planting__variety__name")), ("grade", ("Grade", "grade__name")),
        ("block", ("Block", "receiving__harvest__planting__block__code")),
    ], [("stems", ("Stems graded", Sum("stems")))])),
    ("boxes", _ds("Boxes", "packhouse.Box", "packhouse.view_box", "created_at", [
        ("status", ("Status", "status")), ("variety", ("Variety", V + "variety__name")), ("grade", ("Grade", "grading__grade__name")),
        ("box_type", ("Box type", "box_type")), ("customer", ("Customer", "order__customer__name")), ("order", ("Order", "order__code")),
        ("room", ("Cold room", "location__room__name")), ("location", ("Location", "location__label")), ("shipment", ("Shipment", "shipment__code")),
        ("block", ("Block", V + "block__code")),
    ], [("boxes", ("Boxes", Count("pk"))), ("stems", ("Stems", Sum(BOX_STEMS))), ("bunches", ("Bunches", Sum("bunches")))])),
    ("shipments", _ds("Shipments", "exports.Shipment", "exports.view_shipment", "etd", [
        ("customer", ("Consignee", "customer__name")), ("destination", ("Destination", "destination")), ("airline", ("Airline", "airline")),
        ("status", ("Status", "status")), ("shipment", ("Shipment", "code")),
    ], [("shipments", ("Shipments", Count("pk", distinct=True))), ("boxes", ("Boxes", Count("boxes", distinct=True)))])),
    ("treatments", _ds("Crop treatments", "production.CropTreatment", "production.view_croptreatment", "applied_on", [
        ("kind", ("Treatment", "kind")), ("product", ("Product", "product")), ("block", ("Block", "planting__block__code")),
        ("variety", ("Variety", "planting__variety__name")), ("planting", ("Planting", "planting__code")), ("applied_by", ("Applied by", "applied_by__username")),
    ], [("count", ("Treatments", Count("pk"))), ("plantings", ("Plantings", Count("planting", distinct=True)))])),
    ("plantings", _ds("Plantings", "production.Planting", "production.view_planting", "planted_on", [
        ("variety", ("Variety", "variety__name")), ("block", ("Block", "block__code")), ("farm", ("Farm", "block__farm__name")),
        ("stage", ("Stage", "stage")), ("source", ("Source", "propagation_source")),
    ], [("plantings", ("Plantings", Count("pk"))), ("planted", ("Plants", Sum("plants_count")))])),
])
TIME_DIMS = OrderedDict([("week", "Week"), ("day", "Day (1–7)"), ("weekday", "Week and day")])
OPS = [("is", "is"), ("not", "is not"), ("contains", "contains"), ("in", "is one of (comma separated)")]

def dims_for(key):
    d = DATASETS[key]
    return OrderedDict(list(TIME_DIMS.items()) + [(k, v[0]) for k, v in d["dims"].items()])

def measures_for(key):
    d = DATASETS[key]
    return OrderedDict([(k, v[0]) for k, v in d["measures"].items()] + [(k, l) for k, l, *_ in d["ratios"]])

def allowed(user):
    return OrderedDict((k, d) for k, d in DATASETS.items() if user.has_perm(d["perm"]))

def _model(d):
    from django.apps import apps
    return apps.get_model(d["model"])

def _choices_display(model, path):
    """Readable label for coded fields (status, structure...) at the end of an ORM path."""
    m = model
    parts = path.split("__")
    try:
        for p in parts[:-1]: m = m._meta.get_field(p).related_model
        f = m._meta.get_field(parts[-1])
        return dict(f.choices) if f.choices else None
    except Exception:
        return None

def run(key, dims, measures, filters, period, pivot="", sort="", limit=5000):
    """Returns {"headers", "rows", "totals"}. dims and measures are lists of keys; filters [(dim, op, value)];
    pivot: one of dims spread across columns (needs exactly one measure to read well; more measures repeat per column)."""
    d = DATASETS[key]
    model = _model(d)
    qs = model.objects.all()
    if d["base"]: qs = d["base"](qs)
    dfield = d["date"]
    if isinstance(dfield, tuple):                       # first date that is set, e.g. delivery day, else delivery week
        qs = qs.annotate(rp_date=Coalesce(*dfield)); dfield = "rp_date"; date_is_dt = False
    else:
        date_is_dt = _is_datetime(model, dfield)
    rng = f"{dfield}__date__range" if date_is_dt else f"{dfield}__range"
    qs = qs.filter(**{rng: (period.start, period.end)})
    src = TruncDate(dfield) if date_is_dt else F(dfield)
    qs = qs.annotate(rp_year=ExtractIsoYear(src), rp_week=ExtractWeek(src), rp_day=ExtractIsoWeekDay(src))
    dims = [x for x in dims if x in TIME_DIMS or x in d["dims"]]
    measures = [x for x in measures if x in d["measures"] or x in {r[0] for r in d["ratios"]}] or [next(iter(d["measures"]))]
    for fdim, op, val in filters:
        if fdim not in d["dims"] or val in (None, ""): continue
        path = d["dims"][fdim][1]
        if op == "contains": cond = Q(**{path + "__icontains": val})
        elif op == "in": cond = Q(**{path + "__in": [x.strip() for x in str(val).split(",") if x.strip()]})
        else: cond = Q(**{path + "__iexact": val}) if not str(val).isdigit() else Q(**{path: val}) | Q(**{path + "__iexact": val})
        qs = qs.exclude(cond) if op == "not" else qs.filter(cond)
    group = []
    for k in dims:
        if k == "week": group += ["rp_year", "rp_week"]
        elif k == "day": group += ["rp_day"]
        elif k == "weekday": group += ["rp_year", "rp_week", "rp_day"]
        else: group.append(d["dims"][k][1])
    group = list(dict.fromkeys(group))
    base_measures = [m for m in measures if m in d["measures"]]
    for r in d["ratios"]:
        if r[0] in measures: base_measures += [x for x in r[2:] if x not in base_measures]
    agg = {f"m_{m}": d["measures"][m][1] for m in base_measures}
    data = list(qs.values(*group).annotate(**agg).order_by(*group)) if group else [qs.aggregate(**agg)]
    disp = {k: _choices_display(model, d["dims"][k][1]) for k in dims if k in d["dims"]}

    def label(row, k):
        if k == "week": return f"{row['rp_year']}-W{row['rp_week']:02d}"
        if k == "day": return f"Day {row['rp_day']}"
        if k == "weekday": return f"{row['rp_year']}-W{row['rp_week']:02d} · Day {row['rp_day']}"
        v = row[d["dims"][k][1]]
        if disp.get(k): v = disp[k].get(v, v)
        return "(blank)" if v in (None, "") else v

    def nums(row):
        out = {}
        for m in base_measures:
            v = row.get(f"m_{m}") or 0
            out[m] = float(v) if not isinstance(v, int) else v
        for k, _, a, b in d["ratios"]:
            out[k] = round(float(out.get(a, 0)) / float(out[b]) * (100 if k.endswith("pct") else 1), 3) if out.get(b) else 0
        return out
    mlabels = measures_for(key)
    keys = [[label(r, k) for k in dims] for r in data]
    vals = [nums(r) for r in data]
    rnd = lambda x: round(x, 2) if isinstance(x, float) else x

    if pivot and pivot in dims and len(dims) > 1:
        pi = dims.index(pivot)
        cols = sorted({k[pi] for k in keys}, key=_sortkey)
        rest = [k for k in dims if k != pivot]
        table = OrderedDict()
        for k, v in zip(keys, vals):
            rk = tuple(x for i, x in enumerate(k) if i != pi)
            table.setdefault(rk, {})[k[pi]] = v
        headers = [dims_for(key)[k] for k in rest]
        for c in cols:
            headers += [f"{c}" if len(measures) == 1 else f"{c} · {mlabels[m]}" for m in measures]
        headers += [f"Total {mlabels[m]}" for m in measures if not _is_ratio(d, m)]
        rows = []
        for rk, cells in table.items():
            row = list(rk)
            for c in cols: row += [rnd(cells.get(c, {}).get(m, 0)) for m in measures]
            row += [rnd(sum(cells[c].get(m, 0) for c in cells)) for m in measures if not _is_ratio(d, m)]
            rows.append(row)
        rows = _sort(rows, sort, len(rest), len(rows[0]) - 1 if rows else 0)[:limit]
        totals = ["Total"] + [""] * (len(rest) - 1)
        for c in cols: totals += [("" if _is_ratio(d, m) else rnd(sum(t.get(c, {}).get(m, 0) for t in table.values()))) for m in measures]
        totals += [rnd(sum(v.get(m, 0) for v in vals)) for m in measures if not _is_ratio(d, m)]
        return {"headers": headers, "rows": rows, "totals": totals if rest else None}
    headers = [dims_for(key)[k] for k in dims] + [mlabels[m] for m in measures]
    rows = [list(k) + [rnd(v.get(m, 0)) for m in measures] for k, v in zip(keys, vals)]
    rows = _sort(rows, sort, len(dims), len(dims))[:limit]
    totals = None
    if dims:
        tot = {m: sum(v.get(m, 0) for v in vals) for m in base_measures}
        for k, _, a, b in d["ratios"]:
            tot[k] = round(float(tot.get(a, 0)) / float(tot[b]) * (100 if k.endswith("pct") else 1), 3) if tot.get(b) else 0
        totals = ["Total"] + [""] * (len(dims) - 1) + [("" if m in ("orders", "customers", "plantings", "shipments") else rnd(tot.get(m, 0))) for m in measures]
    return {"headers": headers, "rows": rows, "totals": totals}

def _is_ratio(d, m): return m in {r[0] for r in d["ratios"]}

def _sortkey(x): return (0, x) if isinstance(x, (int, float)) else (1, str(x))

def _sort(rows, sort, ndims, first_num):
    """sort: '' = by the groupings; 'desc' = largest first measure first; 'asc' = smallest first."""
    if not rows or sort not in ("asc", "desc") or first_num >= len(rows[0]): return rows
    return sorted(rows, key=lambda r: (r[first_num] if isinstance(r[first_num], (int, float)) else 0), reverse=(sort == "desc"))

def _is_datetime(model, path):
    from django.db.models import DateTimeField
    m, parts = model, path.split("__")
    for p in parts[:-1]: m = m._meta.get_field(p).related_model
    return isinstance(m._meta.get_field(parts[-1]), DateTimeField)
