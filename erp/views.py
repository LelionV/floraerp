import operator
from datetime import date, timedelta
from functools import reduce
from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import FieldDoesNotExist
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from collections import defaultdict
from django.db.models import CharField, Count, F, Q, Sum, TextField
from django.db.models.deletion import ProtectedError
from django.forms import modelform_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from audit.context import audit_ctx
from farm.utils import monday, nearest_week, week_day, week_label
from .excel import workbook_response

MODULES = {
    "Farm": ["farm.site", "farm.farm", "farm.block", "farm.plantspecies", "farm.variety", "farm.grade", "farm.rejectreason"],
    "Production": ["production.planting", "production.croptreatment", "production.harvestforecast"],
    "Harvest": ["production.harvest"],
    "Packhouse": ["packhouse.receiving", "packhouse.grading", "packhouse.box", "packhouse.boxevent"],
    "Cold Store": ["coldstore.coldroom", "coldstore.storagelocation", "coldstore.temperaturereading"],
    "Sales & Orders": ["sales.customer", "sales.order", "sales.pricelist", "sales.standingorder"],
    "Export & Shipment": ["exports.shipment"],
    "Administration": ["audit.auditlog"],
}
READONLY = {"packhouse.boxevent", "audit.auditlog"}
CUSTOM = {"sales.pricelist": ("/price-lists/", "/price-lists/new/", "/price-lists/{pk}/edit/"),       # list, new, edit pages of their own
          "sales.standingorder": ("/standing-orders/", "/standing-orders/new/", "/standing-orders/{pk}/edit/")}
QUICK = {"farm.site": "name", "farm.plantspecies": "common_name", "farm.variety": "name", "farm.grade": "name", "farm.rejectreason": "name", "sales.customer": "name"}
HELP = {
    "farm.site": "A site is a physical location of the business, for example Naivasha. Farms and cold rooms belong to a site. You can also add one straight from any form that asks for a site.",
    "farm.farm": "Farms group your blocks inside a site. Add the farm first, then its blocks.",
    "farm.block": "A block is a greenhouse, tunnel, shade net or field section where plantings grow. Every planting sits in a block, so harvests and boxes can be traced back to it.",
    "farm.plantspecies": "The kind of plant, for example Rose. Varieties belong to a species.",
    "farm.variety": "A variety is what you actually grow and sell. Set its yield, reject rate and harvest interval so the forecast works; its grade mix is on Forecast → Grade mix.",
    "farm.grade": "Grades sort stems by quality and length. Orders and boxes are matched on variety and grade.",
    "farm.rejectreason": "Reasons used when stems are rejected at the packhouse. Keep them short.",
    "production.planting": "A planting is one planting of a variety in a block. Enter the plants exactly as planted (no buffer is added). The system predicts when the harvest starts, how many stems it gives each week, the rejects and the stems per grade.",
    "production.croptreatment": "Record sprays, fertigation and other treatments. The pre-harvest interval blocks harvests until it has passed.",
    "production.harvestforecast": "The cultivation schedule: expected stems per planting per week. Rows are generated from plantings. Edit a row to override it; it then stays as you set it.",
    "production.harvest": "Harvest batches: each record is one cut of a planting on one day, with its own batch code. Plantings are cut every N days. Use Harvest & pack to grade and box in the same step, or leave packing to the packhouse.",
    "packhouse.receiving": "Stems arriving from the field. Record how many were received and how many rejected, with the reason.",
    "packhouse.grading": "How received stems were sorted into grades.",
    "packhouse.box": "Every packed box. A box moves Boxed, Cold room, Allocated, Shipped, Dispatched. Boxes entering the cold store are given to waiting orders automatically. Use Label to print the box label.",
    "packhouse.boxevent": "Read-only history of every box movement: who, when and how many stems.",
    "coldstore.coldroom": "Cold rooms with a target temperature range and a capacity. Readings outside the range show as alerts on the front page.",
    "coldstore.storagelocation": "Racks and bays inside a cold room, each with a box capacity. A box needs a location when it enters the cold store.",
    "coldstore.temperaturereading": "Log room temperature and humidity. Out-of-range readings are flagged.",
    "sales.customer": "Customers with contacts, addresses, terms and packing requirements. These print on order confirmations and labels.",
    "sales.order": "Customer orders. Use New order to pick the delivery day and add lines. Stock is allocated for you and labels print with the customer name.",
    "sales.pricelist": "Prices per stem by variety, grade and stem length, for a customer, a customer type or everyone.",
    "sales.standingorder": "Repeat orders that create real orders a few weeks ahead.",
    "exports.shipment": "Shipments with flight, AWB and export documents. Boxes are loaded onto a shipment and dispatched. Print the packing list from here.",
    "audit.auditlog": "Every create, change and delete: who did it, what changed and why. Read-only.",
}
HINTS = {
    "farm.variety.reject_rate_pct": "Share of stems cut that the packhouse is expected to reject. The forecast takes it off before splitting stems into grades. Learn it from past grading on Forecast → Grade mix.",
    "farm.variety.days_to_harvest": "Days from planting to the first harvest. Used to predict when a planting becomes available.",
    "farm.variety.harvest_period_weeks": "How many weeks a planting keeps producing in the forecast.",
    "farm.variety.stems_per_plant_per_week": "Average sellable stems per productive plant per week at full production.",
    "farm.variety.ramp_weeks": "Weeks of build-up at the start and taper at the end of production, so the forecast does not jump.",
    "production.planting.plants_required": "The plants in this planting, exactly as planted. No buffer is added; expected rejects are forecast per stem and per grade instead.",
    "production.planting.expected_first_harvest": "Leave empty to use the planting date plus the variety's days to harvest.",
    "production.planting.stage": "Retired plantings drop out of the forecast.",
    "production.planting.harvest_interval_days": "Cut this planting every N days. Leave empty to use the variety's setting.",
    "production.harvest.stems": "Total stems cut.",
    "production.harvestforecast.week_start": "Any date in the week; it is stored as the Monday.",
    "sales.customer.packing_notes": "Printed on order confirmations.",
    "sales.customer.payment_terms_days": "Days after delivery that payment is due.",
    "coldstore.coldroom.capacity_boxes": "Boxes the whole room can hold.",
    "coldstore.storagelocation.label": "For example R1-B2 for rack 1, bay 2.",
    "packhouse.box.bunches": "Bunches in the box.",
}

