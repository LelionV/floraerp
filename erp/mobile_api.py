"""Mobile stock API: book boxes into and out of the cold store from a phone.

Base path /api/mobile/v1/. Sign in once with POST login/, then send the header  Authorization: Token <token>.
A box's QR code contains its box code (for example BX-2026-00012). See docs/mobile_api.md.
"""
from django.conf import settings
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Count
from django.urls import path
from django.utils import timezone
from rest_framework import permissions
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response
from audit.context import audit_ctx
from coldstore.models import StorageLocation, overview
from exports.models import Shipment
from packhouse.models import Box, BoxEvent
from sales.models import Order

class Problem(ValueError):
    """A business rule the scan broke. `code` is a stable machine-readable reason for the app."""
    def __init__(self, code, message):
        super().__init__(message); self.code = code

def mobile(*methods):
    def deco(fn):
        fn = permission_classes([permissions.IsAuthenticated])(fn)
        fn = authentication_classes([TokenAuthentication, SessionAuthentication])(fn)
        return api_view(list(methods))(fn)
    return deco

def err(message, code, status):
    return Response({"detail": message, "error_code": code}, status=status)

PACK = ("packhouse.add_receiving", "packhouse.add_grading", "packhouse.add_box")

def profile(u):
    can = u.has_perm("packhouse.change_box")
    return {"user": {"id": u.pk, "username": u.get_username(), "name": u.get_full_name() or u.get_username()},
            "can": {"book_in": can, "book_out": can, "write_off": can, "view_orders": u.has_perm("sales.view_order"), "dispatch": can and u.has_perm("exports.change_shipment"),
                    "view_boxes": u.has_perm("packhouse.view_box"), "reprint": can, "stocktake": u.has_perm("packhouse.view_box"),
                    "harvest": u.has_perm("production.add_harvest"), "view_harvest": u.has_perm("production.view_harvest"), "pack": u.has_perms(PACK),
                    "temperature": u.has_perm("coldstore.add_temperaturereading"), "treatment": u.has_perm("production.add_croptreatment"),
                    "view_plantings": u.has_perm("production.view_planting")},
            "config": {"label_mm": [settings.LABEL_WIDTH_MM, settings.LABEL_HEIGHT_MM], "stale_days": settings.COLD_STORE_MAX_DAYS, "qr_content": "box code"}}

ALLOWED = {"BOXED": ["book_in", "write_off"], "COLD_ROOM": ["relocate", "book_out", "write_off"], "ALLOCATED": ["relocate", "book_out", "write_off"],
           "SHIPPED": ["dispatch"], "DISPATCHED": [], "WRITTEN_OFF": []}

def box_payload(b):
    o, s = b.order, b.shipment
    return {"code": b.code, "status": b.status, "status_label": b.get_status_display(), "allowed": ALLOWED.get(b.status, []),
            "variety": str(b.variety), "grade": str(b.grading.grade), "box_type": b.get_box_type_display(),
            "bunches": b.bunches, "stems_per_bunch": b.stems_per_bunch, "stems": b.stems,
            "planting_week": b.planting_week, "harvest_week": b.harvest_week, "harvest_batch": b.harvest_batch,
            "location": {"id": b.location_id, "name": str(b.location)} if b.location_id else None, "days_in_store": b.days_in_store,
            "order": {"code": o.code, "customer": o.customer.name, "delivery_date": o.requested_delivery} if o else None,
            "shipment": {"code": s.code, "status": s.status} if s else None, "label": b.label_status}

def scanned(value):
    """The code inside a scan: QR labels hold a link like https://erp…/s/?c=BX-2026-00012; older labels hold the bare code."""
    from urllib.parse import parse_qs, urlparse
    s = str(value or "").strip()
    if "://" in s or s.startswith("/s/"):
        c = parse_qs(urlparse(s).query).get("c")
        if c: return c[0].strip()
    return s

def get_box(code):
    code = scanned(code)
    b = (Box.objects.select_related("order__customer", "shipment", "location__room", "grading__grade", "grading__receiving__harvest__planting__variety")
         .filter(code__iexact=(code or "").strip()).first())
    if not b: raise Problem("box_not_found", f"No box with code {code}.")
    return b

def find_location(value):
    """Accepts a location id, 'Room / Label' (what a location QR holds) or a label that is unique."""
    s = scanned(value)
    if not s: raise Problem("location_required", "Scan or choose a cold-store location.")
    qs = StorageLocation.objects.select_related("room").filter(room__is_active=True)
    if s.isdigit(): loc = qs.filter(pk=int(s)).first()
    elif "/" in s:
        room, label = [x.strip() for x in s.split("/", 1)]
        loc = qs.filter(room__name__iexact=room, label__iexact=label).first()
    else:
        found = list(qs.filter(label__iexact=s)[:2])
        if len(found) > 1: raise Problem("location_ambiguous", f"More than one location is called {s}. Use 'Room / {s}'.")
        loc = found[0] if found else None
    if not loc: raise Problem("location_not_found", f"No active cold-store location {s}.")
    return loc

