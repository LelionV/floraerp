"""Forecast module: by variety and grade (cut, rejects, sellable, per grade, booked, open), by planting, accuracy against what
was actually cut, and the grade-mix / reject-rate settings that drive it."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from audit.context import audit_ctx
from farm.utils import monday, week_label
from .excel import workbook_response
from .views import _links, _window

VIEWS = [("grade", "By variety and grade"), ("planting", "By planting"), ("accuracy", "Accuracy")]

def _need(u, p):
    if not u.has_perm(p): raise PermissionDenied

def _grade_ctx(request):
    from production.grade_forecast import by_grade
    start, back, ahead = _window(request, back=1, ahead=8)
    vid = request.GET.get("variety", "") if request.GET.get("variety", "").isdigit() else ""
    weeks, grades, rows = by_grade(start - timedelta(weeks=back), back + ahead + 1, vid or None)
    tot = [{"gross": sum(r["cells"][i]["gross"] for r in rows), "reject": sum(r["cells"][i]["reject"] for r in rows),
            "sellable": sum(r["cells"][i]["sellable"] for r in rows), "booked": sum(r["cells"][i]["booked"] for r in rows),
            "cut": sum(r["cells"][i]["cut"] for r in rows)} for i in range(len(weeks))]
    gt = [{g.pk: {"forecast": sum(r["cells"][i]["grades"][g.pk]["forecast"] for r in rows), "booked": sum(r["cells"][i]["grades"][g.pk]["booked"] for r in rows)}
           for g in grades} for i in range(len(weeks))]
    return start, back, ahead, weeks, grades, rows, tot, gt, vid

def _planting_ctx(request):
    from production.models import Harvest, HarvestForecast, Planting
    start, back, ahead = _window(request, back=2, ahead=12)
    weeks = [start + timedelta(weeks=i) for i in range(-back, ahead + 1)]
    lo, hi = weeks[0], weeks[-1] + timedelta(days=6)
    fc, act = defaultdict(int), defaultdict(int)
    for r in HarvestForecast.objects.filter(week_start__range=(lo, hi)).values("planting", "week_start").annotate(t=Sum("expected_stems")): fc[(r["planting"], r["week_start"])] += r["t"]
    for r in Harvest.objects.filter(harvested_on__range=(lo, hi)).values("planting", "harvested_on").annotate(t=Sum("stems")): act[(r["planting"], monday(r["harvested_on"]))] += r["t"]
    qs = Planting.objects.exclude(stage="RETIRED").select_related("block", "variety").order_by("variety__name", "code")
    if request.GET.get("variety", "").isdigit(): qs = qs.filter(variety_id=request.GET["variety"])
    rows = [{"p": p, "cells": [{"f": fc[(p.pk, w)], "a": act[(p.pk, w)], "r": round(fc[(p.pk, w)] * float(p.variety.reject_rate_pct) / 100)} for w in weeks]} for p in qs]
    totals = [{"f": sum(r["cells"][i]["f"] for r in rows), "a": sum(r["cells"][i]["a"] for r in rows), "r": sum(r["cells"][i]["r"] for r in rows)} for i in range(len(weeks))]
    return start, back, ahead, weeks, rows, totals

@login_required
def forecast(request):
    from farm.models import Variety
    from production.grade_forecast import accuracy
    u = request.user
    _need(u, "production.view_planting")
    view = request.GET.get("view") if request.GET.get("view") in dict(VIEWS) else "grade"
    this = monday(date.today())
    ctx = {"view": view, "views": VIEWS, "this_week": this, "varieties": Variety.objects.order_by("name").values_list("pk", "name"),
           "variety": request.GET.get("variety", ""), "can_rebuild": u.has_perm("production.add_harvestforecast"),
           "can_mix": u.has_perm("farm.change_variety"), "qs": request.GET.urlencode()}
    if view == "grade":
        start, back, ahead, weeks, grades, rows, tot, gt, vid = _grade_ctx(request)
        ctx.update(weeks=weeks, grades=grades, rows=rows, totals=list(zip(weeks, tot)), links=_links(start, back, ahead),
                   gtotals=[(g, [gt[i][g.pk] for i in range(len(weeks))]) for g in grades],
                   charts=[{"id": "fc", "kind": "line", "title": "Sellable forecast against bookings", "unit": "stems", "wide": True,
                            "note": "Sellable = stems cut less expected rejects. Open stock is the gap between the lines.",
                            "labels": [f"W{w.isocalendar()[1]}" for w in weeks], "now": weeks.index(this) if this in weeks else None,
                            "series": [{"name": "Cut", "values": [t["gross"] for t in tot]}, {"name": "Sellable", "values": [t["sellable"] for t in tot]},
                                       {"name": "Booked", "values": [t["booked"] for t in tot]}]}] if rows else [])
    elif view == "planting":
        start, back, ahead, weeks, rows, totals = _planting_ctx(request)
        for r in rows: r["cells"] = list(zip(weeks, r["cells"]))
        ctx.update(weeks=weeks, rows=rows, totals=list(zip(weeks, totals)), links=_links(start, back, ahead))
    else:
        n = int(request.GET["n"]) if request.GET.get("n", "").isdigit() and 2 <= int(request.GET["n"]) <= 26 else 8
        weeks, rows = accuracy(this - timedelta(weeks=n), n)
        ctx.update(weeks=weeks, rows=rows, n=n, can_apply=u.has_perm("farm.change_variety"),
                   charts=[{"id": "acc", "kind": "hbar", "title": "Forecast accuracy by variety", "unit": "%", "note": f"Last {n} full weeks. 100% = cut exactly as forecast.",
                            "labels": [r["v"].name for r in rows if r["accuracy"] is not None], "series": [{"name": "Accuracy", "values": [r["accuracy"] for r in rows if r["accuracy"] is not None]}]}] if rows else [])
    if "links" in ctx:                                   # keep the tab and variety when moving the week window
        extra = f"&view={view}" + (f"&variety={ctx['variety']}" if str(ctx["variety"]).isdigit() else "")
        ctx["links"] = {k: (v + extra if v != "?" else "?" + extra[1:]) for k, v in ctx["links"].items()}
    return render(request, "forecast.html", ctx)

@login_required
def forecast_export(request):
    from production.grade_forecast import accuracy
    _need(request.user, "production.view_planting")
    _, _, _, weeks, grades, rows, tot, gt, _ = _grade_ctx(request)
    wh = [week_label(w, year=True) for w in weeks]
    grade_rows = []
    for r in rows:
        v = r["v"].name
        for label, key in (("Cut (forecast)", "gross"), ("Rejects (forecast)", "reject"), ("Sellable (forecast)", "sellable"), ("Booked", "booked"), ("Actually cut", "cut")):
            grade_rows.append([v, "All grades", label] + [c[key] for c in r["cells"]])
        for g in grades:
            if not any(c["grades"][g.pk]["forecast"] or c["grades"][g.pk]["booked"] for c in r["cells"]): continue
            for label, key in (("Forecast", "forecast"), ("Booked", "booked"), ("Open", "open"), ("Actually graded", "graded")):
                grade_rows.append([v, g.name, label] + [c["grades"][g.pk][key] for c in r["cells"]])
    _, _, _, pweeks, prow, ptot = _planting_ctx(request)
    pl = [[r["p"].code, r["p"].block, r["p"].variety, r["p"].planted_on, r["p"].first_harvest_date, r["p"].plants_count, r["p"].interval] + [c["f"] for c in r["cells"]] for r in prow]
    aw, arows = accuracy(monday(date.today()) - timedelta(weeks=8), 8)
    acc = [[r["v"].name, r["fc"], r["act"], r["accuracy"], r["bias"], r["yield_now"], r["yield_suggest"]] for r in arows]
    return workbook_response(f"forecast-{date.today():%Y%m%d}.xlsx", [
        {"title": "By grade", "headers": ["Variety", "Grade", "Line"] + wh, "rows": grade_rows},
        {"title": "By planting (cut)", "headers": ["Planting", "Block", "Variety", "Planted", "First harvest", "Plants", "Cut every (days)"] + [week_label(w, year=True) for w in pweeks],
         "rows": pl, "totals": ["Total"] + [""] * 6 + [t["f"] for t in ptot]},
        {"title": "Accuracy (8 weeks)", "headers": ["Variety", "Forecast cut", "Actually cut", "Accuracy %", "Bias % (+ = too high)", "Yield now", "Suggested yield"], "rows": acc}])

@login_required
def apply_yield(request, pk):
    """Set a variety's stems per plant per week to the yield suggested by its forecast accuracy; the forecast regenerates."""
    from farm.models import Variety
    _need(request.user, "farm.change_variety")
    if request.method != "POST": raise PermissionDenied
    v = get_object_or_404(Variety, pk=pk)
    try: messages.success(request, set_yield(request.user, v, request.POST.get("value", "")))
    except ValueError as e: messages.error(request, str(e))
    return redirect("/forecast/?view=accuracy")