def _cols(m):
    """(header, getter) per list column. LIST may name fields or read-only properties."""
    names = getattr(m, "LIST", None) or [f.name for f in m._meta.concrete_fields if f.name != "id"][:7]
    cols = []
    for n in names:
        try:
            f = m._meta.get_field(n)
            cols.append((f.verbose_name.title(), lambda o, f=f: getattr(o, f"get_{f.name}_display")() if f.choices else getattr(o, f.name)))
        except FieldDoesNotExist:
            cols.append((n.replace("_", " ").title(), lambda o, n=n: getattr(o, n)))
    return cols

def _window(request, back=2, ahead=6):
    """Week window from the query string: start (a Monday), weeks back, weeks ahead."""
    num = lambda k, d, hi: min(int(request.GET[k]), hi) if request.GET.get(k, "").isdigit() else d
    try: start = monday(date.fromisoformat(request.GET["start"]))
    except (KeyError, ValueError): start = monday(date.today())
    return start, num("back", back, 26), num("ahead", ahead, 52)

def _links(start, back, ahead):
    q = lambda s=start, b=back, a=ahead: f"?start={s.isoformat()}&back={b}&ahead={a}"
    return {"earlier": q(s=start - timedelta(weeks=4)), "later": q(s=start + timedelta(weeks=4)), "now": q(s=monday(date.today())),
            "more_back": q(b=min(back + 4, 26)), "more_ahead": q(a=min(ahead + 4, 52)), "reset": "?"}
AUTO_USER = ("recorded_by", "received_by", "applied_by", "created_by")

def _perm(label, action):
    app, name = label.split(".")
    return f"{app}.{action}_{name}"

def nav(request):
    if not request.user.is_authenticated: return {}
    from erp.planning import LAYERS
    from reports.builtin import REPORTS
    from reports.datasets import allowed
    from erp.history_views import nav_link as history_link
    u, out = request.user, []
    plan = [("/calendar/", "Planning calendar")] if any(u.has_perm(l[2]) for l in LAYERS) else []
    rep = [("/reports/", "All reports")] if any(u.has_perm(r["perm"]) for r in REPORTS) or allowed(u) else []
    if rep and u.has_perm("sales.view_order"): rep.append(("/reports/r/bookings_customer_variety/", "Varieties per customer"))
    if rep and allowed(u): rep.append(("/reports/builder/", "Report builder"))
    if plan: out.append(("Planning", plan))
    if rep: out.append(("Reports", rep))
    for title, labels in MODULES.items():
        if title == "Administration": continue                     # the full log is under Account; each module has its own History
        items = [(CUSTOM[l][0] if l in CUSTOM else f"/m/{l}/", apps.get_model(l)._meta.verbose_name_plural.title()) for l in labels if u.has_perm(_perm(l, "view"))]
        if title == "Production" and u.has_perm("production.view_planting"):
            items = [("/forecast/", "Forecast (by grade)"), ("/forecast/?view=accuracy", "Forecast accuracy")] + ([("/forecast/grade-mix/", "Grade mix & reject rates")] if u.has_perm("farm.view_variety") else []) + items
        if title == "Harvest" and u.has_perm("production.view_harvest"):
            items = [("/harvest/", "Harvest board")] + ([("/harvest/pack/", "Harvest & pack")] if u.has_perm("production.add_harvest") else []) + items
        if title == "Packhouse" and u.has_perm("packhouse.view_box"): items.insert(0, ("/labels/", "Box labels"))
        if title == "Sales & Orders":
            pre = []
            if u.has_perm("sales.add_order") and u.has_perm("sales.add_orderline"): pre += [("/orders/new/", "New order"), ("/orders/import/", "Import orders (Excel)")]
            if u.has_perm("sales.view_order"): pre += [("/deliveries/", "Deliveries"), ("/schedule/", "Availability by week")]
            items = pre + items
        h = history_link(title, u)
        if items and h: items.append(h)
        if items: out.append((title, items))
        if title == "Cold Store" and u.has_perm("packhouse.view_surplus"): out.append(("Unsold Stock", [("/surplus/", "Cold-store surplus")]))
    return {"nav": out}

def company(request): return {"COMPANY": settings.COMPANY}

def _qs(m, q):
    qs = m.objects.all().order_by("-pk")
    cols = [Q(**{f.name + "__icontains": q}) for f in m._meta.concrete_fields if isinstance(f, (CharField, TextField))]
    return qs.filter(reduce(operator.or_, cols)) if q and cols else qs