# ---------- sign in ----------
@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def login(request):
    u = authenticate(request, username=request.data.get("username", ""), password=request.data.get("password", ""))
    if not u or not u.is_active: return err("Wrong username or password.", "bad_credentials", 401)
    token, _ = Token.objects.get_or_create(user=u)
    return Response({"token": token.key, **profile(u)})

@mobile("POST")
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response({"ok": True})

@mobile("GET")
def me(request): return Response(profile(request.user))

# ---------- look things up ----------
@mobile("GET")
def box_detail(request, code):
    if not request.user.has_perm("packhouse.view_box"): return err("Your role can't view boxes.", "forbidden", 403)
    try: b = get_box(code)
    except Problem as e: return err(str(e), e.code, 404)
    data = box_payload(b)
    data["events"] = [{"status": e.status, "at": e.at, "when": when(e.at), "user": e.user.get_username() if e.user else None, "stems": e.quantity, "note": e.note}
                      for e in b.events.select_related("user").order_by("-at")[:50]]
    data["trace"] = [{"stage": k, "value": v} for k, v in b.trace()]
    data["changes"] = record_history(request.user, "packhouse.box", b.pk)
    return Response(data)

@mobile("GET")
def locations(request):
    qs = StorageLocation.objects.filter(room__is_active=True).select_related("room").annotate(used=Count("boxes"))
    if request.query_params.get("room"): qs = qs.filter(room__name__iexact=request.query_params["room"])
    out = [{"id": l.pk, "name": str(l), "room": l.room.name, "label": l.label, "capacity": l.capacity_boxes, "used": l.used, "free": l.capacity_boxes - l.used}
           for l in qs.order_by("room__name", "label")]
    if request.query_params.get("free") == "1": out = [l for l in out if l["free"] > 0]
    return Response(out)

@mobile("GET")
def stock(request):
    """Boxes in stock, for stock-taking. ?location=<id or 'Room / Label'>  ?status=COLD_ROOM,ALLOCATED"""
    if not request.user.has_perm("packhouse.view_box"): return err("Your role can't view boxes.", "forbidden", 403)
    statuses = [s for s in request.query_params.get("status", "COLD_ROOM,ALLOCATED").split(",") if s]
    qs = Box.objects.filter(status__in=statuses).select_related("order__customer", "location__room", "grading__grade", "grading__receiving__harvest__planting__variety").order_by("location__room__name", "location__label", "code")
    if request.query_params.get("location"):
        try: qs = qs.filter(location=find_location(request.query_params["location"]))
        except Problem as e: return err(str(e), e.code, 404)
    boxes = [{"code": b.code, "variety": str(b.variety), "grade": str(b.grading.grade), "stems": b.stems, "status": b.status,
              "location": str(b.location) if b.location_id else None, "customer": b.order.customer.name if b.order_id else None, "days_in_store": b.days_in_store} for b in qs[:501]]
    return Response({"count": len(boxes[:500]), "truncated": len(boxes) > 500, "boxes": boxes[:500]})

@mobile("GET")
def summary(request):
    if not request.user.has_perm("packhouse.view_box"): return err("Your role can't view boxes.", "forbidden", 403)
    by = dict(Box.objects.values_list("status").annotate(n=Count("pk")))
    unsold = Box.objects.filter(status="COLD_ROOM", order__isnull=True).count()
    return Response({"by_status": {s: by.get(s, 0) for s, _ in Box.STATES}, "unsold_in_cold_store": unsold,
                     "cold_rooms": [{"room": r["room"].name, "occupied": r["occupied"], "capacity": r["capacity"],
                                     "last_temp_c": r["last"].temperature_c if r["last"] else None, "temp_ok": r["ok"]} for r in overview()]})

@mobile("GET")
def open_orders(request):
    if not request.user.has_perm("sales.view_order"): return err("Your role can't view orders.", "forbidden", 403)
    qs = Order.objects.exclude(status__in=["SHIPPED", "CANCELLED"]).select_related("customer").order_by("requested_delivery", "pk")[:200]
    return Response([{"code": o.code, "customer": o.customer.name, "destination": o.destination, "delivery_date": o.requested_delivery, "status": o.status,
                      "boxes_ordered": o.boxes_ordered, "boxes_allocated": o.boxes_allocated} for o in qs])

