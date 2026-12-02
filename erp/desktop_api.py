"""Desktop API for the Flutter app: /api/desktop/v1/.

Every endpoint calls the same functions the web pages use (save_order, harvest_and_pack, by_grade, build_calendar, the reports,
the SOP builder, the page help ...), so the desktop app and the web app always give the same answers and follow the same rules.
Sign in with POST auth/login/ and send  Authorization: Token <token>  on every call. Dates go in and out as ISO (YYYY-MM-DD) and
are also returned as labels ("Week 45 · Day 2"; Day 1 = Monday). See docs/desktop_api.md."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from django.conf import settings
from django.contrib.auth import authenticate
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework import permissions
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from farm.utils import DAY_NAMES, monday, nearest_week, week_day, week_label

API_VERSION = "1.0"

def desk(*methods):
    def deco(fn):
        def wrapped(request, *a, **kw):
            try: return fn(request, *a, **kw)
            except PermissionDenied: return Response({"detail": "Your role can't do this."}, status=403)
            except Http404: return Response({"detail": "Not found."}, status=404)
            except (ValueError, KeyError, ObjectDoesNotExist) as e: return Response({"detail": str(e) or "Check the values sent."}, status=400)
        wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
        wrapped = permission_classes([permissions.IsAuthenticated])(wrapped)
        wrapped = authentication_classes([TokenAuthentication, SessionAuthentication])(wrapped)
        wrapped = parser_classes([JSONParser, MultiPartParser, FormParser])(wrapped)
        return api_view(list(methods))(wrapped)
    return deco

def need(u, *perms):
    if not all(u.has_perm(p) for p in perms): raise PermissionDenied

def j(v):
    """JSON-friendly value: dates as ISO, decimals as numbers, model objects as text."""
    if v is None or isinstance(v, (bool, int, float, str)): return v
    if isinstance(v, Decimal): return float(v)
    if isinstance(v, datetime): return v.isoformat()
    if isinstance(v, date): return v.isoformat()
    if isinstance(v, dict): return {str(k): j(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)): return [j(x) for x in v]
    return str(v)

def dt(d) -> dict:
    """{"date": ISO, "label": "Week 45 · Day 2", "day": 2, "week": 45} for a date ({} when there is none)."""
    if not d: return {}
    if isinstance(d, datetime): d = d.date()
    y, w, n = d.isocalendar()
    return {"date": d.isoformat(), "label": week_day(d), "short": week_day(d, short=True), "day": n, "week": w, "year": y}

def _date(v, default=None):
    try: return date.fromisoformat(str(v))
    except (TypeError, ValueError): return default

# ---------------- who am I, which modules ----------------
MODULES = [  # id, title, icon (Material name), any one permission shows it ([] = everyone)
    ("dashboard", "Overview", "dashboard", []),
    ("orders", "Orders", "receipt_long", ["sales.view_order"]),
    ("harvest", "Harvest", "agriculture", ["production.view_harvest"]),
    ("forecast", "Forecast", "insights", ["production.view_planting"]),
    ("calendar", "Calendar", "calendar_month", []),
    ("stock", "Cold store", "ac_unit", ["packhouse.view_box"]),
    ("reports", "Reports", "summarize", []),
    ("history", "History", "history", []),
    ("sop", "SOP", "menu_book", []),
]
CAN = {"add_order": ["sales.add_order", "sales.add_orderline"], "allocate": ["sales.change_order", "packhouse.change_box"],
       "add_harvest": ["production.add_harvest"], "pack": ["packhouse.add_receiving", "packhouse.add_grading", "packhouse.add_box"],
       "move_box": ["packhouse.change_box"], "change_variety": ["farm.change_variety"], "save_report": ["reports.add_savedreport"],
       "generate_standing": ["sales.add_order", "sales.add_orderline"]}

def profile(u):
    from erp.history_views import _modules, nav_link
    from erp.planning import LAYERS
    from reports.builtin import REPORTS
    from reports.datasets import allowed
    mods = []
    for mid, title, icon, perms in MODULES:
        ok = not perms or any(u.has_perm(p) for p in perms)
        if mid == "calendar": ok = any(u.has_perm(l[2]) for l in LAYERS)
        if mid == "reports": ok = any(u.has_perm(r["perm"]) for r in REPORTS) or bool(allowed(u))
        if mid == "history": ok = any(nav_link(t, u) for t in _modules().values())
        if ok: mods.append({"id": mid, "title": title, "icon": icon})
    return {"user": {"id": u.pk, "username": u.get_username(), "name": u.get_full_name() or u.get_username(),
                     "roles": list(u.groups.values_list("name", flat=True)) or (["Administrator"] if u.is_superuser else [])},
            "modules": mods, "can": {k: all(u.has_perm(p) for p in v) for k, v in CAN.items()},
            "company": settings.COMPANY, "api_version": API_VERSION, "today": dt(date.today()),
            "settings": {"cold_store_max_days": settings.COLD_STORE_MAX_DAYS, "label_mm": [settings.LABEL_WIDTH_MM, settings.LABEL_HEIGHT_MM],
                         "standing_weeks_ahead": getattr(settings, "STANDING_ORDER_WEEKS_AHEAD", 3), "days": [f"Day {i + 1} · {n}" for i, n in enumerate(DAY_NAMES)]}}

@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def login(request):
    u = authenticate(request, username=request.data.get("username", ""), password=request.data.get("password", ""))
    if not u or not u.is_active: return Response({"detail": "Wrong username or password."}, status=401)
    token, _ = Token.objects.get_or_create(user=u)
    return Response({"token": token.key, **profile(u)})

@desk("POST")
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response({"ok": True})

@desk("GET")
def me(request): return Response(profile(request.user))

@desk("GET")
def help_page(request, name=None):
    """The same text as the web app's i button. Without a name: every page."""
    from erp.pagehelp import PAGES
    if name: return Response(PAGES.get(name) or {"title": name, "purpose": "", "steps": [], "fields": [], "tips": [], "mistakes": [], "related": []})
    return Response(PAGES)