def _model(label, action, user):
    if not any(label in v for v in MODULES.values()): raise Http404
    if not user.has_perm(_perm(label, action)): raise PermissionDenied
    return apps.get_model(label)

@login_required
def dashboard(request):
    from audit.models import AuditLog
    from coldstore.models import overview
    from packhouse.models import ORDER, Box, Receiving
    from production.models import Harvest
    from sales.models import Order
    u, ctx = request.user, {"today": date.today()}
    total = lambda qs, f: qs.aggregate(t=Sum(f))["t"] or 0
    if u.has_perm("sales.view_order") or u.has_perm("production.view_harvestforecast"):
        from sales.availability import matrix
        start, back, ahead = _window(request)
        weeks, _, totals = matrix(start, back, ahead)
        ctx.update(outlook=list(zip(weeks, totals)), this_week=monday(date.today()), links=_links(start, back, ahead))
    if u.has_perm("production.view_harvest"): ctx["harvested"] = total(Harvest.objects, "stems")
    if u.has_perm("packhouse.view_receiving"): ctx["received"] = total(Receiving.objects, "stems_received")
    if u.has_perm("packhouse.view_box"):
        counts = [(s.replace("_", " ").title(), Box.objects.filter(status=s).count()) for s in ORDER]
        top = max([c for _, c in counts] + [1])
        ctx["pipeline"] = [(n, c, int(c / top * 100)) for n, c in counts]
        ctx["aging"] = Box.objects.filter(status="COLD_ROOM", stored_at__lt=timezone.now() - timedelta(days=settings.COLD_STORE_MAX_DAYS)).count()
        ctx["max_days"] = settings.COLD_STORE_MAX_DAYS
        ctx["labels_needed"] = sum(1 for b in Box.objects.filter(status__in=["BOXED", "COLD_ROOM", "ALLOCATED"]).select_related("order") if b.label_status != "Printed")
    if u.has_perm("packhouse.view_surplus"):
        sp = Box.objects.filter(status="COLD_ROOM", order__isnull=True)
        ctx["surplus_boxes"] = sp.count()
    if u.has_perm("coldstore.view_coldroom"): ctx["rooms"] = overview()
    if u.has_perm("sales.view_order"):
        ctx["orders"] = list(Order.objects.exclude(status__in=["SHIPPED", "CANCELLED"]).select_related("customer").order_by(F("requested_delivery").asc(nulls_last=True), "week_start")[:6])
    from erp.charts import dashboard_charts
    ctx["charts"] = dashboard_charts(u)
    return render(request, "dashboard.html", ctx)

@login_required
def export_list(request, label):
    """Excel export of every column of a list, honouring the search box."""
    m = _model(label, "view", request.user)
    fields = [f for f in m._meta.concrete_fields if f.name != "id"]
    qs = _qs(m, request.GET.get("q", "").strip()).select_related(*[f.name for f in fields if f.is_relation])[:20000]
    rows = [[getattr(o, f"get_{f.name}_display")() if f.choices else getattr(o, f.name) for f in fields] for o in qs]
    name = str(m._meta.verbose_name_plural)
    return workbook_response(f"{name.replace(' ', '_')}-{date.today():%Y%m%d}.xlsx", [{"title": name.title(), "headers": [f.verbose_name.title() for f in fields], "rows": rows}])

@login_required
def model_list(request, label):
    if label in CUSTOM: return redirect(CUSTOM[label][0])
    m = _model(label, "view", request.user)
    cols = _cols(m)
    q = request.GET.get("q", "").strip()
    qs = _qs(m, q)
    rows = []
    for o in qs[:200]:
        cells = [get(o) for _, get in cols]
        rows.append({"obj": o, "cells": cells, "next": o.next_status() if hasattr(o, "next_status") else None})
    ro, u = label in READONLY, request.user
    ctx = {"label": label, "title": m._meta.verbose_name_plural.title(), "headers": [h for h, _ in cols], "rows": rows, "q": q, "help": HELP.get(label),
           "can_add": u.has_perm(_perm(label, "add")) and not ro, "can_change": u.has_perm(_perm(label, "change")) and not ro,
           "can_delete": u.has_perm(_perm(label, "delete")) and not ro}
    if label == "packhouse.box":
        from coldstore.models import StorageLocation
        ctx["locations"] = StorageLocation.objects.filter(room__is_active=True).select_related("room")
    return render(request, "list.html", ctx)

class ReasonForm(forms.Form):
    reason = forms.CharField(label="Reason for this change", widget=forms.Textarea(attrs={"rows": 2}))

def _plant_params():
    from farm.models import Variety
    return {v.pk: {"reject": float(v.reject_rate_pct), "days": v.days_to_harvest, "weeks": v.harvest_period_weeks, "per": float(v.stems_per_plant_per_week), "ramp": v.ramp_weeks} for v in Variety.objects.all()}

def _recommend(m, form):
    """Tag the three most-used values of each long dropdown so the type-to-filter list can show them first."""
    own = {x.name for x in m._meta.concrete_fields}
    for name, f in form.fields.items():
        if not isinstance(f, forms.ChoiceField) or name not in own: continue
        if (f.queryset.count() if isinstance(f, forms.ModelChoiceField) else len(f.choices)) <= 6: continue
        qs = m.objects.exclude(**{name + "__isnull": True})
        if not isinstance(f, forms.ModelChoiceField): qs = qs.exclude(**{name: ""})
        ids = [str(r[name]) for r in qs.values(name).annotate(n=Count("pk")).order_by("-n")[:3]]
        if ids: f.widget.attrs["data-rec"] = ",".join(ids)