@mobile("GET")
def pick_list(request):
    """?order=ORD-2026-00001 : what to pick, with the cold-store location of every allocated box."""
    if not request.user.has_perm("sales.view_order"): return err("Your role can't view orders.", "forbidden", 403)
    o = Order.objects.select_related("customer").filter(code__iexact=request.query_params.get("order", "").strip()).first()
    if not o: return err("No such order.", "order_not_found", 404)
    lines = [{"variety": str(l.variety), "grade": str(l.grade), "boxes_ordered": l.boxes_ordered, "boxes_allocated": l.allocated,
              "boxes": [{"code": b.code, "location": str(b.location) if b.location_id else None, "status": b.status, "stems": b.stems}
                        for b in l.allocated_boxes.select_related("location__room", "grading__grade").order_by("location__room__name", "location__label", "code")]}
             for l in o.lines.select_related("variety", "grade")]
    return Response({"order": o.code, "customer": o.customer.name, "destination": o.destination, "delivery_date": o.requested_delivery, "lines": lines})

@mobile("GET")
def open_shipments(request):
    qs = Shipment.objects.exclude(status="DISPATCHED").select_related("customer").annotate(n=Count("boxes")).order_by("etd", "pk")[:100]
    return Response([{"code": s.code, "customer": s.customer.name if s.customer else None, "destination": s.destination, "flight": f"{s.airline} {s.flight_no}".strip(),
                      "etd": s.etd, "status": s.status, "boxes_loaded": s.n} for s in qs])

# ---------- book in / out ----------
def act_in(u, box, it, ref):
    note = str(it.get("note", ""))
    if box.status == "BOXED":
        box.location = find_location(it.get("location"))
        box.move("COLD_ROOM", u, note, client_ref=ref)          # may allocate the box to a waiting order straight away
    elif box.status in ("COLD_ROOM", "ALLOCATED"):
        loc = find_location(it.get("location"))
        if box.location_id == loc.pk: raise Problem("already_there", f"{box.code} is already in {loc}.")
        box.relocate(loc, u, note, client_ref=ref)
    else:
        raise Problem("wrong_status", f"{box.code} is {box.get_status_display().lower()} and can't be booked in.")
    return box

def act_out(u, box, it, ref):
    start, dispatch = box.status, bool(it.get("dispatch"))
    ship_code, order_code = scanned(it.get("shipment") or ""), scanned(it.get("order") or "")
    if start == "BOXED": raise Problem("not_in_store", f"{box.code} has not been booked into the cold store yet.")
    if start in ("DISPATCHED", "WRITTEN_OFF"): raise Problem("wrong_status", f"{box.code} is {box.get_status_display().lower()}.")
    if box.status == "COLD_ROOM":
        order = Order.objects.filter(code__iexact=order_code).first() if order_code else box.order
        if not order: raise Problem("not_allocated", f"{box.code} is not allocated to an order. Send an order code to book it out.")
        box.order = order
        box.order_line = next((l for l in order.lines.all() if l.variety_id == box.variety.pk and l.grade_id == box.grading.grade_id and l.allocated < l.boxes_ordered), None)
        box.move("ALLOCATED", u, f"Allocated to {order.code} when booked out", client_ref=ref)
        order.refresh_status(u)
    if box.status == "ALLOCATED":
        if not ship_code and not box.shipment_id: raise Problem("shipment_required", "Send the shipment code to book this box out.")
        if ship_code:
            s = Shipment.objects.filter(code__iexact=ship_code).first()
            if not s: raise Problem("shipment_not_found", f"No shipment {ship_code}.")
            if s.status == "DISPATCHED": raise Problem("shipment_closed", f"{s.code} has already been dispatched.")
            if s.customer_id and s.customer_id != box.order.customer_id:
                raise Problem("wrong_customer", f"{s.code} is for {s.customer} but this box is allocated to {box.order.customer}.")
            box.shipment = s
        box.move("SHIPPED", u, f"Loaded on {box.shipment.code}", client_ref=ref)
        if box.shipment.status == "PLANNED":
            box.shipment.status = "LOADED"
            with audit_ctx(u, "First box loaded"): box.shipment.save()
    if dispatch and box.status == "SHIPPED": box.move("DISPATCHED", u, "Dispatched from the phone", client_ref=ref)
    if box.status == start: raise Problem("nothing_to_do", f"{box.code} is already {box.get_status_display().lower()}. Send dispatch=true to dispatch it.")
    return box

def act_writeoff(u, box, it, ref):
    box.write_off(u, str(it.get("reason", "")).strip(), client_ref=ref)
    return box

def run(request, action):
    """Apply `action` to one item or a batch. Each item succeeds or fails on its own, so a bad scan never blocks the rest."""
    u, d = request.user, request.data
    if not u.has_perm("packhouse.change_box"): return err("Your role can't book stock in or out.", "forbidden", 403)
    items = d.get("items") if isinstance(d.get("items"), list) else ([d] if d.get("code") else [])
    if not items: return err("Send {code, ...} or {items: [{code, ...}]}.", "no_items", 400)
    if len(items) > 200: return err("At most 200 items per request.", "too_many", 400)
    results = []
    for it in items:
        code, ref = scanned(it.get("code", "")), str(it.get("client_ref", ""))[:60]
        try:
            with transaction.atomic():
                box = get_box(code)
                if ref and BoxEvent.objects.filter(client_ref=ref).exists():
                    results.append({"code": box.code, "ok": True, "duplicate": True, "box": box_payload(box)}); continue
                box = action(u, box, it, ref)
            results.append({"code": box.code, "ok": True, "duplicate": False, "box": box_payload(box)})
        except ValueError as e:
            results.append({"code": code, "ok": False, "error": str(e), "error_code": getattr(e, "code", "location_full" if "is full" in str(e) else "not_allowed")})
    return Response({"ok": all(r["ok"] for r in results), "results": results})

