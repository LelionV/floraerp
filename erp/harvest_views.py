"""Harvest module: the week's harvest board and the one-step Harvest & pack screen.
Packing here is optional: a harvest saved without packing is picked up by the Packhouse screens as before."""
from collections import defaultdict
from datetime import date, timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from farm.utils import DAY_NAMES, monday, nearest_week, week_day, week_label

def _can_pack(u): return all(u.has_perm(p) for p in ("packhouse.add_receiving", "packhouse.add_grading", "packhouse.add_box"))

@login_required
def board(request):
    """The harvest day: which plantings are due a batch (every N days), what each should give, the batches cut so far,
    and harvests still waiting for the packhouse. A strip across the top shows Day 1-7 of the week."""
    from production.harvest_plan import plan_for_day, plan_range
    from production.harvesting import unpacked
    from production.models import Harvest
    u = request.user
    if not u.has_perm("production.view_harvest"): raise PermissionDenied
    today = date.today()
    try: day = date.fromisoformat(request.GET["day"])
    except (KeyError, ValueError): day = today
    if request.GET.get("wk", "").isdigit():
        try: day = nearest_week(request.GET["wk"], int(request.GET.get("d") or 1))
        except ValueError as e: messages.error(request, str(e))
    w = monday(day)
    rows = plan_for_day(day)
    from production.harvest_plan import recent_batches, week_strip
    strip = week_strip(day, today)
    waiting = recent_batches(today) if u.has_perm("packhouse.view_receiving") else []
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in ("overdue", "due", "done", "not_due")}
    return render(request, "harvest_board.html", {"rows": rows, "day": day, "strip": strip, "counts": counts, "label": week_day(day),
        "prev": day - timedelta(days=1), "next": day + timedelta(days=1), "today": today, "week": w, "prev_week": w - timedelta(weeks=1), "next_week": w + timedelta(weeks=1),
        "is_future": day > today, "recent": waiting, "can_add": u.has_perm("production.add_harvest"), "can_pack": _can_pack(u),
        "expected": sum(r["expected"] for r in rows if r["status"] in ("due", "overdue")), "cut": sum(r["cut"] for r in rows)})

def _int(v):
    try: return max(int(v or 0), 0)
    except (TypeError, ValueError): return 0

