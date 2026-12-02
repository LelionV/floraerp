from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Sum
from django.utils import timezone
from audit.context import audit_ctx
from farm.utils import monday

CV = "grading__receiving__harvest__planting__variety"

def availability(week, customer=None, exclude_order=None, all_varieties=False):
    """Per variety for one delivery week: scheduled, booked, open, unsold cold-store stock, plus a recommendation rank.
    customer -> fills last_price; exclude_order -> ignore that order's own lines (when editing it)."""
    from farm.models import Variety
    from packhouse.models import Box
    from production.models import HarvestForecast
    from .models import OrderLine
    fc = {r["planting__variety"]: r["t"] for r in HarvestForecast.objects.filter(week_start=week).values("planting__variety").annotate(t=Sum("expected_stems"))}
    booked, bookings, gbooked = defaultdict(int), defaultdict(list), defaultdict(int)
    qs = OrderLine.objects.filter(order__week_start=week).exclude(order__status="CANCELLED").select_related("order__customer")
    if exclude_order: qs = qs.exclude(order_id=exclude_order)
    for l in qs:
        booked[l.variety_id] += l.stems; gbooked[(l.variety_id, l.grade_id)] += l.stems
        bookings[l.variety_id].append({"order": l.order.code, "order_id": l.order_id, "customer": l.order.customer.name, "boxes": l.boxes_ordered, "stems": l.stems})
    free = Box.objects.filter(status="COLD_ROOM", order__isnull=True)
    cold = {r[CV]: r for r in free.values(CV).annotate(n=Count("id"), s=Sum(F("bunches") * F("stems_per_bunch")))}
    cutoff = timezone.now() - timedelta(days=settings.COLD_STORE_MAX_DAYS)
    old = {r[CV]: r["n"] for r in free.filter(stored_at__lt=cutoff).values(CV).annotate(n=Count("id"))}
    grade = {}
    for r in free.values(CV, "grading__grade").annotate(n=Count("id")).order_by("n"): grade[r[CV]] = r["grading__grade"]
    price, plist = {}, {}
    if customer:
        for l in OrderLine.objects.filter(order__customer_id=customer, price_per_stem__gt=0).order_by("order_id"): price[l.variety_id] = float(l.price_per_stem)
        from .models import Customer
        from .pricing import price_map
        c = Customer.objects.filter(pk=customer).first()
        if c: plist = price_map(c, week)
    varieties = list((Variety.objects.all() if all_varieties else Variety.objects.filter(pk__in=set(fc) | set(booked) | set(cold))).order_by("name"))
    from production.grade_forecast import profiles, split
    prof = profiles(varieties)
    rows = []
    for v in varieties:
        per = 10 * v.stems_per_bunch
        gross = fc.get(v.pk, 0)
        rej, forecast, gsplit, _ = split(gross, prof[v.pk])          # forecast = sellable stems (cut less expected rejects)
        bk = booked.get(v.pk, 0)
        by_grade = {str(g): {"forecast": n, "booked": gbooked[(v.pk, g)], "open": n - gbooked[(v.pk, g)]} for g, n in gsplit.items()}
        for (vv, g), b in gbooked.items():
            if vv == v.pk and str(g) not in by_grade and gsplit: by_grade[str(g)] = {"forecast": 0, "booked": b, "open": -b}
        op, c, co = forecast - bk, cold.get(v.pk), old.get(v.pk, 0)
        cb = c["n"] if c else 0
        if co: rank, short = 0, f"{co} ageing box{'es' if co > 1 else ''}, sell first"
        elif op >= per * 5: rank, short = 1, f"{op:,} stems open"
        elif op > 0: rank, short = 2, f"only {op:,} stems open"
        elif cb: rank, short = 3, f"{cb} boxes ready in cold store"
        elif forecast: rank, short = 4, "fully booked"
        else: rank, short = 5, "not scheduled"
        rows.append({"id": v.pk, "name": v.name, "colour": v.colour, "stems_per_bunch": v.stems_per_bunch, "per_box": per, "stem_length_cm": v.stem_length_min_cm,
                     "gross": gross, "rejects": rej, "grades": by_grade, "forecast": forecast, "booked": bk, "open": op, "cold_boxes": cb, "cold_stems": c["s"] if c else 0, "cold_old": co,
                     "rank": rank, "short": short, "suggest_grade": grade.get(v.pk), "last_price": price.get(v.pk), "prices": plist.get(v.pk), "bookings": bookings.get(v.pk, [])})
    return sorted(rows, key=lambda r: (r["rank"], -r["open"], r["name"]))

def surplus():
    """Cold-store boxes no order has claimed, grouped by variety and grade, oldest first."""
    from packhouse.models import Box
    groups = {}
    qs = Box.objects.filter(status="COLD_ROOM", order__isnull=True).select_related("location__room", "grading__grade", "grading__receiving__harvest__planting__variety")
    for b in qs:
        v = b.variety
        g = groups.setdefault((v.pk, b.grading.grade_id), {"variety": v, "grade": b.grading.grade, "boxes": 0, "stems": 0, "oldest": 0, "locations": set()})
        g["boxes"] += 1; g["stems"] += b.stems; g["oldest"] = max(g["oldest"], b.days_in_store or 0); g["locations"].add(str(b.location))
    for g in groups.values():
        g["life_left"] = g["variety"].vase_life_days - g["oldest"]
        g["locations"] = ", ".join(sorted(g["locations"])[:4])
    return sorted(groups.values(), key=lambda g: -g["oldest"])