@mobile("POST")
def stock_in(request):
    """Book into the cold store. {code, location, note?, client_ref?} or {items: [...]}. Scanning a box that is already stored moves it."""
    return run(request, act_in)

@mobile("POST")
def stock_out(request):
    """Book out. {code, shipment?, order?, dispatch?, client_ref?}. Allocates if needed, loads on the shipment, optionally dispatches."""
    return run(request, act_out)

@mobile("POST")
def stock_writeoff(request):
    """Take a box out of stock. {code, reason, client_ref?}. A reason is required."""
    return run(request, act_writeoff)

@mobile("POST")
def dispatch_shipment(request, code):
    """Dispatch a shipment: every loaded box becomes Dispatched."""
    u = request.user
    if not (u.has_perm("packhouse.change_box") and u.has_perm("exports.change_shipment")): return err("Your role can't dispatch shipments.", "forbidden", 403)
    s = Shipment.objects.filter(code__iexact=code).first()
    if not s: return err("No such shipment.", "shipment_not_found", 404)
    if s.status == "DISPATCHED": return err(f"{s.code} has already been dispatched.", "shipment_closed", 400)
    with transaction.atomic():
        n = 0
        for b in s.boxes.filter(status="SHIPPED"):
            b.move("DISPATCHED", u, f"Dispatched with {s.code}"); n += 1
        s.status, s.dispatched_at = "DISPATCHED", timezone.now()
        with audit_ctx(u, "Dispatched from the phone"): s.save()
    return Response({"ok": True, "shipment": s.code, "boxes_dispatched": n})

# ---------- v1.7: box history, harvesting, grading, cold-store checks ----------
from datetime import date, timedelta
from farm.utils import week_day

def when(t):
    """'Week 45 · Day 3 · 14:05' in local time."""
    t = timezone.localtime(t) if timezone.is_aware(t) else t
    return f"{week_day(t.date())} · {t:%H:%M}"

def dlabel(d): return {"iso": d.isoformat(), "label": week_day(d)} if d else None

def record_history(user, label, pk, limit=30):
    """Audit entries (who changed what and why) for one record, if the user may see them."""
    from erp.history_views import scoped
    try: qs = scoped(user, label=label, pk=pk).select_related("user")[:limit]
    except Exception: return []
    return [{"when": when(a.at), "user": str(a.user or "system"), "action": a.action, "reason": a.reason, "changes": a.changes} for a in qs]

def guard(fn):
    """Business-rule errors come back as 400 {detail, error_code} instead of a crash."""
    def wrapped(request, *a, **kw):
        try: return fn(request, *a, **kw)
        except Problem as e: return err(str(e), e.code, 400)
        except ValueError as e: return err(str(e), "not_allowed", 400)
    wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
    return wrapped

def num(v, default=0):
    try: return int(float(v))
    except (TypeError, ValueError): return default

@mobile("GET")
def lookups(request):
    """Everything the phone needs for its pick lists: grades, reject reasons, box types, rooms, locations, treatment kinds."""
    from coldstore.models import ColdRoom
    from farm.models import Grade, RejectReason
    from production.models import CropTreatment
    return Response({"grades": [{"id": g.pk, "name": g.name} for g in Grade.objects.order_by("name")],
                     "reject_reasons": [{"id": r.pk, "name": r.name} for r in RejectReason.objects.order_by("name")],
                     "box_types": [{"id": k, "name": v} for k, v in Box._meta.get_field("box_type").choices],
                     "rooms": [{"id": r.pk, "name": r.name, "min": r.min_temp_c, "max": r.max_temp_c, "target": r.target_temp_c} for r in ColdRoom.objects.filter(is_active=True).order_by("name")],
                     "locations": [{"id": l.pk, "name": str(l)} for l in StorageLocation.objects.filter(room__is_active=True).select_related("room").order_by("room__name", "label")],
                     "treatment_kinds": [{"id": k, "name": v} for k, v in CropTreatment.KINDS],
                     "today": dlabel(date.today())})

@mobile("POST")
@guard
def box_reprint(request, code):
    """Flag a box label for reprinting (damaged or wrong). It then shows under Box labels on the web."""
    if not request.user.has_perm("packhouse.change_box"): return err("Your role can't change boxes.", "forbidden", 403)
    b = get_box(code)
    b.label_printed_at, b.label_printed_for = None, ""
    with audit_ctx(request.user, str(request.data.get("reason") or "Label reprint asked for from the phone")): b.save()
    return Response({"ok": True, "box": box_payload(b)})

