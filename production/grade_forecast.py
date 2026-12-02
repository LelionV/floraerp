"""Forecast per grade.
  cut (gross)  = the cultivation schedule (plants × stems per plant per week × ramp), what the field gives
  rejects      = cut × the variety's reject rate
  sellable     = cut − rejects
  per grade    = sellable × the variety's grade mix (set on Forecast → Grade mix, else learned from the last 12 weeks of grading)
Bookings are matched per variety AND grade, so "open" says what is still free to sell in each grade."""
from collections import defaultdict
from datetime import timedelta
from django.db.models import Sum
from django.utils import timezone
from farm.utils import monday

LEARN_WEEKS = 12

def learned(variety_ids=None, weeks=LEARN_WEEKS, today=None):
    """From real packhouse results of the last `weeks` weeks: {variety_id: {"reject": %, "mix": {grade_id: %}, "received": stems}}."""
    from packhouse.models import Grading, Receiving
    since = (today or timezone.localdate()) - timedelta(weeks=weeks)
    rq = Receiving.objects.filter(received_at__date__gte=since)
    gq = Grading.objects.filter(receiving__received_at__date__gte=since)
    if variety_ids is not None:
        rq = rq.filter(harvest__planting__variety_id__in=variety_ids); gq = gq.filter(receiving__harvest__planting__variety_id__in=variety_ids)
    out = defaultdict(lambda: {"reject": None, "mix": {}, "received": 0})
    for r in rq.values("harvest__planting__variety").annotate(rec=Sum("stems_received"), rej=Sum("stems_rejected")):
        o = out[r["harvest__planting__variety"]]; o["received"] = r["rec"] or 0
        o["reject"] = round((r["rej"] or 0) * 100 / r["rec"], 1) if r["rec"] else None
    tot = defaultdict(int)
    rows = list(gq.values("receiving__harvest__planting__variety", "grade").annotate(t=Sum("stems")))
    for r in rows: tot[r["receiving__harvest__planting__variety"]] += r["t"]
    for r in rows:
        v = r["receiving__harvest__planting__variety"]
        if tot[v]: out[v]["mix"][r["grade"]] = round(r["t"] * 100 / tot[v], 1)
    return dict(out)

def profiles(varieties, learn=None):
    """{variety_id: {"reject": fraction, "mix": {grade_id: fraction}, "source": "set" | "learned" | "none"}}."""
    from farm.models import VarietyGrade
    vids = [v.pk for v in varieties]
    learn = learned(vids) if learn is None else learn
    setmix = defaultdict(dict)
    for g in VarietyGrade.objects.filter(variety_id__in=vids, share_pct__gt=0): setmix[g.variety_id][g.grade_id] = float(g.share_pct)
    out = {}
    for v in varieties:
        mix, src = setmix.get(v.pk), "set"
        if not mix:
            mix, src = (learn.get(v.pk) or {}).get("mix") or {}, "learned"
        if not mix: src = "none"
        total = sum(mix.values()) or 1
        out[v.pk] = {"reject": float(v.reject_rate_pct) / 100, "mix": {g: s / total for g, s in mix.items()}, "source": src}
    return out

def split(gross, prof):
    """(rejects, sellable, {grade_id: stems}, ungraded) for `gross` stems cut."""
    rej = round(gross * prof["reject"]); sell = gross - rej
    grades = {g: round(sell * s) for g, s in prof["mix"].items()}
    if grades:                                              # keep the parts adding up to the sellable total
        big = max(grades, key=grades.get); grades[big] += sell - sum(grades.values())
    return rej, sell, grades, (0 if grades else sell)