@desk("GET")
def lookups(request):
    """Lists for dropdowns."""
    from coldstore.models import StorageLocation
    from farm.models import Grade, RejectReason, Variety
    from production.models import Planting
    from sales.models import Customer
    u = request.user
    out = {"grades": list(Grade.objects.order_by("name").values("id", "name")),
           "varieties": [{"id": v.pk, "name": v.name, "colour": v.colour, "stems_per_bunch": v.stems_per_bunch, "stem_length_cm": v.stem_length_min_cm,
                          "reject_rate_pct": float(v.reject_rate_pct), "harvest_interval_days": v.harvest_interval_days} for v in Variety.objects.order_by("name")],
           "reject_reasons": list(RejectReason.objects.order_by("name").values("id", "name"))}
    if u.has_perm("sales.view_customer") or u.has_perm("sales.view_order"):
        out["customers"] = list(Customer.objects.filter(is_active=True).order_by("name").values("id", "name", "code", "currency", "city", "country"))
    if u.has_perm("production.view_planting"):
        out["plantings"] = [{"id": p.pk, "code": p.code, "variety": p.variety.name, "variety_id": p.variety_id, "block": p.block.code, "interval": p.interval}
                            for p in Planting.objects.exclude(stage="RETIRED").select_related("variety", "block").order_by("variety__name", "code")]
    if u.has_perm("packhouse.change_box"):
        out["locations"] = [{"id": l.pk, "name": str(l)} for l in StorageLocation.objects.filter(room__is_active=True).select_related("room")]
    return Response(out)

# ---------------- overview ----------------
@desk("GET")
def dashboard(request):
    from coldstore.models import overview
    from erp.charts import dashboard_charts
    from sales.models import Order
    from django.db.models import F
    u = request.user
    out = {"charts": j(dashboard_charts(u)), "today": dt(date.today())}
    if u.has_perm("sales.view_order"):
        out["next_deliveries"] = [_order_brief(o) for o in Order.objects.exclude(status__in=["SHIPPED", "CANCELLED"]).select_related("customer")
                                  .prefetch_related("lines", "boxes").order_by(F("requested_delivery").asc(nulls_last=True), "week_start")[:8]]
    if u.has_perm("coldstore.view_coldroom"):
        out["cold_rooms"] = [{"room": r["room"].name, "occupied": r["occupied"], "capacity": r["capacity"], "pct": r["pct"],
                              "temp_c": j(r["last"].temperature_c) if r["last"] else None, "ok": r["ok"]} for r in overview()]
    return Response(out)

# ---------------- orders ----------------
def _top_up_standing(u):
    """Same top-up as opening Deliveries on the web: at most every 15 minutes, for users who can book orders."""
    from django.core.cache import cache
    from sales.standing import generate
    if all(u.has_perm(p) for p in CAN["add_order"]) and not cache.get("standing_orders_checked"):
        cache.set("standing_orders_checked", 1, 900); generate(u)