def planting_payload(p, day=None):
    from production.harvest_plan import plan_for_day
    day = day or date.today()
    row = next((r for r in plan_for_day(day) if r["p"].pk == p.pk), None)
    blocked = [t for t in p.treatments.all() if t.applied_on <= day < t.safe_from]
    return {"id": p.pk, "code": p.code, "variety": p.variety.name, "block": p.block.code, "stems_per_bunch": p.variety.stems_per_bunch or 10, "stage": p.get_stage_display(), "plants": p.plants_required,
            "interval_days": p.interval, "planted": dlabel(p.planted_on), "first_harvest": dlabel(p.first_harvest_date),
            "today": {"status": row["status"], "expected": row["expected"], "cut": row["cut"], "late_days": max(row["late"], 0),
                      "last_batch": dlabel(row["last"]), "due_on": dlabel(row["due_on"])} if row else None,
            "blocked": [{"product": t.product or t.get_kind_display(), "until": dlabel(t.safe_from)} for t in blocked],
            "recent_batches": [{"code": h.batch_code, "day": dlabel(h.harvested_on), "stems": h.stems} for h in p.harvests.order_by("-harvested_on", "-pk")[:5]]}

def find_planting(value):
    from production.models import Planting
    s = scanned(value)
    qs = Planting.objects.select_related("variety", "block")
    p = qs.filter(pk=int(s)).first() if s.isdigit() else qs.filter(code__iexact=s).first()
    if not p: raise Problem("planting_not_found", f"No planting {s}.")
    return p

@mobile("GET")
@guard
def planting_detail(request, code):
    """A planting by its code (what a bed / planting QR holds): today's harvest status, pre-harvest blocks, recent batches."""
    if not request.user.has_perm("production.view_planting"): return err("Your role can't view plantings.", "forbidden", 403)
    return Response(planting_payload(find_planting(code)))

def batch_payload(h):
    from production.harvesting import unpacked
    recs = list(h.receipts.prefetch_related("gradings__grade", "gradings__boxes"))
    return {"id": h.pk, "code": h.batch_code, "day": dlabel(h.harvested_on), "planting": h.planting.code, "variety": h.planting.variety.name,
            "block": h.planting.block.code, "stems": h.stems, "left_to_pack": unpacked(h), "rejected": sum(r.stems_rejected for r in recs),
            "graded": [{"grade": g.grade.name, "stems": g.stems, "boxes": [b.code for b in g.boxes.all()]} for r in recs for g in r.gradings.all()],
            "recorded_by": h.recorded_by.get_username() if h.recorded_by else None, "stems_per_bunch": h.planting.variety.stems_per_bunch or 10}

@mobile("GET")
def harvest_day(request):
    """?day=YYYY-MM-DD. Plantings to cut (overdue first), and recent batches with stems still to pack."""
    from production.harvest_plan import plan_for_day, recent_batches
    u = request.user
    if not u.has_perm("production.view_harvest"): return err("Your role can't view harvests.", "forbidden", 403)
    try: day = date.fromisoformat(request.query_params.get("day", ""))
    except ValueError: day = date.today()
    rows = [{"planting": r["p"].code, "variety": r["p"].variety.name, "block": r["p"].block.code, "status": r["status"], "expected": r["expected"],
             "cut": r["cut"], "late_days": max(r["late"], 0), "interval_days": r["interval"], "batches": [h.batch_code for h in r["batches"]]}
            for r in plan_for_day(day) if r["status"] != "not_due" or r["batches"]]
    recent = [{"code": x["h"].batch_code, "day": dlabel(x["h"].harvested_on), "planting": x["h"].planting.code, "variety": x["h"].planting.variety.name,
               "stems": x["h"].stems, "left_to_pack": x["left"]} for x in recent_batches(date.today()) if x["left"] > 0]
    return Response({"day": dlabel(day), "rows": rows, "to_pack": recent})

def _pack_kwargs(d, user):
    from farm.models import Grade, RejectReason
    gmap = {g.pk: g for g in Grade.objects.all()}
    grades = [(gmap.get(num(x.get("grade"))), num(x.get("stems"))) for x in d.get("grades") or []]
    if any(g is None for g, s in grades if s): raise Problem("grade_not_found", "Choose a grade for every line.")
    loc = None
    if d.get("location"):
        if not user.has_perm("packhouse.change_box"): raise Problem("forbidden", "Your role can't put boxes into the cold store.")
        loc = find_location(d["location"])
    rejected = num(d.get("rejected"))
    reason = RejectReason.objects.filter(pk=num(d.get("reject_reason"))).first()
    if rejected and not reason: raise Problem("reason_required", "Choose the reject reason.")
    bt = d.get("box_type") if d.get("box_type") in dict(Box._meta.get_field("box_type").choices) else "HB"
    return dict(rejected=rejected, reject_reason=reason, grades=grades, box_type=bt, bunches_per_box=num(d.get("bunches_per_box"), 10) or 10,
                stems_per_bunch=num(d.get("stems_per_bunch")) or None, location=loc, client_ref=str(d.get("client_ref", ""))[:60])