@transaction.atomic
def save_order(user, order, customer, delivery, lines, reason="", status="CONFIRMED", allocate=False, **extra):
    """Create (order=None) or update an order, its delivery date and all its lines in one step.
    lines: [{id?, variety, grade, boxes, stem_length_cm, price_per_stem}]. Lines with an id are updated; existing lines left out are removed."""
    from farm.models import Variety
    from .models import Order, OrderLine
    lines = [l for l in lines if int(l.get("boxes") or 0) > 0]
    if not lines: raise ValueError("Add at least one line with a number of boxes.")
    with audit_ctx(user, reason or "Created with the order builder"):
        if order is None:
            order = Order.objects.create(customer=customer, requested_delivery=delivery, week_start=monday(delivery), created_by=user, status=status, **{k: v for k, v in extra.items() if v})
        else:
            order.customer, order.requested_delivery, order.week_start, order.status = customer, delivery, monday(delivery), status
            for k, v in extra.items(): setattr(order, k, v)
            order.save()
        keep = set()
        from .pricing import price_for
        for l in lines:
            v, boxes = Variety.objects.get(pk=l["variety"]), int(l["boxes"])
            if not Decimal(str(l.get("price_per_stem") or 0)):          # no price given: take it from the price list
                found = price_for(customer, v.pk, l["grade"], l.get("stem_length_cm") or v.stem_length_min_cm, delivery)
                if found is not None: l = {**l, "price_per_stem": found}
            vals = dict(variety=v, grade_id=l["grade"], stem_length_cm=int(l.get("stem_length_cm") or v.stem_length_min_cm), boxes_ordered=boxes,
                        bunches_per_box=int(l.get("bunches_per_box") or 10), stems_per_bunch=v.stems_per_bunch, price_per_stem=Decimal(str(l.get("price_per_stem") or 0)))
            if l.get("id"):
                line = OrderLine.objects.get(pk=l["id"], order=order)
                if boxes < line.allocated: raise ValueError(f"{v} already has {line.allocated} boxes allocated, so it can't go below that.")
                for k, val in vals.items(): setattr(line, k, val)
                line.save()
            else:
                line = OrderLine.objects.create(order=order, **vals)
            keep.add(line.pk)
        for line in order.lines.exclude(pk__in=keep):
            if line.allocated: raise ValueError(f"{line.variety} has {line.allocated} allocated boxes. Release them before removing the line.")
            line.delete()
        order.refresh_status(user)
        order._allocated_now = order.auto_allocate(user) if allocate and order.status != "DRAFT" else 0
    return order

def create_order(user, customer, delivery, lines, status="CONFIRMED", **extra):
    return save_order(user, None, customer, delivery, lines, status=status, **extra)


def allocate_arrival(box, user):
    """A box just entered the cold store: give it to the most urgent confirmed order line that still needs this variety and grade."""
    from .models import OrderLine
    lines = (OrderLine.objects.filter(variety=box.variety, grade_id=box.grading.grade_id, order__status="CONFIRMED").select_related("order")
             .order_by(F("order__requested_delivery").asc(nulls_last=True), "order_id", "pk"))
    for l in lines:
        if l.allocated < l.boxes_ordered:
            box.order, box.order_line = l.order, l
            box.move("ALLOCATED", user, f"Allocated to {l.order.code} on arrival")
            l.order.refresh_status(user)
            return l.order

def allocate_all(user):
    """Allocate every confirmed order from the cold store, earliest delivery first. Returns boxes allocated."""
    from .models import Order
    return sum(o.auto_allocate(user) for o in Order.objects.filter(status="CONFIRMED").order_by(F("requested_delivery").asc(nulls_last=True), "pk"))

def matrix(start, back=2, ahead=6):
    """Weeks from `back` before to `ahead` after `start` (a Monday), per variety: sellable forecast (cut less expected rejects),
    gross (cut) forecast, actual harvest, booked and open (sellable − booked) stems."""
    from farm.models import Variety
    from production.models import Harvest, HarvestForecast
    from .models import OrderLine
    weeks = [start + timedelta(weeks=i) for i in range(-back, ahead + 1)]
    lo, hi = weeks[0], weeks[-1] + timedelta(days=6)
    cell = defaultdict(lambda: {"forecast": 0, "gross": 0, "actual": 0, "booked": 0})
    from farm.models import Variety as V
    from production.grade_forecast import profiles
    rows_fc = list(HarvestForecast.objects.filter(week_start__range=(lo, hi)).values("planting__variety", "week_start").annotate(t=Sum("expected_stems")))
    prof = profiles(list(V.objects.filter(pk__in={r["planting__variety"] for r in rows_fc})))
    for r in rows_fc:
        c = cell[(r["planting__variety"], r["week_start"])]
        c["gross"] = c.get("gross", 0) + r["t"]
        c["forecast"] += r["t"] - round(r["t"] * prof[r["planting__variety"]]["reject"])     # sellable
    for r in Harvest.objects.filter(harvested_on__range=(lo, hi)).values("planting__variety", "harvested_on").annotate(t=Sum("stems")):
        cell[(r["planting__variety"], monday(r["harvested_on"]))]["actual"] += r["t"]
    for l in OrderLine.objects.filter(order__week_start__range=(lo, hi)).exclude(order__status="CANCELLED").select_related("order"):
        cell[(l.variety_id, l.order.week_start)]["booked"] += l.stems
    names = dict(Variety.objects.values_list("pk", "name"))
    ids = sorted({k[0] for k in cell}, key=lambda i: names.get(i, ""))
    def fill(c): return {**c, "open": c["forecast"] - c["booked"]}
    rows = [{"id": i, "name": names.get(i, "?"), "cells": [fill(cell[(i, w)]) for w in weeks]} for i in ids]
    totals = [fill({k: sum(cell[(i, w)][k] for i in ids) for k in ("forecast", "gross", "actual", "booked")}) for w in weeks]
    return weeks, rows, totals