@login_required
def model_form(request, label, pk=None):
    if label in CUSTOM: return redirect(CUSTOM[label][2].format(pk=pk) if pk else CUSTOM[label][1])
    m = _model(label, "change" if pk else "add", request.user)
    u = request.user
    if label in READONLY: raise PermissionDenied
    obj = get_object_or_404(m, pk=pk) if pk else None
    skip = [f for f, on in (("code", hasattr(m, "PREFIX")), ("status", hasattr(m, "STATES"))) if on]
    skip += [f.name for f in m._meta.fields if f.name in AUTO_USER]
    form = modelform_factory(m, exclude=skip)(request.POST or None, instance=obj, initial=None if obj else request.GET.dict())
    for f in form.fields.values():
        if isinstance(f, forms.DateField): f.widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        if isinstance(f, forms.DateTimeField): f.widget = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
    _recommend(m, form)
    for name, f in form.fields.items():
        if not f.help_text and f"{label}.{name}" in HINTS: f.help_text = HINTS[f"{label}.{name}"]
        if isinstance(f, forms.ModelChoiceField):
            rel = f.queryset.model
            rl = f"{rel._meta.app_label}.{rel._meta.model_name}"
            if any(rl in v for v in MODULES.values()) and u.has_perm(_perm(rl, "add")):
                f.widget.attrs.update({"data-new": rl, "data-noun": str(rel._meta.verbose_name)})
                if rl in QUICK: f.widget.attrs["data-quick"] = rl
    if obj: form.fields["reason"] = ReasonForm().fields["reason"]
    if request.method == "POST" and form.is_valid():
        o = form.save(commit=False)
        for f in AUTO_USER:
            if hasattr(o, f + "_id") and not getattr(o, f + "_id"): setattr(o, f, request.user)
        if hasattr(o, "auto"): o.auto = False
        with audit_ctx(request.user, form.cleaned_data.get("reason") or "Created"):
            o.save(); form.save_m2m()
        messages.success(request, f"Saved {o}.")
        nxt = request.GET.get("next", "")
        if "another" in request.POST and not obj: return redirect("new", label=label)
        return redirect(nxt if nxt.startswith("/") else f"/m/{label}/")
    used, sections = set(), []
    for t, names in getattr(m, "SECTIONS", []):
        used.update(names)
        fs = [form[n] for n in names if n in form.fields]
        if fs: sections.append((t, fs))
    rest = [form[n] for n in form.fields if n not in used and n != "reason"]
    if rest: sections.append(("More details" if sections else None, rest))
    return render(request, "form.html", {"form": form, "sections": sections, "reason": form["reason"] if "reason" in form.fields else None, "adding": obj is None,
                  "title": ("Edit " if obj else "Add ") + m._meta.verbose_name.title(), "label": label, "button": "Save changes" if obj else "Save",
                  "help": HELP.get(label), "plant_params": _plant_params() if label == "production.planting" else None})

@login_required
def model_delete(request, label, pk):
    m = _model(label, "delete", request.user)
    if label in READONLY: raise PermissionDenied
    obj, form = get_object_or_404(m, pk=pk), ReasonForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with audit_ctx(request.user, form.cleaned_data["reason"]): obj.delete()
            messages.success(request, f"Deleted {obj}.")
        except ProtectedError:
            messages.error(request, f"{obj} is used by other records, so it can't be deleted.")
        return redirect("list", label=label)
    return render(request, "form.html", {"form": form, "title": f"Delete {obj}?", "label": label, "button": "Delete", "danger": True})

@login_required
def box_move(request, pk):
    from packhouse.models import Box
    if request.method != "POST" or not request.user.has_perm("packhouse.change_box"): raise PermissionDenied
    box = get_object_or_404(Box, pk=pk)
    if request.POST.get("location"): box.location_id = int(request.POST["location"])
    try:
        box.move(box.next_status(), request.user)
        messages.success(request, f"{box} is now {box.get_status_display()}" + (f" and allocated to {box.order.customer}." if box.status == "ALLOCATED" and box.order_id else "."))
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("list", label="packhouse.box")

@login_required
def order_detail(request, pk):
    from sales.models import Order
    if not request.user.has_perm("sales.view_order"): raise PermissionDenied
    o = get_object_or_404(Order.objects.select_related("customer"), pk=pk)
    return render(request, "order.html", {"o": o, "lines": o.lines.select_related("variety", "grade"), "boxes": o.boxes.select_related("location__room"),
        "can_change": request.user.has_perm("sales.change_order") and request.user.has_perm("packhouse.change_box"),
        "can_edit_lines": request.user.has_perm("sales.add_orderline")})

@login_required
def order_allocate(request, pk):
    from sales.models import Order
    if request.method != "POST" or not (request.user.has_perm("sales.change_order") and request.user.has_perm("packhouse.change_box")): raise PermissionDenied
    o = get_object_or_404(Order, pk=pk)
    n = o.auto_allocate(request.user)
    (messages.success if n else messages.error)(request, f"{n} box(es) allocated from the cold store." if n else "No matching boxes in the cold store for the open lines.")
    if request.POST.get("then") == "labels" and o.boxes.exists(): return redirect(f"/labels/print/?order={pk}&need=1")
    return redirect("order", pk=pk)