def _pack_result(out, duplicate=False, request=None):
    boxes = list(out.get("boxes", []))
    if duplicate:                                   # a resend: give back the boxes the first send made
        from packhouse.models import Box as B
        boxes = list(B.objects.filter(grading__receiving__harvest=out["harvest"]).order_by("code"))
    return {"ok": True, "duplicate": duplicate, "batch": batch_payload(out["harvest"]), "boxes": [b.code for b in boxes],
            "labels": [label_payload(request, b) for b in boxes] if request else [],
            "loose_stems": out.get("loose", 0), "stored": out.get("stored", 0), "not_stored": out.get("not_stored", 0), "allocated": out.get("allocated", 0)}

@mobile("POST")
@guard
def harvest_record(request):
    """Record a harvest batch from the field. {planting (code or id), stems, day?, notes?, client_ref?, pack?, grades:[{grade, stems}], rejected?,
    reject_reason?, box_type?, bunches_per_box?, stems_per_bunch?, location?}. With pack=true it is graded and boxed in the same step."""
    from production.harvesting import harvest_and_pack
    from production.models import Harvest
    u, d = request.user, request.data
    if not u.has_perm("production.add_harvest"): return err("Your role can't record harvests.", "forbidden", 403)
    ref = str(d.get("client_ref", ""))[:60]
    if ref and (h := Harvest.objects.filter(client_ref=ref).first()): return Response(_pack_result({"harvest": h}, True, request))
    pack = bool(d.get("pack"))
    if pack and not u.has_perms(PACK): return err("Your role can't grade and pack.", "forbidden", 403)
    try: day = date.fromisoformat(str(d.get("day") or date.today()))
    except ValueError: raise Problem("bad_day", "The harvest day is not a valid date.")
    if day > date.today(): raise Problem("future_day", "The harvest day can't be in the future.")
    kw = _pack_kwargs(d, u) if pack else {"client_ref": ref}
    out = harvest_and_pack(u, planting=find_planting(d.get("planting")), harvested_on=day, stems=num(d.get("stems")), notes=str(d.get("notes", "")),
                           pack=pack, reason="Harvest recorded on the phone", **kw)
    return Response(_pack_result(out, request=request), status=201)

def find_batch(code):
    from production.models import Harvest
    code = scanned(code)
    h = Harvest.objects.select_related("planting__variety", "planting__block", "recorded_by").filter(batch_code__iexact=code).first()
    if not h: raise Problem("batch_not_found", f"No harvest batch {code}.")
    return h

@mobile("GET")
@guard
def batch_detail(request, code):
    if not request.user.has_perm("production.view_harvest"): return err("Your role can't view harvests.", "forbidden", 403)
    h = find_batch(code)
    return Response({**batch_payload(h), "changes": record_history(request.user, "production.harvest", h.pk)})

@mobile("POST")
@guard
def batch_pack(request, code):
    """Grade and box stems of a batch that are not packed yet (the packhouse working on its own). Same packing fields as harvest/."""
    from packhouse.models import Receiving
    from production.harvesting import harvest_and_pack
    u, d = request.user, request.data
    if not u.has_perms(PACK): return err("Your role can't grade and pack.", "forbidden", 403)
    h = find_batch(code)
    ref = str(d.get("client_ref", ""))[:60]
    if ref and Receiving.objects.filter(client_ref=ref).exists(): return Response(_pack_result({"harvest": h}, True, request))
    kw = _pack_kwargs(d, u)
    if not (kw["grades"] or kw["rejected"]): raise Problem("nothing_to_pack", "Enter the graded stems or the rejects.")
    out = harvest_and_pack(u, harvest=h, pack=True, reason="Graded on the phone", **kw)
    return Response(_pack_result(out, request=request), status=201)

@mobile("GET")
def rooms(request):
    """Cold rooms with the last reading and whether it is in range."""
    from coldstore.models import ColdRoom
    out = []
    for r in ColdRoom.objects.filter(is_active=True).order_by("name"):
        last = r.readings.order_by("-recorded_at").first()
        out.append({"id": r.pk, "name": r.name, "min": r.min_temp_c, "max": r.max_temp_c, "target": r.target_temp_c, "occupied": r.occupied(), "capacity": r.capacity_boxes,
                    "last": {"temp": last.temperature_c, "humidity": last.humidity_pct, "when": when(last.recorded_at), "ok": last.in_range} if last else None})
    return Response(out)