@login_required
def pack(request, pk=None):
    """New harvest with optional packing (pk=None), or pack the remaining stems of an existing harvest."""
    from coldstore.models import StorageLocation
    from farm.models import Grade, RejectReason
    from production.harvesting import harvest_and_pack, unpacked
    from production.models import Harvest, HarvestForecast, Planting
    u = request.user
    harvest = get_object_or_404(Harvest.objects.select_related("planting__variety", "planting__block"), pk=pk) if pk else None
    if harvest and not _can_pack(u): raise PermissionDenied
    if not harvest and not u.has_perm("production.add_harvest"): raise PermissionDenied
    can_pack, can_store = _can_pack(u), u.has_perm("packhouse.change_box")
    plantings = Planting.objects.exclude(stage="RETIRED").select_related("variety", "block").order_by("variety__name", "code")
    week = monday(date.today())
    rec = [str(x) for x in HarvestForecast.objects.filter(week_start=week, expected_stems__gt=0).values_list("planting", flat=True)]
    grades, reasons = list(Grade.objects.order_by("name")), list(RejectReason.objects.order_by("name"))
    locations = StorageLocation.objects.filter(room__is_active=True).select_related("room") if can_store else []
    p = request.POST
    try: day = date.fromisoformat(request.GET.get("date", "")) if request.method != "POST" else None
    except ValueError: day = None
    form = {"planting": request.GET.get("planting", ""), "harvested_on": (day or date.today()).isoformat(), "stems": "", "notes": "", "pack": True,
            "rejected": "", "reject_reason": "", "box_type": "HB", "bunches_per_box": 10, "stems_per_bunch": "", "location": "", "grades": [["", ""]]}
    if request.method == "POST":
        form = {k: p.get(k, "") for k in ("planting", "harvested_on", "stems", "notes", "rejected", "reject_reason", "box_type", "bunches_per_box", "stems_per_bunch", "location")}
        form["pack"] = p.get("pack") == "on" or bool(harvest)
        form["grades"] = [[g, s] for g, s in zip(p.getlist("grade"), p.getlist("grade_stems"))] or [["", ""]]
        try:
            if form["pack"] and not can_pack: raise ValueError("You can record the harvest, but packing needs packhouse rights. Untick “Pack now”.")
            gmap = {str(g.pk): g for g in grades}
            gl = [(gmap.get(g), _int(s)) for g, s in form["grades"] if g in gmap and _int(s)]
            if form["pack"] and not gl and not _int(form["rejected"]) and harvest: raise ValueError("Enter the stems for at least one grade.")
            loc = None
            if form["location"] and can_store: loc = StorageLocation.objects.filter(pk=form["location"]).first()
            kw = dict(pack=form["pack"], rejected=_int(form["rejected"]), reject_reason=RejectReason.objects.filter(pk=form["reject_reason"]).first() if form["reject_reason"].isdigit() else None,
                      grades=gl, box_type=form["box_type"] if form["box_type"] in ("QB", "HB", "FB") else "HB", bunches_per_box=_int(form["bunches_per_box"]) or 10,
                      stems_per_bunch=_int(form["stems_per_bunch"]) or None, location=loc, reason=p.get("reason", "").strip())
            if harvest:
                out = harvest_and_pack(u, harvest=harvest, **kw)
            else:
                pl = plantings.filter(pk=form["planting"]).first() if str(form["planting"]).isdigit() else None
                try: hd = date.fromisoformat(form["harvested_on"])
                except ValueError: hd = None
                if hd and hd > date.today(): raise ValueError("The harvest day can't be in the future.")
                out = harvest_and_pack(u, planting=pl, harvested_on=hd, stems=_int(form["stems"]), notes=form["notes"], **kw)
            h, boxes = out["harvest"], out["boxes"]
            msg = f"Batch {h.batch_code} saved: {h.planting.code}, {week_day(h.harvested_on)}, {h.stems:,} stems."
            if out["receiving"]:
                msg += f" Packed {len(boxes)} box(es)"
                if out["receiving"].stems_rejected: msg += f", {out['receiving'].stems_rejected:,} stems rejected"
                if out["loose"]: msg += f", {out['loose']} loose stem(s) not boxed"
                msg += "."
                if out["stored"]: msg += f" {out['stored']} went into the cold store" + (f" and {out['allocated']} were allocated to orders" if out["allocated"] else "") + "."
                if out["not_stored"]: msg += f" {out['not_stored']} stayed Boxed because the location was full."
            elif not harvest:
                msg += " It is waiting for the packhouse."
            messages.success(request, msg)
            left = unpacked(h)
            if p.get("then") == "labels" and boxes: return redirect("/labels/print/?boxes=" + ",".join(str(b.pk) for b in boxes))
            if p.get("then") == "another": return redirect(f"/harvest/pack/?date={h.harvested_on.isoformat()}")
            if p.get("then") == "batch": return redirect(f"/harvest/pack/?date={h.harvested_on.isoformat()}&planting={h.planting_id}")
            if harvest and left: return redirect("harvest_pack_existing", pk=h.pk)
            return redirect(f"/harvest/?day={h.harvested_on.isoformat()}")
        except ValueError as e:
            messages.error(request, str(e))
    params = {str(pl.pk): {"spb": pl.variety.stems_per_bunch, "label": f"{pl.variety} · {pl.block}"} for pl in plantings}
    try: hday = date.fromisoformat(str(form["harvested_on"]))
    except ValueError: hday = date.today()
    sel = harvest.planting_id if harvest else (int(form["planting"]) if str(form["planting"]).isdigit() else None)
    from production.harvest_plan import plan_for_day
    day_plan = plan_for_day(hday)
    plan = next((r for r in day_plan if r["p"].pk == sel), None) if sel else None
    rec = [str(r["p"].pk) for r in day_plan if r["status"] in ("due", "overdue")] or rec
    return render(request, "harvest_pack.html", {"harvest": harvest, "left": unpacked(harvest) if harvest else None, "form": form, "plantings": plantings, "rec": ",".join(rec),
        "grades": grades, "reasons": reasons, "locations": locations, "can_pack": can_pack, "params": params, "today": date.today(), "plan": plan})
