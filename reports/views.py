import re
from datetime import date
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from erp.excel import workbook_response
from farm.utils import monday, week_day
from . import builtin, datasets
from .models import SavedReport
from .period import PRESETS, Period, from_request, preset

def _visible_builtin(user):
    return [r for r in builtin.REPORTS if user.has_perm(r["perm"])]

def _saved_for(user):
    qs = SavedReport.objects.select_related("created_by")
    if not user.has_perm("reports.change_savedreport"): qs = qs.filter(Q(shared=True) | Q(created_by=user))
    ok = datasets.allowed(user)
    out = [r for r in qs if r.dataset in ok]
    for r in out: r.ds_label = ok[r.dataset]["label"]
    return out

def _excel_rows(rows): return [r["cells"] if isinstance(r, dict) else r for r in rows]

def _xlsx(title, period, out, extra_intro=()):
    intro = [("Report", title)] + ([("Period", period.label)] if period else []) + list(extra_intro) + [("Run", f"{week_day(date.today())} (Day 1 = Monday)")]
    sheets = [{"title": re.sub(r"[\\/*?:\[\]]", "-", title)[:31] or "Report", "intro": intro, "headers": out["headers"], "rows": _excel_rows(out["rows"]), "totals": out.get("totals")}] + out.get("sheets", [])
    return workbook_response(f"{slugify(title)[:60] or 'report'}-{date.today():%Y%m%d}.xlsx", sheets)

def _period_ctx(period):
    this = monday(date.today()).isocalendar()
    return {"period": period, "presets": [(k, n) for k, n, *_ in PRESETS], "pf": period.fields(), "years": list(range(this[0] - 2, this[0] + 3))}

@login_required
def home(request):
    u = request.user
    groups = {}
    for r in _visible_builtin(u): groups.setdefault(r["group"], []).append(r)
    if not groups and not datasets.allowed(u): raise PermissionDenied
    return render(request, "reports/home.html", {"groups": groups.items(), "saved": _saved_for(u), "can_build": bool(datasets.allowed(u)),
                                                 "can_save": u.has_perm("reports.add_savedreport")})

@login_required
def run_builtin(request, key):
    r = builtin.BY_KEY.get(key)
    if not r: raise Http404
    if not request.user.has_perm(r["perm"]): raise PermissionDenied
    period = from_request(request.GET, r["period"]) if r["uses_period"] else None
    opts, options = {}, []
    for name, label, choices in r["options"]:
        ch = choices()
        val = request.GET.get(name, "")
        if val not in {c[0] for c in ch}: val = ch[0][0]
        opts[name] = val; options.append({"name": name, "label": label, "choices": ch, "value": val})
    out = builtin.run(key, period, opts) if period else r["fn"](builtin.ReportQuery(preset("this_week"), opts))
    if request.GET.get("export") == "xlsx":
        shown = [(o["label"], dict(o["choices"]).get(o["value"], "")) for o in options]
        return _xlsx(r["title"], period, out, shown)
    ctx = {"title": r["title"], "description": r["description"], "out": out, "options": options, "kind": "builtin", "report": r}
    if period: ctx.update(_period_ctx(period))
    return render(request, "reports/report.html", ctx)

# ---------- custom reports ----------
def _spec_from(get, user):
    ds_all = datasets.allowed(user)
    ds = get.get("ds") if get.get("ds") in ds_all else next(iter(ds_all), None)
    if not ds: raise PermissionDenied
    dims_ok, ms_ok = datasets.dims_for(ds), datasets.measures_for(ds)
    dims = [x for x in (get.getlist("dim") if hasattr(get, "getlist") else get.get("dim", [])) if x in dims_ok]
    dims = list(dict.fromkeys(dims))
    ms = [x for x in (get.getlist("m") if hasattr(get, "getlist") else get.get("m", [])) if x in ms_ok]
    filters = []
    fl = get.getlist("ff") if hasattr(get, "getlist") else []
    ops = get.getlist("fo") if hasattr(get, "getlist") else []
    vals = get.getlist("fv") if hasattr(get, "getlist") else []
    for f, o, v in zip(fl, ops, vals):
        if f in datasets.DATASETS[ds]["dims"] and o in dict(datasets.OPS) and v.strip(): filters.append([f, o, v.strip()])
    pivot = get.get("pivot", "") if get.get("pivot", "") in dims else ""
    sort = get.get("sort", "") if get.get("sort", "") in ("asc", "desc") else ""
    return {"ds": ds, "dims": dims, "ms": ms, "filters": filters, "pivot": pivot, "sort": sort}

def _spec_of(saved):
    return {"ds": saved.dataset, "dims": list(saved.dimensions), "ms": list(saved.measures), "filters": [list(f) for f in saved.filters],
            "pivot": saved.pivot, "sort": saved.sort}

def _saved_period(saved, get):
    if any(k in get for k in ("p", "fw")): return from_request(get, saved.period if saved.period != "fixed" else "next_4")
    if saved.period == "fixed" and saved.week_from: return Period(saved.week_from, saved.week_to or saved.week_from)
    return preset(saved.period if saved.period != "fixed" else "next_4")