@mobile("POST")
@guard
def temperature(request):
    """{room (id or name), temperature_c, humidity_pct?} → the reading and whether it is in range."""
    from decimal import Decimal, InvalidOperation
    from coldstore.models import ColdRoom, TemperatureReading
    u, d = request.user, request.data
    if not u.has_perm("coldstore.add_temperaturereading"): return err("Your role can't log temperatures.", "forbidden", 403)
    s = str(d.get("room", "")).strip()
    room = ColdRoom.objects.filter(pk=int(s)).first() if s.isdigit() else ColdRoom.objects.filter(name__iexact=s).first()
    if not room: raise Problem("room_not_found", f"No cold room {s}.")
    try:
        t = Decimal(str(d.get("temperature_c"))).quantize(Decimal("0.1"))
        hum = Decimal(str(d["humidity_pct"])).quantize(Decimal("0.1")) if d.get("humidity_pct") not in (None, "") else None
    except (InvalidOperation, KeyError): raise Problem("bad_number", "Enter the temperature as a number, for example 2.5.")
    if not Decimal("-30") <= t <= Decimal("40"): raise Problem("bad_number", "That temperature looks wrong.")
    with audit_ctx(u, "Logged on the phone"):
        r = TemperatureReading.objects.create(room=room, temperature_c=t, humidity_pct=hum, recorded_by=u)
    return Response({"ok": True, "room": room.name, "temp": r.temperature_c, "in_range": r.in_range, "when": when(r.recorded_at),
                     "message": "In range." if r.in_range else f"Out of range ({room.min_temp_c} to {room.max_temp_c} °C). Tell the cold-store supervisor."}, status=201)

@mobile("POST")
@guard
def treatment(request):
    """Record a spray or fertigation on a planting. {planting, kind, product, dose?, pre_harvest_interval_days?, notes?}"""
    from production.models import CropTreatment
    u, d = request.user, request.data
    if not u.has_perm("production.add_croptreatment"): return err("Your role can't record treatments.", "forbidden", 403)
    p = find_planting(d.get("planting"))
    kind = str(d.get("kind", "")).upper()
    if kind not in dict(CropTreatment.KINDS): raise Problem("bad_kind", "Choose what kind of treatment it was.")
    if not str(d.get("product", "")).strip(): raise Problem("product_required", "Enter the product.")
    with audit_ctx(u, "Recorded on the phone"):
        t = CropTreatment(planting=p, kind=kind, product=str(d["product"]).strip()[:100], dose=str(d.get("dose", ""))[:50], applied_on=date.today(),
                          pre_harvest_interval_days=num(d.get("pre_harvest_interval_days")), applied_by=u, notes=str(d.get("notes", "")))
        t.full_clean(exclude=["applied_by"]); t.save()
    return Response({"ok": True, "planting": p.code, "safe_from": dlabel(t.safe_from),
                     "message": f"No harvest of {p.code} before {week_day(t.safe_from)}." if t.pre_harvest_interval_days else "Recorded."}, status=201)

@mobile("POST")
@guard
def stocktake(request):
    """Count one location. {location, codes:[...], fix?}. Compares the scanned boxes with what the system has there.
    fix=true moves boxes that were found here but are recorded elsewhere into this location."""
    u, d = request.user, request.data
    if not u.has_perm("packhouse.view_box"): return err("Your role can't view boxes.", "forbidden", 403)
    loc = find_location(d.get("location"))
    counted = {scanned(c).upper() for c in d.get("codes") or [] if scanned(c)}
    expected = {b.code.upper(): b for b in Box.objects.filter(location=loc, status__in=["COLD_ROOM", "ALLOCATED"])}
    found = {b.code.upper(): b for b in Box.objects.filter(code__in=list(counted)).select_related("location__room")}
    others = {c: found[c] for c in counted - set(expected) if c in found}
    moved = []
    if d.get("fix"):
        if not u.has_perm("packhouse.change_box"): return err("Your role can't move boxes.", "forbidden", 403)
        for c, b in others.items():
            try:
                with transaction.atomic():
                    if b.status == "BOXED": b.location = loc; b.move("COLD_ROOM", u, f"Found in {loc} at stock take")
                    elif b.status in ("COLD_ROOM", "ALLOCATED"): b.relocate(loc, u, f"Found in {loc} at stock take")
                    else: continue
                moved.append(b.code)
            except ValueError: pass
    return Response({"location": str(loc), "expected": len(expected), "scanned": len(counted),
                     "ok": sorted(b.code for c, b in expected.items() if c in counted),
                     "missing": [{"code": b.code, "status": b.status, "variety": str(b.variety)} for c, b in sorted(expected.items()) if c not in counted],
                     "elsewhere": [{"code": b.code, "status": b.status, "recorded_at": str(b.location or "no location")} for c, b in sorted(others.items())],
                     "unknown": sorted(counted - set(expected) - set(found)), "moved": moved})