@login_required
def allocate_everything(request):
    from sales.availability import allocate_all
    u = request.user
    if request.method != "POST" or not (u.has_perm("sales.change_order") and u.has_perm("packhouse.change_box")): raise PermissionDenied
    n = allocate_all(u)
    (messages.success if n else messages.info)(request, f"{n} box(es) allocated to confirmed orders, earliest delivery first." if n else "Nothing to allocate: every confirmed order is covered or no matching stock is in the cold store.")
    return redirect("/labels/" if n else request.META.get("HTTP_REFERER", "/"))

def _packing(s):
    groups = {}
    for b in s.boxes.select_related("grading__grade", "grading__receiving__harvest__planting__variety"):
        g = groups.setdefault((str(b.variety), str(b.grading.grade), b.get_box_type_display()), {"boxes": 0, "stems": 0})
        g["boxes"] += 1; g["stems"] += b.stems
    return [(*k, v["boxes"], v["stems"]) for k, v in sorted(groups.items())]

@login_required
def packing_list(request, pk):
    from exports.models import Shipment
    if not request.user.has_perm("exports.view_shipment"): raise PermissionDenied
    s = get_object_or_404(Shipment, pk=pk)
    rows = _packing(s)
    return render(request, "packing_list.html", {"s": s, "rows": rows, "tb": sum(r[3] for r in rows), "ts": sum(r[4] for r in rows),
                                                 "codes": ", ".join(s.boxes.values_list("code", flat=True))})

@login_required
def packing_export(request, pk):
    from exports.models import Shipment
    if not request.user.has_perm("exports.view_shipment"): raise PermissionDenied
    s = get_object_or_404(Shipment, pk=pk)
    rows = _packing(s)
    intro = [("Shipment", s.code), ("Consignee", s.customer), ("Destination", s.destination), ("Flight", f"{s.airline} {s.flight_no}".strip()), ("AWB", s.awb),
             ("Departure", s.etd), ("Phytosanitary no.", s.phytosanitary_no), ("Export permit", s.export_permit_no)]
    boxes = [[b.code, b.variety, b.grading.grade, b.get_box_type_display(), b.stems] for b in s.boxes.select_related("grading__grade", "grading__receiving__harvest__planting__variety")]
    return workbook_response(f"packing-list-{s.code}.xlsx", [
        {"title": "Packing list", "intro": intro, "headers": ["Variety", "Grade", "Box type", "Boxes", "Stems"], "rows": rows, "totals": ["Total", "", "", sum(r[3] for r in rows), sum(r[4] for r in rows)]},
        {"title": "Boxes", "headers": ["Box", "Variety", "Grade", "Box type", "Stems"], "rows": boxes}])

@login_required
def trace(request):
    from packhouse.models import Box
    if not request.user.has_perm("packhouse.view_box"): raise PermissionDenied
    code = request.GET.get("code", "").strip()
    box = Box.objects.filter(code__iexact=code).first() if code else None
    if code and not box: messages.error(request, f"No box with code {code}.")
    return render(request, "trace.html", {"code": code, "chain": box.trace() if box else [], "events": box.events.select_related("user") if box else []})

@login_required
def order_new(request, pk=None):
    """One page to create or edit an order: customer, delivery date and all its lines."""
    import json
    from farm.models import Grade
    from sales.availability import save_order
    from sales.models import Customer, Order
    u = request.user
    order = get_object_or_404(Order, pk=pk) if pk else None
    if not (u.has_perm("sales.change_order" if order else "sales.add_order") and u.has_perm("sales.add_orderline")): raise PermissionDenied
    copy = request.GET.get("copy", "")
    source = order or (Order.objects.filter(pk=copy).first() if copy.isdigit() else None)
    init = [{"id": l.pk if order else None, "variety": l.variety_id, "vname": str(l.variety), "grade": l.grade_id, "gname": str(l.grade), "boxes": l.boxes_ordered,
             "stem_length_cm": l.stem_length_cm, "price_per_stem": float(l.price_per_stem), "allocated": l.allocated if order else 0}
            for l in source.lines.select_related("variety", "grade")] if source else []
    src = {"customer": str(source.customer_id), "customer_po": order.customer_po if order else "", "destination": source.destination,
           "delivery_instructions": source.delivery_instructions, "status": order.status if order else "CONFIRMED"} if source else {}
    delivery = (order.requested_delivery or order.week_start) if order else None
    if not delivery:
        try: delivery = date.fromisoformat(request.GET.get("date", ""))
        except ValueError: delivery = date.today() + timedelta(days=7)
    if request.method == "POST":
        p = request.POST
        src = p
        try:
            init, delivery = json.loads(p.get("payload") or "[]"), date.fromisoformat(p["delivery_date"])
            reason = p.get("reason", "").strip()
            if order and not reason: raise ValueError("Say why you are changing this order.")
            if not order and delivery < date.today(): raise ValueError("The delivery date can't be in the past.")
            o = save_order(u, order, get_object_or_404(Customer, pk=p["customer"]), delivery, init, reason=reason, status=p.get("status", "CONFIRMED"), allocate=p.get("allocate") == "on",
                           customer_po=p.get("customer_po", ""), destination=p.get("destination", ""), delivery_instructions=p.get("delivery_instructions", ""))
            n = o._allocated_now
            messages.success(request, f"Order {o.code} saved for {o.delivery_label}." + (f" {n} box(es) allocated from the cold store, ready for labels." if n else ""))
            return redirect(f"/labels/print/?order={o.pk}&need=1" if n and p.get("then") == "labels" else f"/order/{o.pk}/")
        except (ValueError, KeyError, ArithmeticError, ObjectDoesNotExist) as e:
            messages.error(request, str(e) or "Check the customer, delivery date and lines.")
    popular = [str(r["customer"]) for r in Order.objects.values("customer").annotate(n=Count("pk")).order_by("-n")[:3]]
    return render(request, "order_new.html", {"order": order, "src": src, "delivery": delivery, "today": date.today(), "init": init, "rec_customers": ",".join(popular),
        "statuses": Order.STATUSES if order else [("CONFIRMED", "Confirmed"), ("DRAFT", "Draft (still counts as booked)")],
        "customers": Customer.objects.filter(is_active=True).order_by("name"), "grades": list(Grade.objects.values("id", "name"))})

