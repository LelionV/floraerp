"""Price lists and standing orders: header plus lines, edited on one page."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from audit.context import audit_ctx
from erp.excel import workbook_response
from farm.utils import monday, week_day, week_label

def _need(u, *perms):
    if not all(u.has_perm(p) for p in perms): raise PermissionDenied

def _dates(form):
    for f in form.fields.values():
        if isinstance(f, forms.DateField): f.widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")

def _rows(post, keys):
    """Zip parallel lists from the line table: [{key: value}] skipping empty rows."""
    cols = [post.getlist(k) for k in keys]
    return [dict(zip(keys, vals)) for vals in zip(*cols) if any(v.strip() for v in vals)]

def _dec(v, what):
    if v in (None, ""): return None
    try: return Decimal(str(v).replace(",", ".")).quantize(Decimal("0.001"))
    except InvalidOperation: raise ValueError(f"{what} “{v}” is not a number.")

def _int(v):
    return int(v) if str(v or "").strip().isdigit() else None

def _sync(existing, wanted, make, key):
    """Bring child rows in line with `wanted` {key: {field: value}}: update changed rows, add new ones, delete the rest.
    Each row is saved on its own so every change shows in the history."""
    have = {key(o): o for o in existing}
    for k, vals in wanted.items():
        o = have.pop(k, None)
        if o is None: make(k, vals).save(); continue
        if any(getattr(o, f) != v for f, v in vals.items()):
            for f, v in vals.items(): setattr(o, f, v)
            o.save()
    for o in have.values(): o.delete()

def _choices():
    from farm.models import Grade, Variety
    return list(Variety.objects.order_by("name").values("id", "name", "stem_length_min_cm")), list(Grade.objects.order_by("name").values("id", "name"))

# ---------------- price lists ----------------
class PriceListForm(forms.ModelForm):
    class Meta:
        from sales.models import PriceList
        model = PriceList
        fields = ["name", "customer", "customer_type", "currency", "valid_from", "valid_to", "is_active", "notes"]

@login_required
def price_lists(request):
    from sales.models import PriceList
    _need(request.user, "sales.view_pricelist")
    lists = PriceList.objects.select_related("customer").prefetch_related("items")
    today = date.today()
    for l in lists:
        l.current = l.is_active and (not l.valid_from or l.valid_from <= today) and (not l.valid_to or l.valid_to + timedelta(days=6) >= today)
    return render(request, "price_lists.html", {"lists": lists})

@login_required
def price_list_edit(request, pk=None):
    from farm.models import Grade, Variety
    from sales.models import PriceList, PriceListItem
    u = request.user
    pl = get_object_or_404(PriceList, pk=pk) if pk else None
    _need(u, "sales.change_pricelist" if pl else "sales.add_pricelist")
    copy = request.GET.get("copy", "")
    src = pl or (PriceList.objects.filter(pk=copy).first() if copy.isdigit() else None)
    initial = None
    if src and not pl: initial = {"name": f"{src.name} (copy)", "customer": src.customer_id, "customer_type": src.customer_type, "currency": src.currency, "is_active": True}
    form = PriceListForm(request.POST or None, instance=pl, initial=initial)
    _dates(form)
    items = [{"variety": str(i.variety_id), "grade": str(i.grade_id or ""), "stem": i.stem_length_cm or "", "price": i.price_per_stem} for i in src.items.all()] if src else []
    if request.method == "POST":
        items = _rows(request.POST, ["variety", "grade", "stem", "price"])
        if form.is_valid():
            try:
                vs, gs = set(Variety.objects.values_list("pk", flat=True)), set(Grade.objects.values_list("pk", flat=True))
                clean, seen = [], set()
                for n, r in enumerate(items, 1):
                    v, g, cm, price = _int(r["variety"]), _int(r["grade"]), _int(r["stem"]), _dec(r["price"], f"Price on line {n}")
                    if v not in vs: raise ValueError(f"Line {n}: choose a variety.")
                    if price is None: raise ValueError(f"Line {n}: enter the price per stem.")
                    if g is not None and g not in gs: raise ValueError(f"Line {n}: unknown grade.")
                    if (v, g, cm) in seen: raise ValueError(f"Line {n}: the same variety, grade and length is listed twice.")
                    seen.add((v, g, cm)); clean.append((v, g, cm, price))
                with transaction.atomic(), audit_ctx(u, request.POST.get("reason", "").strip() or ("Price list changed" if pl else "Price list created")):
                    obj = form.save()
                    if obj.valid_from: obj.valid_from = monday(obj.valid_from)
                    if obj.valid_to: obj.valid_to = monday(obj.valid_to)
                    obj.save()
                    _sync(obj.items.all(), {(v, g, cm): {"price_per_stem": p} for v, g, cm, p in clean},
                          lambda k, vals: PriceListItem(price_list=obj, variety_id=k[0], grade_id=k[1], stem_length_cm=k[2], **vals),
                          lambda i: (i.variety_id, i.grade_id, i.stem_length_cm))
                messages.success(request, f"Saved price list “{obj.name}” with {len(clean)} price(s).")
                return redirect("price_lists")
            except ValueError as e:
                messages.error(request, str(e))
    varieties, grades = _choices()
    return render(request, "price_list_edit.html", {"form": form, "pl": pl, "items": items or [{"variety": "", "grade": "", "stem": "", "price": ""}],
                                                    "varieties": varieties, "grades": grades})

@login_required
def price_list_export(request, pk):
    from sales.models import PriceList
    _need(request.user, "sales.view_pricelist")
    pl = get_object_or_404(PriceList, pk=pk)
    intro = [("Price list", pl.name), ("Applies to", pl.applies_to), ("Currency", pl.currency),
             ("Valid", f"{week_label(pl.valid_from, year=True) if pl.valid_from else 'open'} to {week_label(pl.valid_to, year=True) if pl.valid_to else 'open'}")]
    rows = [[i.variety.name, i.grade.name if i.grade_id else "Any", i.stem_length_cm or "Any", i.price_per_stem] for i in pl.items.select_related("variety", "grade")]
    return workbook_response(f"price-list-{pl.pk}.xlsx", [{"title": "Prices", "intro": intro, "headers": ["Variety", "Grade", "Stem cm", f"Price per stem ({pl.currency})"], "rows": rows}])

@login_required
def price_check(request):
    """What price would an order line get? Lists every price list in play for a customer and day."""
    from sales.models import Customer
    from sales.pricing import lists_for
    _need(request.user, "sales.view_pricelist")
    c = Customer.objects.filter(pk=request.GET.get("customer") or 0).first()
    try: on = date.fromisoformat(request.GET.get("date", ""))
    except ValueError: on = date.today()
    return render(request, "price_check.html", {"customers": Customer.objects.filter(is_active=True).order_by("name"), "c": c, "on": on,
                                                "lists": lists_for(c, on) if c else []})

# ---------------- standing orders ----------------
class StandingForm(forms.ModelForm):
    class Meta:
        from sales.models import StandingOrder
        model = StandingOrder
        fields = ["customer", "day_no", "every_weeks", "first_week", "last_week", "customer_po", "destination", "order_status", "is_active", "delivery_instructions", "notes"]
        widgets = {"delivery_instructions": forms.Textarea(attrs={"rows": 2}), "notes": forms.Textarea(attrs={"rows": 2})}

def auto_generate(request):
    """Top up standing orders at most every 15 minutes when someone with rights opens Deliveries or Standing orders."""
    from sales.standing import generate
    u = request.user
    if not (u.has_perm("sales.add_order") and u.has_perm("sales.add_orderline")) or cache.get("standing_orders_checked"): return []
    cache.set("standing_orders_checked", 1, 900)
    made = generate(u)
    if made: messages.info(request, f"{len(made)} order(s) created from standing orders: " + ", ".join(o.code for o in made[:8]) + ("…" if len(made) > 8 else ""))
    return made

@login_required
def standing_orders(request):
    from sales.models import StandingOrder
    from sales.standing import upcoming, weeks_ahead
    u = request.user
    _need(u, "sales.view_standingorder")
    if request.method == "POST":
        _need(u, "sales.add_order", "sales.add_orderline")
        from sales.standing import generate
        made = generate(u)
        cache.set("standing_orders_checked", 1, 900)
        (messages.success if made else messages.info)(request, f"Created {len(made)} order(s) from standing orders." if made else "Nothing to create: every standing order already has its orders for the coming weeks.")
        return redirect("standing_orders")
    auto_generate(request)
    rows = []
    for so in StandingOrder.objects.select_related("customer").prefetch_related("lines__variety", "orders"):
        made = {o.week_start: o for o in so.orders.all()}
        nxt = [(w, made.get(w)) for w in upcoming(so, weeks_ahead() + 2)]
        rows.append({"so": so, "next": [(week_day(w + timedelta(days=so.day_no - 1), short=True), o) for w, o in nxt],
                     "varieties": ", ".join(sorted({l.variety.name for l in so.lines.all()}))})
    return render(request, "standing_orders.html", {"rows": rows, "ahead": weeks_ahead(), "can_edit": u.has_perm("sales.change_standingorder"),
                                                    "can_add": u.has_perm("sales.add_standingorder")})

@login_required
def standing_order_edit(request, pk=None):
    from farm.models import Grade, Variety
    from sales.models import StandingOrder, StandingOrderLine
    from sales.standing import generate
    u = request.user
    so = get_object_or_404(StandingOrder, pk=pk) if pk else None
    _need(u, "sales.change_standingorder" if so else "sales.add_standingorder")
    initial = None if so else {"first_week": monday(date.today()) + timedelta(weeks=1), "customer": request.GET.get("customer")}
    form = StandingForm(request.POST or None, instance=so, initial=initial)
    _dates(form)
    lines = [{"variety": str(l.variety_id), "grade": str(l.grade_id), "boxes": l.boxes, "stem": l.stem_length_cm or "", "bpb": l.bunches_per_box,
              "price": l.price_per_stem if l.price_per_stem is not None else ""} for l in so.lines.all()] if so else []
    if not so and request.GET.get("from_order", "").isdigit():
        from sales.models import Order
        o = Order.objects.filter(pk=request.GET["from_order"]).first()
        if o:
            form = StandingForm(initial={"customer": o.customer_id, "day_no": (o.requested_delivery or o.week_start).isoweekday(), "first_week": monday(date.today()) + timedelta(weeks=1),
                                         "destination": o.destination, "delivery_instructions": o.delivery_instructions})
            _dates(form)
            lines = [{"variety": str(l.variety_id), "grade": str(l.grade_id), "boxes": l.boxes_ordered, "stem": l.stem_length_cm, "bpb": l.bunches_per_box,
                      "price": l.price_per_stem} for l in o.lines.all()]
    if request.method == "POST":
        lines = _rows(request.POST, ["variety", "grade", "boxes", "stem", "bpb", "price"])
        if form.is_valid():
            try:
                vs, gs = set(Variety.objects.values_list("pk", flat=True)), set(Grade.objects.values_list("pk", flat=True))
                clean = {}
                for n, r in enumerate(lines, 1):
                    v, g, b = _int(r["variety"]), _int(r["grade"]), _int(r["boxes"])
                    if v not in vs or g not in gs: raise ValueError(f"Line {n}: choose the variety and grade.")
                    if not b: raise ValueError(f"Line {n}: enter the number of boxes.")
                    key = (v, g, _int(r["stem"]))
                    if key in clean: raise ValueError(f"Line {n}: the same variety, grade and stem length is listed twice. Add the boxes to one line.")
                    clean[key] = {"boxes": b, "bunches_per_box": _int(r["bpb"]) or 10, "price_per_stem": _dec(r["price"], f"Price on line {n}")}
                if not clean: raise ValueError("Add at least one line.")
                with transaction.atomic(), audit_ctx(u, request.POST.get("reason", "").strip() or ("Standing order changed" if so else "Standing order created")):
                    obj = form.save()
                    _sync(obj.lines.all(), clean, lambda k, vals: StandingOrderLine(standing_order=obj, variety_id=k[0], grade_id=k[1], stem_length_cm=k[2], **vals),
                          lambda l: (l.variety_id, l.grade_id, l.stem_length_cm))
                made = generate(u, standing=obj) if obj.is_active and u.has_perm("sales.add_order") else []
                messages.success(request, f"Saved {obj.code} ({obj.schedule_label})." + (f" Created {len(made)} order(s) for the coming weeks." if made else "")
                                 + (" Orders already created are not changed; edit them on their own if needed." if so else ""))
                return redirect("standing_orders")
            except ValueError as e:
                messages.error(request, str(e))
    varieties, grades = _choices()
    return render(request, "standing_order_edit.html", {"form": form, "so": so, "lines": lines or [{"variety": "", "grade": "", "boxes": "", "stem": "", "bpb": 10, "price": ""}],
                                                        "varieties": varieties, "grades": grades})

@login_required
def standing_order_toggle(request, pk):
    from sales.models import StandingOrder
    _need(request.user, "sales.change_standingorder")
    if request.method != "POST": raise PermissionDenied
    so = get_object_or_404(StandingOrder, pk=pk)
    so.is_active = not so.is_active
    with audit_ctx(request.user, "Resumed" if so.is_active else "Paused"): so.save()
    messages.success(request, f"{so.code} {'resumed' if so.is_active else 'paused'}.")
    return redirect("standing_orders")
