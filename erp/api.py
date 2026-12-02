from datetime import date
from django.apps import apps
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import CharField, TextField
from django.shortcuts import get_object_or_404
from rest_framework import filters, permissions, routers, serializers, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from audit.context import audit_ctx
from coldstore.models import overview as cold_overview
from packhouse.models import Box
from urllib.parse import quote
from django.db.models import Q
from farm.utils import monday
from sales.availability import availability, create_order, surplus
from sales.models import Customer, Order

VIEW = ["%(app_label)s.view_%(model_name)s"]
READONLY = {"BoxEvent", "AuditLog"}

class ModelPerms(permissions.DjangoModelPermissions):
    perms_map = {**permissions.DjangoModelPermissions.perms_map, "GET": VIEW, "HEAD": VIEW}

class Audited:
    """Edits and deletes must carry a reason: body field `reason` or header `X-Change-Reason`."""
    def _reason(self):
        r = self.request.data.get("reason") or self.request.headers.get("X-Change-Reason", "")
        if not r: raise ValidationError({"reason": "A reason for this change is required."})
        return r
    def perform_create(self, s):
        with audit_ctx(self.request.user, "Created via API"): s.save()
    def perform_update(self, s):
        with audit_ctx(self.request.user, self._reason()): s.save()
    def perform_destroy(self, inst):
        with audit_ctx(self.request.user, self._reason()): inst.delete()

class BoxActions:
    @action(detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated])
    def transition(self, request, pk=None):
        """Move to the next status. Optional body: location (id) for cold-store entry, reason."""
        if not request.user.has_perm("packhouse.change_box"): return Response({"detail": "Permission denied."}, status=403)
        box = self.get_object()
        if request.data.get("location"): box.location_id = int(request.data["location"])
        try: box.move(box.next_status(), request.user, request.data.get("reason", ""))
        except ValueError as e: return Response({"detail": str(e)}, status=400)
        return Response(self.get_serializer(box).data)

class OrderActions:
    @action(detail=True, methods=["post"], permission_classes=[permissions.IsAuthenticated])
    def allocate(self, request, pk=None):
        """FIFO-allocate matching cold-store boxes to every open order line."""
        if not (request.user.has_perm("sales.change_order") and request.user.has_perm("packhouse.change_box")):
            return Response({"detail": "Permission denied."}, status=403)
        o = self.get_object()
        n = o.auto_allocate(request.user)
        return Response({"allocated_now": n, "boxes_allocated": o.boxes_allocated, "boxes_ordered": o.boxes_ordered, "status": o.status})

    @action(detail=False, methods=["post"], permission_classes=[permissions.IsAuthenticated])
    def build(self, request):
        """Create an order with all its lines in one call.
        Body: {customer, delivery_date, customer_po, destination, delivery_instructions, status, lines: [{variety, grade, boxes, stem_length_cm, price_per_stem}]}"""
        u, d = request.user, request.data
        if not (u.has_perm("sales.add_order") and u.has_perm("sales.add_orderline")): return Response({"detail": "Permission denied."}, status=403)
        try:
            o = create_order(u, get_object_or_404(Customer, pk=d.get("customer")), date.fromisoformat(d.get("delivery_date") or d.get("week_start", "")), d.get("lines") or [],
                             status=d.get("status", "CONFIRMED"), customer_po=d.get("customer_po", ""), destination=d.get("destination", ""),
                             delivery_instructions=d.get("delivery_instructions", ""))
        except (ValueError, KeyError, ArithmeticError, ObjectDoesNotExist) as e:
            return Response({"detail": str(e) or "Check the lines."}, status=400)
        return Response({"id": o.pk, "code": o.code, "delivery_date": o.requested_delivery, "week_start": o.week_start, "boxes_ordered": o.boxes_ordered, "value": o.total_value}, status=201)

def build(model):
    ro = [f for f, on in (("code", hasattr(model, "PREFIX")), ("status", model is Box)) if on]
    meta = type("Meta", (), {"model": model, "fields": "__all__", "read_only_fields": ro})
    ser = type(f"{model.__name__}Serializer", (serializers.ModelSerializer,), {"Meta": meta})
    base = viewsets.ReadOnlyModelViewSet if model.__name__ in READONLY else viewsets.ModelViewSet
    mix = ((BoxActions,) if model is Box else (OrderActions,) if model is Order else ()) + (() if model.__name__ in READONLY else (Audited,))
    return type(f"{model.__name__}ViewSet", mix + (base,), {
        "queryset": model.objects.all().order_by("-pk"), "serializer_class": ser, "permission_classes": [ModelPerms],
        "filter_backends": [filters.SearchFilter, filters.OrderingFilter],
        "search_fields": [f.name for f in model._meta.concrete_fields if isinstance(f, (CharField, TextField))]})