@login_required
def deliveries(request):
    """Seven-day agenda of orders by delivery day, with allocation progress."""
    from sales.models import Order
    if not request.user.has_perm("sales.view_order"): raise PermissionDenied
    from erp.sales_views import auto_generate
    auto_generate(request)
    try: start = monday(date.fromisoformat(request.GET["week"]))
    except (KeyError, ValueError): start = monday(date.today())
    if request.GET.get("wk", "").isdigit():
        try: start = nearest_week(request.GET["wk"])
        except ValueError as e: messages.error(request, str(e))
    end = start + timedelta(days=6)
    live = Order.objects.exclude(status="CANCELLED").select_related("customer")
    by = defaultdict(list)
    for o in live.filter(requested_delivery__range=(start, end)).order_by("customer__name"): by[o.requested_delivery].append(o)
    today = date.today()
    return render(request, "deliveries.html", {"days": [(start + timedelta(days=i), by.get(start + timedelta(days=i), [])) for i in range(7)],
        "undated": live.filter(requested_delivery__isnull=True, week_start=start), "start": start, "end": end, "prev": start - timedelta(days=7),
        "next": start + timedelta(days=7), "today": today, "soon": today + timedelta(days=2)})

@login_required
def schedule(request):
    from sales.availability import matrix
    if not request.user.has_perm("sales.view_order"): raise PermissionDenied
    start, back, ahead = _window(request, back=2, ahead=9)
    weeks, rows, totals = matrix(start, back, ahead)
    for r in rows: r["cells"] = list(zip(weeks, r["cells"]))
    return render(request, "schedule.html", {"weeks": weeks, "rows": rows, "totals": list(zip(weeks, totals)), "this_week": monday(date.today()), "links": _links(start, back, ahead)})

@login_required
def schedule_export(request):
    from sales.availability import matrix
    if not request.user.has_perm("sales.view_order"): raise PermissionDenied
    start, back, ahead = _window(request, back=2, ahead=9)
    weeks, rows, totals = matrix(start, back, ahead)
    heads = ["Variety"] + [week_label(w, year=True) for w in weeks]
    sheet = lambda title, key: {"title": title, "headers": heads, "rows": [[r["name"]] + [c[key] for c in r["cells"]] for r in rows], "totals": ["Total"] + [t[key] for t in totals]}
    return workbook_response(f"availability-{date.today():%Y%m%d}.xlsx", [sheet("Open", "open"), sheet("Forecast", "forecast"), sheet("Harvested", "actual"), sheet("Booked", "booked")])

@login_required
def forecast_rebuild(request):
    from production.forecast import rebuild
    from production.models import Planting
    if request.method != "POST" or not request.user.has_perm("production.add_harvestforecast"): raise PermissionDenied
    n = sum(rebuild(p) for p in Planting.objects.exclude(stage="RETIRED"))
    messages.success(request, f"Forecast recalculated from the plantings: {n} weekly rows generated. Rows you edited by hand were kept.")
    return redirect("forecast")

@login_required
def surplus(request):
    from sales.availability import surplus as groups
    if not request.user.has_perm("packhouse.view_surplus"): raise PermissionDenied
    g = groups()
    return render(request, "surplus.html", {"groups": g, "total_boxes": sum(x["boxes"] for x in g), "total_stems": sum(x["stems"] for x in g), "max_days": settings.COLD_STORE_MAX_DAYS})

@login_required
def surplus_export(request):
    from packhouse.models import Box
    from sales.availability import surplus as groups
    if not request.user.has_perm("packhouse.view_surplus"): raise PermissionDenied
    g = groups()
    boxes = Box.objects.filter(status="COLD_ROOM", order__isnull=True).select_related("location__room", "grading__grade", "grading__receiving__harvest__planting__variety").order_by("stored_at")
    return workbook_response(f"cold-store-surplus-{date.today():%Y%m%d}.xlsx", [
        {"title": "Surplus", "headers": ["Variety", "Grade", "Boxes", "Stems", "Oldest (days)", "Vase life left (days)", "Where"],
         "rows": [[x["variety"], x["grade"], x["boxes"], x["stems"], x["oldest"], x["life_left"], x["locations"]] for x in g],
         "totals": ["Total", "", sum(x["boxes"] for x in g), sum(x["stems"] for x in g)]},
        {"title": "Boxes", "headers": ["Box", "Variety", "Grade", "Location", "Stored at", "Days in store", "Stems"],
         "rows": [[b.code, b.variety, b.grading.grade, b.location, b.stored_at, b.days_in_store, b.stems] for b in boxes]}])