def set_yield(user, v, value):
    """Shared with the desktop API. Returns a message; raises ValueError."""
    try: new = Decimal(str(value)).quantize(Decimal("0.01"))
    except InvalidOperation: raise ValueError("That yield is not a number.")
    if new <= 0: raise ValueError("The yield must be above zero.")
    old = v.stems_per_plant_per_week; v.stems_per_plant_per_week = new
    with audit_ctx(user, f"Yield set from forecast accuracy ({old} → {new})"): v.save()
    return f"{v}: yield changed from {old} to {new} stems per plant per week. Its forecast was regenerated; weeks edited by hand were kept."

@login_required
def grade_mix(request):
    """One grid: per variety the reject rate and the share of each grade, beside what the packhouse actually got."""
    from farm.models import Grade, Variety, VarietyGrade
    from production.grade_forecast import LEARN_WEEKS, learned
    u = request.user
    _need(u, "farm.view_variety")
    varieties, grades = list(Variety.objects.order_by("name")), list(Grade.objects.order_by("name"))
    learn = learned()
    if request.method == "POST":
        _need(u, "farm.change_variety")
        p = request.POST
        entries = [{"variety": v.pk, "learn": p.get(f"learn_{v.pk}") == "1" or p.get("learn_all") == "1",
                    "reject": p.get(f"rej_{v.pk}") or None, "shares": {g.pk: p.get(f"g_{v.pk}_{g.pk}") or 0 for g in grades}} for v in varieties]
        changed, errors = apply_grade_mix(u, entries, p.get("reason", "").strip())
        for e in errors: messages.error(request, e)
        if changed: messages.success(request, f"Saved {changed} change(s). The grade forecast uses them straight away.")
        elif not errors: messages.info(request, "Nothing changed.")
        return redirect("grade_mix")
    mix = defaultdict(dict)
    for x in VarietyGrade.objects.all(): mix[x.variety_id][x.grade_id] = x.share_pct
    rows = [{"v": v, "learn": learn.get(v.pk) or {}, "cells": [(g, mix[v.pk].get(g.pk, ""), (learn.get(v.pk) or {}).get("mix", {}).get(g.pk)) for g in grades],
             "total": sum(mix[v.pk].values()) if mix[v.pk] else None} for v in varieties]
    return render(request, "grade_mix.html", {"rows": rows, "grades": grades, "weeks": LEARN_WEEKS, "can_edit": u.has_perm("farm.change_variety")})