def _builder_ctx(user, spec, period, saved=None):
    ds = spec["ds"]
    return {"datasets": [(k, d["label"]) for k, d in datasets.allowed(user).items()], "spec": spec,
            "dims": datasets.dims_for(ds).items(), "measures": datasets.measures_for(ds).items(), "fdims": [(k, v[0]) for k, v in datasets.DATASETS[ds]["dims"].items()],
            "ops": datasets.OPS, "filters": spec["filters"] + [["", "is", ""]] * max(0, 3 - len(spec["filters"])), "slots": range(3),
            "saved": saved, "save_periods": SavedReport.PERIODS, **_period_ctx(period)}

@login_required
def builder(request, pk=None):
    u = request.user
    saved = get_object_or_404(SavedReport, pk=pk) if pk else None
    if saved and not (saved.created_by_id == u.pk or u.has_perm("reports.change_savedreport")): raise PermissionDenied
    if request.method == "POST":
        if not saved and not u.has_perm("reports.add_savedreport"): raise PermissionDenied   # editing was checked above
        spec, period = _spec_from(request.POST, u), from_request(request.POST, "next_4")
        name = request.POST.get("name", "").strip()
        if not name:
            messages.error(request, "Give the report a name to save it.")
            return render(request, "reports/builder.html", {**_builder_ctx(u, spec, period, saved), "out": None, "can_save": True})
        obj = saved or SavedReport(created_by=u)
        obj.name, obj.description, obj.shared = name, request.POST.get("description", "").strip(), request.POST.get("shared") == "on"
        obj.dataset, obj.dimensions, obj.measures, obj.filters, obj.pivot, obj.sort = spec["ds"], spec["dims"], spec["ms"], spec["filters"], spec["pivot"], spec["sort"]
        obj.period = request.POST.get("save_period") if request.POST.get("save_period") in dict(SavedReport.PERIODS) else "next_4"
        obj.week_from, obj.week_to = (period.start, monday(period.end)) if obj.period == "fixed" else (None, None)
        obj.save()
        messages.success(request, f"Saved the report “{obj.name}”. It is on the Reports page.")
        return redirect("report_custom", pk=obj.pk)
    if saved and "ds" not in request.GET:
        spec, period = _spec_of(saved), _saved_period(saved, request.GET)
    else:
        spec, period = _spec_from(request.GET, u), from_request(request.GET, "next_4")
    out = None
    if request.GET.get("run") or saved:
        if spec["ms"] or spec["dims"]:
            out = datasets.run(spec["ds"], spec["dims"], spec["ms"], spec["filters"], period, spec["pivot"], spec["sort"])
        if request.GET.get("export") == "xlsx" and out:
            return _xlsx(saved.name if saved else "Custom report", period, out, [("Data", datasets.DATASETS[spec["ds"]]["label"])])
    return render(request, "reports/builder.html", {**_builder_ctx(u, spec, period, saved), "out": out, "can_save": u.has_perm("reports.add_savedreport") or (saved and saved.created_by_id == u.pk)})

@login_required
def run_custom(request, pk):
    u = request.user
    saved = get_object_or_404(SavedReport, pk=pk)
    if not (saved.shared or saved.created_by_id == u.pk or u.has_perm("reports.change_savedreport")): raise PermissionDenied
    if saved.dataset not in datasets.DATASETS: raise Http404
    if not u.has_perm(datasets.DATASETS[saved.dataset]["perm"]): raise PermissionDenied
    spec, period = _spec_of(saved), _saved_period(saved, request.GET)
    out = datasets.run(spec["ds"], spec["dims"], spec["ms"], spec["filters"], period, spec["pivot"], spec["sort"])
    if request.GET.get("export") == "xlsx":
        return _xlsx(saved.name, period, out, [("Data", datasets.DATASETS[saved.dataset]["label"])])
    dl, ml = datasets.dims_for(saved.dataset), datasets.measures_for(saved.dataset)
    desc = saved.description or (f"{datasets.DATASETS[saved.dataset]['label']}: " + ", ".join(ml.get(m, m) for m in spec["ms"])
                                 + (" by " + ", ".join(dl.get(d, d) for d in spec["dims"]) if spec["dims"] else ""))
    return render(request, "reports/report.html", {"title": saved.name, "description": desc, "out": out, "options": [], "kind": "custom", "saved": saved,
                                                   "can_edit": saved.created_by_id == u.pk or u.has_perm("reports.change_savedreport"), **_period_ctx(period)})

@login_required
def delete_custom(request, pk):
    saved = get_object_or_404(SavedReport, pk=pk)
    u = request.user
    if request.method != "POST" or not (saved.created_by_id == u.pk or u.has_perm("reports.delete_savedreport")): raise PermissionDenied
    name = saved.name; saved.delete()
    messages.success(request, f"Deleted the report “{name}”.")
    return redirect("reports")