# ---------- printable order documents ----------
def _order_for(request, pk, boxes=False):
    from sales.models import Order
    u = request.user
    if not u.has_perm("sales.view_order") or (boxes and not u.has_perm("packhouse.view_box")): raise PermissionDenied
    return get_object_or_404(Order.objects.select_related("customer"), pk=pk)

def _allocation_groups(o):
    groups = [{"line": l, "boxes": l.allocated_boxes.select_related("location__room", "grading__grade").order_by("code"), "short": max(l.boxes_ordered - l.allocated, 0)}
              for l in o.lines.select_related("variety", "grade")]
    return groups, o.boxes.filter(order_line__isnull=True).select_related("location__room", "grading__grade")

@login_required
def order_confirmation(request, pk):
    o = _order_for(request, pk)
    lines = list(o.lines.select_related("variety", "grade"))
    return render(request, "order_confirmation.html", {"o": o, "lines": lines, "total_stems": sum(l.stems for l in lines)})

@login_required
def order_allocation(request, pk):
    o = _order_for(request, pk, boxes=True)
    groups, extra = _allocation_groups(o)
    return render(request, "order_allocation.html", {"o": o, "groups": groups, "extra": extra, "outstanding": sum(g["short"] for g in groups)})

@login_required
def order_excel(request, pk, kind):
    o = _order_for(request, pk, boxes=(kind == "allocation"))
    intro = [("Order", o.code), ("Status", o.get_status_display()), ("Customer", o.customer.name), ("Customer PO", o.customer_po), ("Delivery", o.delivery_label),
             ("Destination", o.destination), ("Incoterm", o.incoterm), ("Currency", o.currency), ("Delivery instructions", o.delivery_instructions)]
    if kind == "confirmation":
        ls = list(o.lines.select_related("variety", "grade"))
        sheet = {"title": "Confirmation", "intro": intro, "headers": ["Variety", "Grade", "Stem cm", "Boxes", "Bunches/box", "Stems/bunch", "Total stems", "Price/stem", "Amount"],
                 "rows": [[l.variety, l.grade, l.stem_length_cm, l.boxes_ordered, l.bunches_per_box, l.stems_per_bunch, l.stems, l.price_per_stem, l.value] for l in ls],
                 "totals": ["Total", "", "", sum(l.boxes_ordered for l in ls), "", "", sum(l.stems for l in ls), "", o.total_value]}
    else:
        groups, extra = _allocation_groups(o)
        rows = []
        for g in groups:
            rows += [[g["line"].variety, g["line"].grade, b.code, b.get_box_type_display(), b.stems, b.location, b.days_in_store, b.get_status_display()] for b in g["boxes"]]
            if g["short"]: rows.append([g["line"].variety, g["line"].grade, f"SHORT {g['short']} box(es)", "", "", "", "", "Still to allocate"])
        rows += [["", b.grading.grade, b.code, b.get_box_type_display(), b.stems, b.location, b.days_in_store, b.get_status_display()] for b in extra]
        sheet = {"title": "Allocations", "intro": intro, "headers": ["Variety", "Grade", "Box", "Box type", "Stems", "Cold store location", "Days stored", "Status"], "rows": rows}
    return workbook_response(f"{o.code}-{kind}.xlsx", [sheet])

# ---------- box labels ----------
@login_required
def labels_home(request):
    from packhouse.models import Box
    if not request.user.has_perm("packhouse.view_box"): raise PermissionDenied
    groups = {}
    for b in Box.objects.filter(status__in=["BOXED", "COLD_ROOM", "ALLOCATED"]).select_related("order__customer"):
        g = groups.setdefault(b.order_id, {"order": b.order, "total": 0, "need": 0})
        g["total"] += 1; g["need"] += b.label_status != "Printed"
    rows = sorted(groups.values(), key=lambda g: (g["order"] is None, (g["order"].requested_delivery or date.max) if g["order"] else date.max))
    return render(request, "labels.html", {"rows": rows, "need": sum(g["need"] for g in rows), "w": settings.LABEL_WIDTH_MM, "h": settings.LABEL_HEIGHT_MM,
                                           "can_allocate": request.user.has_perm("sales.change_order") and request.user.has_perm("packhouse.change_box")})

@login_required
def labels_print(request):
    import segno
    from packhouse.models import Box
    if not request.user.has_perm("packhouse.view_box"): raise PermissionDenied
    g = request.GET
    qs = Box.objects.select_related("order__customer", "grading__grade", "grading__receiving__harvest__planting__variety").order_by("code")
    if g.get("order", "").isdigit(): qs = qs.filter(order_id=g["order"])
    elif g.get("shipment", "").isdigit(): qs = qs.filter(shipment_id=g["shipment"])
    elif g.get("boxes"): qs = qs.filter(pk__in=[int(x) for x in g["boxes"].split(",") if x.isdigit()])
    elif g.get("stock"): qs = qs.filter(order__isnull=True, status__in=["BOXED", "COLD_ROOM"])
    else: qs = qs.none()
    boxes = [b for b in qs if not g.get("need") or b.label_status != "Printed"]
    num = lambda k, d: int(g[k]) if g.get(k, "").isdigit() and 20 <= int(g[k]) <= 300 else d
    return render(request, "label_sheet.html", {"labels": [{"b": b, "qr": segno.make(qr_payload(request, b.code), error="m").svg_inline(border=2, omitsize=True)} for b in boxes],
        "ids": ",".join(str(b.pk) for b in boxes), "w": num("w", settings.LABEL_WIDTH_MM), "h": num("h", settings.LABEL_HEIGHT_MM),
        "a4": g.get("layout") == "a4", "q_base": (lambda q: (q.pop("layout", None), q.urlencode())[1])(request.GET.copy()), "can_mark": request.user.has_perm("packhouse.change_box")})