def apply_grade_mix(user, entries, reason=""):
    """Shared with the desktop API. entries: [{variety, learn, reject (None = keep), shares {grade_id: %}}] → (changes, errors)."""
    from farm.models import Grade, Variety, VarietyGrade
    from production.grade_forecast import learned
    grades = list(Grade.objects.all())
    vmap = {v.pk: v for v in Variety.objects.filter(pk__in=[int(e["variety"]) for e in entries])}
    learn = learned(list(vmap))
    errors, changed = [], 0
    with transaction.atomic(), audit_ctx(user, reason or "Grade mix and reject rates updated"):
        for e in entries:
            v = vmap.get(int(e["variety"]))
            if not v: continue
            lv = learn.get(v.pk) or {}
            use = bool(e.get("learn"))
            if use and not lv.get("mix"): continue
            try:
                rej = Decimal(str(lv["reject"])) if use and lv.get("reject") is not None else Decimal(str(e.get("reject") if e.get("reject") not in (None, "") else v.reject_rate_pct))
                raw = {int(k): x for k, x in (e.get("shares") or {}).items()}
                shares = {g.pk: (Decimal(str(lv["mix"].get(g.pk, 0))) if use else Decimal(str(raw.get(g.pk) or 0))) for g in grades}
            except (InvalidOperation, ValueError, TypeError):
                errors.append(f"{v}: use numbers only."); continue
            if not (0 <= rej < 100): errors.append(f"{v}: reject rate must be 0 to 99."); continue
            tot = sum(shares.values())
            if tot and abs(tot - 100) > Decimal("0.6"): errors.append(f"{v}: grade shares add up to {tot}%, not 100%."); continue
            if rej != v.reject_rate_pct:
                v.reject_rate_pct = rej; v.save(); changed += 1
            have = {x.grade_id: x for x in VarietyGrade.objects.filter(variety=v)}
            for g in grades:
                sh, x = shares[g.pk], have.get(g.pk)
                if sh and not x: VarietyGrade.objects.create(variety=v, grade=g, share_pct=sh); changed += 1
                elif sh and x and x.share_pct != sh: x.share_pct = sh; x.save(); changed += 1
                elif not sh and x: x.delete(); changed += 1
    return changed, errors