def by_grade(start, weeks, variety_id=None):
    """Weeks from `start` (a Monday), per variety: cut, rejects, sellable and per grade forecast, booked, open and actually graded."""
    from farm.models import Grade, Variety
    from packhouse.models import Grading
    from sales.models import OrderLine
    from .models import Harvest, HarvestForecast
    wk = [monday(start) + timedelta(weeks=i) for i in range(weeks)]
    lo, hi = wk[0], wk[-1] + timedelta(days=6)
    fq = HarvestForecast.objects.filter(week_start__range=(lo, hi))
    if variety_id: fq = fq.filter(planting__variety_id=variety_id)
    gross = {(r["planting__variety"], r["week_start"]): r["t"] for r in fq.values("planting__variety", "week_start").annotate(t=Sum("expected_stems"))}
    cut = defaultdict(int)
    for r in Harvest.objects.filter(harvested_on__range=(lo, hi)).values("planting__variety", "harvested_on").annotate(t=Sum("stems")):
        cut[(r["planting__variety"], monday(r["harvested_on"]))] += r["t"]
    booked = defaultdict(int)
    for l in OrderLine.objects.exclude(order__status="CANCELLED").filter(order__week_start__range=(lo, hi)).select_related("order"):
        booked[(l.variety_id, l.grade_id, l.order.week_start)] += l.stems
    graded = defaultdict(int)
    for g in Grading.objects.filter(receiving__harvest__harvested_on__range=(lo, hi)).values("receiving__harvest__planting__variety", "grade", "receiving__harvest__harvested_on", "stems"):
        graded[(g["receiving__harvest__planting__variety"], g["grade"], monday(g["receiving__harvest__harvested_on"]))] += g["stems"]
    vids = {k[0] for k in gross} | {k[0] for k in booked} | {k[0] for k in cut}
    if variety_id: vids &= {int(variety_id)}
    varieties = list(Variety.objects.filter(pk__in=vids).order_by("name"))
    prof = profiles(varieties)
    used = set()
    for v in varieties:
        used |= set(prof[v.pk]["mix"]) | {g for (vv, g, _) in booked if vv == v.pk}
    grades = list(Grade.objects.filter(pk__in=used).order_by("name"))
    rows = []
    for v in varieties:
        p = prof[v.pk]; cells = []
        for w in wk:
            g0 = gross.get((v.pk, w), 0)
            rej, sell, per, ung = split(g0, p)
            gcells = {}
            for g in grades:
                f, b = per.get(g.pk, 0), booked[(v.pk, g.pk, w)]
                gcells[g.pk] = {"forecast": f, "booked": b, "open": f - b, "graded": graded[(v.pk, g.pk, w)]}
            cells.append({"w": w, "gross": g0, "reject": rej, "sellable": sell, "ungraded": ung, "cut": cut[(v.pk, w)],
                          "booked": sum(c["booked"] for c in gcells.values()), "grades": gcells})
        rows.append({"v": v, "source": p["source"], "reject_pct": round(p["reject"] * 100, 1),
                     "mix": [(g, round(p["mix"].get(g.pk, 0) * 100, 1)) for g in grades if p["mix"].get(g.pk)], "cells": cells})
    return wk, grades, rows

def accuracy(start, weeks):
    """Past weeks per variety: forecast cut vs actually cut, and the error. Bias > 0 = the forecast was too high."""
    from farm.models import Variety
    from .models import Harvest, HarvestForecast
    wk = [monday(start) + timedelta(weeks=i) for i in range(weeks)]
    lo, hi = wk[0], wk[-1] + timedelta(days=6)
    fc = {(r["planting__variety"], r["week_start"]): r["t"] for r in HarvestForecast.objects.filter(week_start__range=(lo, hi)).values("planting__variety", "week_start").annotate(t=Sum("expected_stems"))}
    act = defaultdict(int)
    for r in Harvest.objects.filter(harvested_on__range=(lo, hi)).values("planting__variety", "harvested_on").annotate(t=Sum("stems")):
        act[(r["planting__variety"], monday(r["harvested_on"]))] += r["t"]
    vids = {k[0] for k in fc} | {k[0] for k in act}
    rows = []
    for v in Variety.objects.filter(pk__in=vids).order_by("name"):
        cells = [{"w": w, "fc": fc.get((v.pk, w), 0), "act": act[(v.pk, w)]} for w in wk]
        tf, ta = sum(c["fc"] for c in cells), sum(c["act"] for c in cells)
        err = sum(abs(c["fc"] - c["act"]) for c in cells)
        acc = max(0, round(100 - err * 100 / tf, 1)) if tf else None
        suggest = round(float(v.stems_per_plant_per_week) * ta / tf, 2) if tf and ta else None
        rows.append({"v": v, "cells": cells, "fc": tf, "act": ta, "bias": round((tf - ta) * 100 / ta, 1) if ta else None, "accuracy": acc,
                     "yield_now": float(v.stems_per_plant_per_week), "yield_suggest": suggest})
    return wk, rows