def qr_payload(request, code):
    """What a QR holds: a link to /s/?c=<code> on this server. Any phone camera opens the record on the website;
    FloraERP Scan reads the code out of the link (and still accepts plain codes from older labels)."""
    from urllib.parse import urlencode
    return request.build_absolute_uri("/s/?" + urlencode({"c": code}))

@login_required
def scan_resolve(request):
    """Open whatever a QR code points to: a box (trace), harvest batch, shipment, cold-store location or planting."""
    from urllib.parse import quote
    from coldstore.models import StorageLocation
    from exports.models import Shipment
    from packhouse.models import Box
    from production.models import Harvest, Planting
    c = (request.GET.get("c") or "").strip()
    if not c: return redirect("dashboard")
    if Box.objects.filter(code__iexact=c).exists(): return redirect(f"/trace/?code={quote(c)}")
    if Harvest.objects.filter(batch_code__iexact=c).exists(): return redirect(f"/m/production.harvest/?q={quote(c)}")
    if Shipment.objects.filter(code__iexact=c).exists(): return redirect(f"/m/exports.shipment/?q={quote(c)}")
    if "/" in c:
        room, label = [x.strip() for x in c.split("/", 1)]
        if StorageLocation.objects.filter(room__name__iexact=room, label__iexact=label).exists(): return redirect(f"/m/coldstore.storagelocation/?q={quote(label)}")
    if Planting.objects.filter(code__iexact=c).exists(): return redirect(f"/m/production.planting/?q={quote(c)}")
    messages.error(request, f"Nothing in FloraERP has the code {c}.")
    return redirect("dashboard")


@login_required
def qr_sheet(request, kind):
    """Printable QR tags for the phone app: cold-store locations ('Room / Label'), plantings (bed tags) or harvest batches (crate tags)."""
    import segno
    from coldstore.models import StorageLocation
    from production.models import Harvest, Planting
    u, g = request.user, request.GET
    if kind == "locations":
        if not u.has_perm("coldstore.view_storagelocation"): raise PermissionDenied
        items = [(str(l), f"{l.capacity_boxes} boxes") for l in StorageLocation.objects.filter(room__is_active=True).select_related("room").order_by("room__name", "label")]
        title = "Cold-store location tags"
    elif kind == "plantings":
        if not u.has_perm("production.view_planting"): raise PermissionDenied
        items = [(p.code, f"{p.variety.name} · block {p.block.code}" + (f" · bed {p.bed_reference}" if p.bed_reference else "")) for p in Planting.objects.exclude(stage="RETIRED").select_related("variety", "block").order_by("code")]
        title = "Planting (bed) tags"
    elif kind == "batches":
        if not u.has_perm("production.view_harvest"): raise PermissionDenied
        try: day = date.fromisoformat(g.get("day", ""))
        except ValueError: day = date.today()
        items = [(h.batch_code, f"{h.planting.code} · {h.planting.variety.name} · {h.stems:,} stems") for h in Harvest.objects.filter(harvested_on=day).select_related("planting__variety").order_by("batch_code")]
        title = f"Harvest batch tags · {week_day(day)}"
    else: raise Http404
    tags = [{"code": c, "sub": s, "qr": segno.make(qr_payload(request, c), error="m").svg_inline(border=2, omitsize=True)} for c, s in items]
    return render(request, "qr_sheet.html", {"tags": tags, "title": title, "kind": kind})

@login_required
def labels_mark(request):
    from packhouse.models import Box
    if request.method != "POST" or not request.user.has_perm("packhouse.change_box"): raise PermissionDenied
    n = 0
    for b in Box.objects.filter(pk__in=[int(x) for x in request.POST.get("ids", "").split(",") if x.isdigit()]).select_related("order"):
        Box.objects.filter(pk=b.pk).update(label_printed_at=timezone.now(), label_printed_for=b.order.code if b.order_id else ""); n += 1
    messages.success(request, f"{n} label(s) marked as printed.")
    return redirect("/labels/")

@login_required
def quick_create(request):
    """Create a simple record (site, variety, grade, customer...) from inside a dropdown without leaving the form."""
    import json
    from django.http import JsonResponse
    if request.method != "POST": raise PermissionDenied
    try:
        d = json.loads(request.body)
        label, name = d["label"], d["name"].strip()
    except (ValueError, KeyError, AttributeError):
        return JsonResponse({"detail": "Send a label and a name."}, status=400)
    if label not in QUICK or not name: return JsonResponse({"detail": "That can't be created from a dropdown."}, status=400)
    if not request.user.has_perm(_perm(label, "add")): return JsonResponse({"detail": "You are not allowed to add these."}, status=403)
    m, field = apps.get_model(label), QUICK[label]
    obj = m.objects.filter(**{field + "__iexact": name}).first()
    if not obj:
        with audit_ctx(request.user, "Created from a dropdown while filling in another form"): obj = m.objects.create(**{field: name})
    out = {"id": obj.pk, "text": str(obj)}
    if label == "farm.variety": out["params"] = _plant_params()[obj.pk]
    return JsonResponse(out)