@mobile("GET")
@guard
def shipment_detail(request, code):
    """A shipment with its boxes per variety and grade, for checking a load."""
    code = scanned(code)
    s = Shipment.objects.select_related("customer").filter(code__iexact=code).first()
    if not s: raise Problem("shipment_not_found", f"No shipment {code}.")
    rows = {}
    for b in s.boxes.select_related("grading__grade", "grading__receiving__harvest__planting__variety"):
        k = (str(b.variety), str(b.grading.grade)); r = rows.setdefault(k, {"variety": k[0], "grade": k[1], "boxes": 0, "stems": 0}); r["boxes"] += 1; r["stems"] += b.stems
    return Response({"code": s.code, "customer": s.customer.name if s.customer else None, "destination": s.destination, "flight": f"{s.airline} {s.flight_no}".strip(),
                     "awb": s.awb, "etd": when(s.etd) if s.etd else None, "status": s.status, "lines": list(rows.values()),
                     "boxes": sum(r["boxes"] for r in rows.values()), "stems": sum(r["stems"] for r in rows.values())})

# ---------- v1.8: box labels printed from the phone ----------
def label_payload(request, b):
    """Everything printed on a box label, plus the QR content (a link to the box, see erp.views.qr_payload)."""
    from erp.views import qr_payload
    b.refresh_from_db()
    o = b.order
    return {"code": b.code, "qr": qr_payload(request, b.code), "company": settings.COMPANY.get("name", ""),
            "variety": str(b.variety), "grade": str(b.grading.grade), "bunches": b.bunches, "stems_per_bunch": b.stems_per_bunch, "stems": b.stems,
            "box_type": b.get_box_type_display(), "planting_week": b.planting_week, "harvest_week": b.harvest_week, "harvest_batch": b.harvest_batch,
            "customer": o.customer.name if o else None, "order": o.code if o else None, "destination": o.destination if o else None,
            "deliver": week_day(o.requested_delivery, short=True) if o and o.requested_delivery else None,
            "status": b.status, "label": b.label_status}

@mobile("GET")
def labels(request):
    """Labels to print on the phone. ?codes=BX-1,BX-2  or ?batch=HB-…  or ?pending=1 (boxes whose label is missing or out of date)."""
    if not request.user.has_perm("packhouse.view_box"): return err("Your role can't view boxes.", "forbidden", 403)
    g = request.query_params
    qs = Box.objects.select_related("order__customer", "grading__grade", "grading__receiving__harvest__planting__variety").order_by("code")
    if g.get("codes"): qs = qs.filter(code__in=[scanned(c).upper() for c in g["codes"].split(",") if c.strip()])
    elif g.get("batch"): qs = qs.filter(grading__receiving__harvest__batch_code__iexact=scanned(g["batch"]))
    elif g.get("pending"): qs = qs.exclude(status__in=["DISPATCHED", "WRITTEN_OFF", "SHIPPED"]).order_by("-pk")
    else: qs = qs.none()
    boxes = list(qs[:400])
    if g.get("pending"): boxes = [b for b in boxes if b.label_status != "Printed"][:200]
    return Response({"size_mm": [settings.LABEL_WIDTH_MM, settings.LABEL_HEIGHT_MM], "labels": [label_payload(request, b) for b in boxes]})

@mobile("POST")
def labels_printed(request):
    """{codes:[...]} → mark these labels as printed (for the customer each box is allocated to now)."""
    if not request.user.has_perm("packhouse.change_box"): return err("Your role can't change boxes.", "forbidden", 403)
    n = 0
    for b in Box.objects.filter(code__in=[scanned(c).upper() for c in request.data.get("codes") or []]).select_related("order"):
        Box.objects.filter(pk=b.pk).update(label_printed_at=timezone.now(), label_printed_for=b.order.code if b.order_id else ""); n += 1
    return Response({"ok": True, "marked": n})


urls_v17 = [
    path("lookups/", lookups), path("boxes/<str:code>/reprint/", box_reprint),
    path("plantings/<str:code>/", planting_detail), path("harvest/day/", harvest_day), path("harvest/", harvest_record),
    path("batches/<str:code>/", batch_detail), path("batches/<str:code>/pack/", batch_pack),
    path("rooms/", rooms), path("temperature/", temperature), path("treatments/", treatment),
    path("stocktake/", stocktake), path("shipments/<str:code>/", shipment_detail),
    path("labels/", labels), path("labels/printed/", labels_printed),
]

urls = [
    path("login/", login), path("logout/", logout), path("me/", me),
    path("boxes/<str:code>/", box_detail), path("locations/", locations),
    path("stock/", stock), path("stock/summary/", summary),
    path("stock/in/", stock_in), path("stock/out/", stock_out), path("stock/writeoff/", stock_writeoff),
    path("orders/open/", open_orders), path("pick-list/", pick_list),
    path("shipments/open/", open_shipments), path("shipments/<str:code>/dispatch/", dispatch_shipment),
] + urls_v17