router = routers.DefaultRouter()
for label in ("farm", "production", "packhouse", "sales", "exports", "coldstore", "audit"):
    for m in apps.get_app_config(label).get_models():
        router.register(f"{label}/{m._meta.model_name}", build(m), basename=f"{label}_{m._meta.model_name}")

@api_view(["GET"])
def trace(request, code):
    if not request.user.has_perm("packhouse.view_box"): return Response({"detail": "Permission denied."}, status=403)
    box = get_object_or_404(Box, code=code)
    return Response({"box": code, "chain": [{"stage": k, "value": v} for k, v in box.trace()]})

@api_view(["GET"])
def overview(request):
    if not request.user.has_perm("coldstore.view_coldroom"): return Response({"detail": "Permission denied."}, status=403)
    return Response([{"room": r["room"].name, "target_c": r["room"].target_temp_c, "occupied": r["occupied"], "capacity": r["capacity"],
                      "last_temp_c": r["last"].temperature_c if r["last"] else None, "temp_ok": r["ok"]} for r in cold_overview()])

@api_view(["GET"])
def availability_view(request):
    """?week=YYYY-MM-DD (any day in the week). Scheduled vs booked vs open, plus unsold cold-store stock, per variety."""
    if not request.user.has_perm("sales.view_order"): return Response({"detail": "Permission denied."}, status=403)
    try: wk = monday(date.fromisoformat(request.query_params.get("week", "")))
    except ValueError: return Response({"detail": "week must be a date such as 2026-10-05."}, status=400)
    q, num = request.query_params, lambda k: int(q[k]) if q.get(k, "").isdigit() else None
    return Response(availability(wk, customer=num("customer"), exclude_order=num("exclude_order"), all_varieties=q.get("all") == "1"))

@api_view(["GET"])
def surplus_view(request):
    if not request.user.has_perm("packhouse.view_surplus"): return Response({"detail": "Permission denied."}, status=403)
    return Response([{"variety": g["variety"].name, "grade": g["grade"].name, "boxes": g["boxes"], "stems": g["stems"], "oldest_days": g["oldest"],
                      "vase_life_left_days": g["life_left"], "locations": g["locations"]} for g in surplus()])

@api_view(["GET"])
def last_order(request, pk):
    """The customer's most recent order, so a repeat order can be booked in one click."""
    if not request.user.has_perm("sales.view_order"): return Response({"detail": "Permission denied."}, status=403)
    o = Order.objects.filter(customer_id=pk).exclude(status="CANCELLED").order_by("-pk").first()
    if not o: return Response({})
    return Response({"code": o.code, "boxes": o.boxes_ordered, "lines": [
        {"id": None, "variety": l.variety_id, "vname": str(l.variety), "grade": l.grade_id, "gname": str(l.grade), "boxes": l.boxes_ordered,
         "stem_length_cm": l.stem_length_cm, "price_per_stem": float(l.price_per_stem), "allocated": 0} for l in o.lines.select_related("variety", "grade")]})

@api_view(["GET"])
def search(request):
    """Quick find across orders, customers, boxes, shipments, plantings and varieties the user is allowed to view."""
    from exports.models import Shipment
    from farm.models import Variety
    from production.models import Planting
    q, u = request.query_params.get("q", "").strip(), request.user
    if len(q) < 2: return Response([])
    specs = [("sales.view_order", "Order", Order, ["code", "customer__name", "customer_po"], lambda o: (f"{o.code} · {o.customer}", f"/order/{o.pk}/")),
             ("sales.view_customer", "Customer", Customer, ["name", "code", "contact_person", "email"], lambda c: (f"{c.name} ({c.code})", f"/m/sales.customer/?q={c.code}")),
             ("packhouse.view_box", "Box", Box, ["code"], lambda b: (f"{b.code} · {b.get_status_display()}", f"/trace/?code={b.code}")),
             ("exports.view_shipment", "Shipment", Shipment, ["code", "awb"], lambda s: (f"{s.code} {s.awb}".strip(), f"/shipment/{s.pk}/packing-list/")),
             ("production.view_planting", "Planting", Planting, ["code", "bed_reference"], lambda p: (f"{p.code} · {p.variety}", f"/m/production.planting/?q={quote(p.code)}")),
             ("farm.view_variety", "Variety", Variety, ["name", "colour"], lambda v: (v.name, f"/m/farm.variety/?q={quote(v.name)}"))]
    out = []
    for perm, kind, model, fields, fmt in specs:
        if not u.has_perm(perm): continue
        cond = Q()
        for f in fields: cond |= Q(**{f + "__icontains": q})
        for o in model.objects.filter(cond).order_by("-pk")[:5]:
            label, url = fmt(o); out.append({"type": kind, "label": label, "url": url})
    return Response(out)