def _order_brief(o):
    return {"id": o.pk, "code": o.code, "customer": o.customer.name, "customer_id": o.customer_id, "status": o.status, "status_label": o.get_status_display(),
            "delivery": dt(o.requested_delivery), "week": week_label(o.week_start) if o.week_start else "", "delivery_label": o.delivery_label,
            "destination": o.destination, "boxes_ordered": o.boxes_ordered, "boxes_allocated": o.boxes_allocated, "pct": o.pct,
            "standing_order": o.standing_order.code if o.standing_order_id else None}

def _order_full(o):
    return {**_order_brief(o), "customer_po": o.customer_po, "currency": o.currency, "incoterm": o.incoterm, "delivery_instructions": o.delivery_instructions,
            "value": j(o.total_value),
            "lines": [{"id": l.pk, "variety_id": l.variety_id, "variety": l.variety.name, "grade_id": l.grade_id, "grade": l.grade.name, "stem_length_cm": l.stem_length_cm,
                       "boxes": l.boxes_ordered, "bunches_per_box": l.bunches_per_box, "stems_per_bunch": l.stems_per_bunch, "stems": l.stems,
                       "price_per_stem": j(l.price_per_stem), "value": j(l.value), "allocated": l.allocated} for l in o.lines.select_related("variety", "grade")],
            "boxes": [{"id": b.id, "code": b.code, "status": b.get_status_display(), "location": str(b.location or ""), "stems": b.stems, "label": b.label_status}
                      for b in o.boxes.select_related("location__room")]}

@desk("GET")
def deliveries(request):
    """?week=YYYY-MM-DD (any day) or ?wk=45 → the week's orders by Day 1-7."""
    from sales.models import Order
    need(request.user, "sales.view_order")
    _top_up_standing(request.user)
    g = request.query_params
    start = monday(_date(g.get("week"), date.today()))
    if str(g.get("wk", "")).isdigit(): start = nearest_week(g["wk"])
    live = Order.objects.exclude(status="CANCELLED").select_related("customer", "standing_order").prefetch_related("lines", "boxes")
    days = []
    for i in range(7):
        d = start + timedelta(days=i)
        days.append({**dt(d), "name": DAY_NAMES[i], "orders": [_order_brief(o) for o in live.filter(requested_delivery=d).order_by("customer__name")]})
    return Response({"week": week_label(start, year=True), "start": start.isoformat(), "days": days,
                     "no_day": [_order_brief(o) for o in live.filter(requested_delivery__isnull=True, week_start=start)]})

@desk("GET", "POST")
def orders(request):
    """GET: recent orders (?q, ?status). POST: create or update an order with all its lines (the web order screen's rules).
    Body: {id?, customer, delivery_date, lines:[{id?, variety, grade, boxes, stem_length_cm?, price_per_stem?, bunches_per_box?}], status?, customer_po?,
    destination?, delivery_instructions?, reason (required when updating), allocate?}"""
    from sales.availability import save_order
    from sales.models import Customer, Order
    u = request.user
    if request.method == "GET":
        need(u, "sales.view_order")
        qs = Order.objects.select_related("customer", "standing_order").prefetch_related("lines", "boxes").order_by("-pk")
        g = request.query_params
        if g.get("status"): qs = qs.filter(status=g["status"])
        if g.get("q"): qs = qs.filter(code__icontains=g["q"]) | qs.filter(customer__name__icontains=g["q"]) | qs.filter(customer_po__icontains=g["q"])
        return Response([_order_brief(o) for o in qs[:150]])
    d = request.data
    order = get_object_or_404(Order, pk=d["id"]) if d.get("id") else None
    need(u, "sales.change_order" if order else "sales.add_order", "sales.add_orderline")
    delivery = _date(d.get("delivery_date"))
    if not delivery: raise ValueError("Set the delivery Week and Day.")
    if order and not str(d.get("reason", "")).strip(): raise ValueError("Say why you are changing this order.")
    if not order and delivery < date.today(): raise ValueError("The delivery date can't be in the past.")
    o = save_order(u, order, get_object_or_404(Customer, pk=d.get("customer")), delivery, d.get("lines") or [], reason=d.get("reason", ""),
                   status=d.get("status", "CONFIRMED"), allocate=bool(d.get("allocate")), customer_po=d.get("customer_po", ""),
                   destination=d.get("destination", ""), delivery_instructions=d.get("delivery_instructions", ""))
    return Response({**_order_full(o), "allocated_now": getattr(o, "_allocated_now", 0)}, status=200 if order else 201)

@desk("GET")
def order_detail(request, pk):
    from sales.models import Order
    need(request.user, "sales.view_order")
    return Response(_order_full(get_object_or_404(Order.objects.select_related("customer", "standing_order"), pk=pk)))

@desk("POST")
def order_allocate(request, pk):
    from sales.models import Order
    need(request.user, *CAN["allocate"])
    o = get_object_or_404(Order, pk=pk)
    n = o.auto_allocate(request.user)
    return Response({"allocated_now": n, **_order_full(o)})

@desk("GET")
def availability_view(request):
    """?date=YYYY-MM-DD (delivery day) &customer= &exclude_order= → per variety: to cut, rejects, sellable, booked, open, per grade, cold stock."""
    from sales.availability import availability
    need(request.user, "sales.view_order")
    g = request.query_params
    num = lambda k: int(g[k]) if str(g.get(k, "")).isdigit() else None
    return Response(j(availability(monday(_date(g.get("date"), date.today())), customer=num("customer"), exclude_order=num("exclude_order"), all_varieties=True)))

@desk("POST")
def order_import(request):
    """Multipart: file (.xlsx), confirm (0 = check only, 1 = import), allocate (0/1), duplicates (0/1). Same rules as the web import."""
    from sales.importer import create, parse
    need(request.user, *CAN["add_order"])
    f = request.FILES.get("file")
    if not f: raise ValueError("Send the Excel file as 'file'.")
    orders_, problems = parse(f)
    if problems: return Response({"problems": problems, "orders": []}, status=400)
    if str(request.data.get("confirm")) != "1": return Response({"orders": orders_, "problems": []})
    made, skipped = create(request.user, orders_, allocate=str(request.data.get("allocate")) == "1", include_duplicates=str(request.data.get("duplicates")) == "1")
    return Response({"created": [_order_brief(o) for o in made], "skipped": skipped}, status=201)

@desk("GET")
def order_import_template(request):
    from django.http import HttpResponse
    from sales.importer import template_workbook
    need(request.user, *CAN["add_order"])
    r = HttpResponse(template_workbook(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = 'attachment; filename="order-import-template.xlsx"'
    return r

@desk("GET")
def standing_orders(request):
    from sales.models import StandingOrder
    from sales.standing import upcoming, weeks_ahead
    need(request.user, "sales.view_standingorder")
    out = []
    for so in StandingOrder.objects.select_related("customer").prefetch_related("lines__variety", "lines__grade", "orders"):
        made = {o.week_start: o for o in so.orders.all()}
        out.append({"id": so.pk, "code": so.code, "customer": so.customer.name, "schedule": so.schedule_label, "active": so.is_active, "boxes": so.boxes,
                    "lines": [{"variety": l.variety.name, "grade": l.grade.name, "boxes": l.boxes} for l in so.lines.all()],
                    "coming": [{**dt(w + timedelta(days=so.day_no - 1)), "order": _order_brief(made[w]) if w in made else None} for w in upcoming(so, weeks_ahead() + 2)]})
    return Response(out)

@desk("POST")
def standing_generate(request):
    from sales.standing import generate
    need(request.user, *CAN["generate_standing"])
    return Response({"created": [_order_brief(o) for o in generate(request.user)]})

@desk("GET")
def price_check(request):
    from sales.models import Customer
    from sales.pricing import lists_for
    need(request.user, "sales.view_pricelist")
    c = get_object_or_404(Customer, pk=request.query_params.get("customer"))
    on = _date(request.query_params.get("date"), date.today())
    return Response({"customer": c.name, "currency": c.currency, "on": dt(on), "lists": [
        {"name": l.name, "applies_to": l.applies_to, "items": [{"variety": i.variety.name, "grade": i.grade.name if i.grade_id else "Any",
                                                                "stem_length_cm": i.stem_length_cm, "price_per_stem": j(i.price_per_stem)} for i in l.items.select_related("variety", "grade")]}
        for l in lists_for(c, on)]})

# ---------------- harvest ----------------
@desk("GET")
def harvest_day(request):
    """?day=YYYY-MM-DD → the Day 1-7 strip, every planting in harvest with due / overdue / cut, expected stems, batches, and recent batches to pack."""
    from production.harvest_plan import plan_for_day, recent_batches, week_strip
    u = request.user
    need(u, "production.view_harvest")
    today = date.today()
    day = _date(request.query_params.get("day"), today)
    rows = [{"planting_id": r["p"].pk, "planting": r["p"].code, "variety": r["p"].variety.name, "block": r["p"].block.code, "interval": r["interval"],
             "last": dt(r["last"]), "due_on": dt(r["due_on"]), "late": r["late"], "status": r["status"], "expected": r["expected"], "cut": r["cut"],
             "batches": [{"id": h.pk, "code": h.batch_code, "stems": h.stems} for h in r["batches"]]} for r in plan_for_day(day)]
    recent = [{"id": x["h"].pk, "code": x["h"].batch_code, "harvested": dt(x["h"].harvested_on), "planting": x["h"].planting.code, "variety": x["h"].planting.variety.name,
               "stems": x["h"].stems, "received": x["received"], "left": x["left"], "boxes": x["boxes"]} for x in recent_batches(today)] if u.has_perm("packhouse.view_receiving") else []
    return Response({"day": dt(day), "strip": [{**dt(s["d"]), "name": s["name"], "batches": s["batches"], "stems": s["stems"], "due": s["due"], "expected": s["expected"],
                                                "today": s["today"]} for s in week_strip(day, today)], "rows": rows, "recent": recent})

@desk("POST")
def harvest_batch(request):
    """Record a batch and optionally pack it, exactly like Harvest & pack. Body: {planting, harvested_on, stems, notes?, pack?, rejected?, reject_reason?,
    grades:[{grade, stems}], box_type?, bunches_per_box?, stems_per_bunch?, location?} or {harvest: id, ...packing fields} to pack an earlier batch."""
    from coldstore.models import StorageLocation
    from farm.models import Grade, RejectReason
    from production.harvesting import harvest_and_pack, unpacked
    from production.models import Harvest, Planting
    u, d = request.user, request.data
    harvest = get_object_or_404(Harvest, pk=d["harvest"]) if d.get("harvest") else None
    pack = bool(d.get("pack")) or bool(harvest)
    need(u, "production.add_harvest") if not harvest else None
    if pack: need(u, *CAN["pack"])
    gmap = {g.pk: g for g in Grade.objects.all()}
    grades = [(gmap.get(int(x["grade"])), int(x.get("stems") or 0)) for x in d.get("grades") or [] if str(x.get("grade", "")).isdigit()]
    loc = StorageLocation.objects.filter(pk=d.get("location")).first() if d.get("location") and u.has_perm("packhouse.change_box") else None
    kw = dict(pack=pack, rejected=int(d.get("rejected") or 0), reject_reason=RejectReason.objects.filter(pk=d.get("reject_reason") or 0).first(),
              grades=grades, box_type=d.get("box_type") if d.get("box_type") in ("QB", "HB", "FB") else "HB", bunches_per_box=int(d.get("bunches_per_box") or 10),
              stems_per_bunch=int(d.get("stems_per_bunch") or 0) or None, location=loc, reason=str(d.get("reason", "")))
    if harvest: out = harvest_and_pack(u, harvest=harvest, **kw)
    else:
        hd = _date(d.get("harvested_on"))
        if hd and hd > date.today(): raise ValueError("The harvest day can't be in the future.")
        out = harvest_and_pack(u, planting=Planting.objects.filter(pk=d.get("planting") or 0).first(), harvested_on=hd, stems=int(d.get("stems") or 0), notes=d.get("notes", ""), **kw)
    h = out["harvest"]
    return Response({"batch": {"id": h.pk, "code": h.batch_code, "harvested": dt(h.harvested_on), "stems": h.stems, "left_to_pack": unpacked(h)},
                     "boxes": [{"id": b.pk, "code": b.code} for b in out["boxes"]], "loose": out["loose"], "stored": out["stored"],
                     "not_stored": out["not_stored"], "allocated": out["allocated"]}, status=201)

# ---------------- forecast ----------------
@desk("GET")
def forecast_grade(request):
    """?start=YYYY-MM-DD &weeks=10 &variety= → per variety and week: cut, rejects, sellable, per grade forecast / booked / open / graded."""
    from production.grade_forecast import by_grade
    need(request.user, "production.view_planting")
    g = request.query_params
    n = min(max(int(g["weeks"]) if str(g.get("weeks", "")).isdigit() else 10, 1), 26)
    weeks, grades, rows = by_grade(monday(_date(g.get("start"), monday(date.today()) - timedelta(weeks=1))), n, g.get("variety") or None)
    return Response({"weeks": [{**dt(w), "label": week_label(w)} for w in weeks], "grades": [{"id": x.pk, "name": x.name} for x in grades],
                     "rows": [{"variety_id": r["v"].pk, "variety": r["v"].name, "reject_pct": r["reject_pct"], "mix_source": r["source"],
                               "mix": [{"grade": x.name, "pct": p} for x, p in r["mix"]],
                               "cells": [{"week": c["w"].isoformat(), "cut_forecast": c["gross"], "rejects": c["reject"], "sellable": c["sellable"], "ungraded": c["ungraded"],
                                          "cut_actual": c["cut"], "booked": c["booked"], "grades": {str(k): v for k, v in c["grades"].items()}} for c in r["cells"]]} for r in rows]})

@desk("GET")
def forecast_accuracy(request):
    from production.grade_forecast import accuracy
    need(request.user, "production.view_planting")
    n = int(request.query_params.get("n") or 8)
    n = min(max(n, 2), 26)
    weeks, rows = accuracy(monday(date.today()) - timedelta(weeks=n), n)
    return Response({"weeks": [week_label(w) for w in weeks], "rows": [{"variety_id": r["v"].pk, "variety": r["v"].name, "forecast": r["fc"], "actual": r["act"],
                     "accuracy": r["accuracy"], "bias": r["bias"], "yield_now": r["yield_now"], "yield_suggest": r["yield_suggest"],
                     "weeks": [{"forecast": c["fc"], "actual": c["act"]} for c in r["cells"]]} for r in rows]})

@desk("POST")
def forecast_apply_yield(request):
    from erp.forecast_views import set_yield
    from farm.models import Variety
    need(request.user, "farm.change_variety")
    return Response({"detail": set_yield(request.user, get_object_or_404(Variety, pk=request.data.get("variety")), request.data.get("value"))})

@desk("GET", "POST")
def grade_mix(request):
    """GET: per variety reject rate and grade shares, with what grading actually gave. POST: {entries:[{variety, reject?, shares:{grade_id: pct}, learn?}], reason?}."""
    from erp.forecast_views import apply_grade_mix
    from farm.models import Grade, Variety, VarietyGrade
    from production.grade_forecast import learned
    u = request.user
    if request.method == "POST":
        need(u, "farm.change_variety")
        changed, errors = apply_grade_mix(u, request.data.get("entries") or [], request.data.get("reason", ""))
        return Response({"changed": changed, "errors": errors}, status=400 if errors and not changed else 200)
    need(u, "farm.view_variety")
    learn, mix = learned(), {}
    for x in VarietyGrade.objects.all(): mix.setdefault(x.variety_id, {})[str(x.grade_id)] = float(x.share_pct)
    return Response({"grades": list(Grade.objects.order_by("name").values("id", "name")), "rows": [
        {"variety_id": v.pk, "variety": v.name, "reject_pct": float(v.reject_rate_pct), "shares": mix.get(v.pk, {}),
         "learned": {"reject_pct": (learn.get(v.pk) or {}).get("reject"), "shares": {str(k): x for k, x in ((learn.get(v.pk) or {}).get("mix") or {}).items()},
                     "received": (learn.get(v.pk) or {}).get("received", 0)}} for v in Variety.objects.order_by("name")]})

# ---------------- calendar ----------------
@desk("GET")
def calendar_view(request):
    """?start=YYYY-MM-DD &weeks=6 &show=deliveries,harvests,... &variety= → weeks × Day 1-7 with events."""
    from erp.planning import LAYERS, build_calendar
    u = request.user
    layers = [l for l in LAYERS if u.has_perm(l[2])]
    if not layers: raise PermissionDenied
    g = request.query_params
    start = monday(_date(g.get("start"), monday(date.today()) - timedelta(weeks=1)))
    n = min(max(int(g["weeks"]) if str(g.get("weeks", "")).isdigit() else 6, 1), 13)
    on = {x for x in str(g.get("show", "")).split(",") if x} or {l[0] for l in layers}
    on &= {l[0] for l in layers}
    grid, weeks = build_calendar(u, start, n, on, g.get("variety", "") if str(g.get("variety", "")).isdigit() else "")
    return Response({"layers": [{"id": k, "name": n_, "colour": c, "on": k in on} for k, n_, _, c in layers], "weeks": [
        {"start": w["w"].isoformat(), "label": w["label"], "now": w["now"], "summary": j(w["sum"]) if w["sum"] else None,
         "no_day": [{"kind": e["kind"], "text": e["text"], "sub": e["sub"], "colour": e["c"]} for e in w["undated"]],
         "days": [{**dt(d["d"]), "today": d["today"], "past": d["past"],
                   "events": [{"kind": e["kind"], "text": e["text"], "sub": e["sub"], "colour": e["c"], "link": e["url"]} for e in d["ev"] + d["more"]]} for d in w["days"]]}
        for w in grid]})

# ---------------- reports ----------------
def _table(out):
    rows = [{"cells": j(r["cells"]), "bold": bool(r.get("bold"))} if isinstance(r, dict) else {"cells": j(r), "bold": False} for r in out["rows"]]
    return {"headers": out["headers"], "rows": rows, "totals": j(out.get("totals")), "notes": out.get("notes", ""),
            "sheets": [{"title": s["title"], "headers": s["headers"], "rows": [{"cells": j(r), "bold": False} for r in s["rows"]]} for s in out.get("sheets", [])]}

@desk("GET")
def reports_list(request):
    from reports.builtin import REPORTS
    from reports.period import PRESETS
    from reports.views import _saved_for
    u = request.user
    return Response({"presets": [{"id": k, "name": n} for k, n, *_ in PRESETS],
                     "builtin": [{"key": r["key"], "title": r["title"], "group": r["group"], "description": r["description"], "period": r["period"], "uses_period": r["uses_period"],
                                  "options": [{"name": o[0], "label": o[1], "choices": [{"value": v, "label": l} for v, l in o[2]()]} for o in r["options"]]}
                                 for r in REPORTS if u.has_perm(r["perm"])],
                     "custom": [{"id": r.pk, "name": r.name, "description": r.description, "dataset": r.ds_label, "period": r.get_period_display()} for r in _saved_for(u)]})

@desk("GET")
def report_run(request, key):
    """Query: p=<preset> or fw/fy/tw/ty (weeks), plus the report's options. &format=xlsx downloads the Excel file the web page gives."""
    from reports import builtin
    from reports.period import from_request, preset
    from reports.views import _xlsx
    r = builtin.BY_KEY.get(key)
    if not r: raise Http404
    need(request.user, r["perm"])
    g = request.query_params
    period = from_request(g, r["period"]) if r["uses_period"] else None
    opts = {}
    for name, label, choices in r["options"]:
        ch = choices(); v = g.get(name, "")
        opts[name] = v if v in {c[0] for c in ch} else ch[0][0]
    out = builtin.run(key, period, opts) if period else r["fn"](builtin.ReportQuery(preset("this_week"), opts))
    if g.get("format") == "xlsx": return _xlsx(r["title"], period, out)
    return Response({"title": r["title"], "description": r["description"], "period": period.label if period else "", **_table(out)})

@desk("GET")
def report_custom(request, pk):
    from reports import datasets
    from reports.models import SavedReport
    from reports.views import _saved_period, _spec_of, _xlsx
    u = request.user
    s = get_object_or_404(SavedReport, pk=pk)
    if not (s.shared or s.created_by_id == u.pk or u.has_perm("reports.change_savedreport")): raise PermissionDenied
    need(u, datasets.DATASETS[s.dataset]["perm"])
    spec, period = _spec_of(s), _saved_period(s, request.query_params)
    out = datasets.run(spec["ds"], spec["dims"], spec["ms"], spec["filters"], period, spec["pivot"], spec["sort"])
    if request.query_params.get("format") == "xlsx": return _xlsx(s.name, period, out)
    return Response({"title": s.name, "description": s.description, "period": period.label, **_table(out)})

# ---------------- stock ----------------
def _box(b):
    return {"id": b.pk, "code": b.code, "status": b.status, "status_label": b.get_status_display(), "next": b.next_status(), "variety": str(b.variety),
            "grade": str(b.grading.grade), "stems": b.stems, "batch": b.harvest_batch, "location": str(b.location or ""), "days_in_store": b.days_in_store,
            "order": b.order.code if b.order_id else None, "customer": b.order.customer.name if b.order_id else None, "label": b.label_status}

@desk("GET")
def boxes(request):
    """?status=BOXED|COLD_ROOM|ALLOCATED|... &q=code → up to 300 boxes, newest first."""
    from packhouse.models import Box
    need(request.user, "packhouse.view_box")
    qs = Box.objects.select_related("order__customer", "location__room", "grading__grade", "grading__receiving__harvest__planting__variety").order_by("-pk")
    g = request.query_params
    if g.get("status"): qs = qs.filter(status=g["status"])
    if g.get("q"): qs = qs.filter(code__icontains=g["q"])
    return Response({"boxes": [_box(b) for b in qs[:300]], "counts": {s: Box.objects.filter(status=s).count() for s in ("BOXED", "COLD_ROOM", "ALLOCATED", "SHIPPED")}})

@desk("POST")
def box_move(request, pk):
    """Move a box to its next status (location required into the cold store), like the web list's Move button."""
    from packhouse.models import Box
    need(request.user, "packhouse.change_box")
    b = get_object_or_404(Box, pk=pk)
    if request.data.get("location"): b.location_id = int(request.data["location"])
    nxt = b.next_status()
    if not nxt: raise ValueError(f"A {b.get_status_display().lower()} box can't move on.")
    b.move(nxt, request.user, request.data.get("reason", ""))
    b.refresh_from_db()
    return Response(_box(b))

@desk("GET")
def trace(request, code):
    from packhouse.models import Box
    need(request.user, "packhouse.view_box")
    b = get_object_or_404(Box, code__iexact=code)
    return Response({"box": _box(b), "chain": [{"stage": k, "value": v} for k, v in b.trace()],
                     "events": [{"status": e.status, "at": e.at.isoformat(), "label": week_day(e.at), "user": str(e.user or ""), "note": e.note} for e in b.events.select_related("user")]})

# ---------------- history, help, SOP ----------------
@desk("GET")
def history(request):
    """?module=<slug> (e.g. sales-orders) or ?label=sales.order [&pk=] plus user, action, q, days, page → 100 changes a page, newest first."""
    from erp.history_views import _modules, apply_filters, nav_link, scoped
    u = request.user
    g = request.query_params
    if not g.get("module") and not g.get("label"):
        return Response({"modules": [{"slug": s, "title": t} for s, t in _modules().items() if nav_link(t, u)]})
    qs = apply_filters(scoped(u, module=g.get("module"), label=g.get("label"), pk=int(g["pk"]) if str(g.get("pk", "")).isdigit() else None), g)
    page = max(int(g["page"]), 1) if str(g.get("page", "")).isdigit() else 1
    rows = list(qs.select_related("user")[(page - 1) * 100: page * 100 + 1])
    return Response({"page": page, "more": len(rows) > 100, "rows": [{"at": a.at.isoformat(), "when": week_day(a.at) + f" · {a.at:%H:%M}", "user": str(a.user or "system"),
                     "action": a.action, "model": a.model_name, "record": a.object_repr, "reason": a.reason, "changes": a.changes} for a in rows[:100]]})

@desk("GET")
def sop(request):
    """The SOP generated for this user (?all=1 for every section): JSON, or ?format=docx|md for the file."""
    from erp.sop import build, markdown
    s = build(request.user, everything=request.query_params.get("all") == "1")
    f = request.query_params.get("format")
    if f in ("docx", "md"):
        from erp.sop_views import sop_download
        return sop_download(request._request, f)
    return Response({**s, "markdown": markdown(s)})

urls = [
    path("auth/login/", login), path("auth/logout/", logout), path("me/", me),
    path("help/", help_page), path("help/<str:name>/", help_page), path("lookups/", lookups), path("dashboard/", dashboard),
    path("deliveries/", deliveries), path("orders/", orders), path("orders/<int:pk>/", order_detail), path("orders/<int:pk>/allocate/", order_allocate),
    path("orders/import/", order_import), path("orders/import/template/", order_import_template), path("availability/", availability_view),
    path("standing-orders/", standing_orders), path("standing-orders/generate/", standing_generate), path("price-check/", price_check),
    path("harvest/day/", harvest_day), path("harvest/batch/", harvest_batch),
    path("forecast/grade/", forecast_grade), path("forecast/accuracy/", forecast_accuracy), path("forecast/apply-yield/", forecast_apply_yield), path("forecast/grade-mix/", grade_mix),
    path("calendar/", calendar_view), path("reports/", reports_list), path("reports/<str:key>/", report_run), path("reports/custom/<int:pk>/", report_custom),
    path("boxes/", boxes), path("boxes/<int:pk>/move/", box_move), path("trace/<str:code>/", trace),
    path("history/", history), path("sop/", sop),
]
