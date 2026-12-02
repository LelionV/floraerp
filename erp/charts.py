"""Data for the overview charts. Each chart: {"id", "title", "note", "kind": "line"|"bar"|"hbar", "labels": [...],
"series": [{"name", "values": [...]}], "unit"}. Only charts the user is allowed to see are returned."""
from collections import defaultdict
from datetime import date, timedelta
from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
from farm.utils import monday, week_label

def _wk(w): return f"W{w.isocalendar()[1]}"

def dashboard_charts(u):
    out, today = [], date.today()
    this = monday(today)
    if u.has_perm("sales.view_order") or u.has_perm("production.view_harvestforecast"):
        from sales.availability import matrix
        weeks, _, totals = matrix(this, 8, 4)
        out.append({"id": "weekly", "kind": "line", "title": "Stems per week", "unit": "stems", "wide": True,
                    "note": "Last 8 weeks and the next 4. Forecast and harvested are stems cut; sellable stems (less rejects) are on the Forecast page.", "labels": [_wk(w) for w in weeks], "now": weeks.index(this),
                    "series": [{"name": "Forecast (cut)", "values": [t["gross"] for t in totals]},
                               {"name": "Booked", "values": [t["booked"] for t in totals]},
                               {"name": "Harvested", "values": [t["actual"] if w <= this else None for w, t in zip(weeks, totals)]}]})
    if u.has_perm("sales.view_order"):
        from sales.models import Order, OrderLine
        days = [0] * 7
        for o in Order.objects.exclude(status="CANCELLED").filter(requested_delivery__range=(this, this + timedelta(days=6))).prefetch_related("lines"):
            days[o.requested_delivery.isoweekday() - 1] += sum(l.boxes_ordered for l in o.lines.all())
        out.append({"id": "days", "kind": "bar", "title": "Boxes due this week", "unit": "boxes", "note": f"{week_label(this)}, by delivery day.",
                    "labels": [f"Day {i}" for i in range(1, 8)], "now": today.isoweekday() - 1, "series": [{"name": "Boxes", "values": days}]})
        cust = defaultdict(int)
        for l in OrderLine.objects.exclude(order__status="CANCELLED").filter(order__week_start__range=(this - timedelta(weeks=3), this)).select_related("order__customer"):
            cust[l.order.customer.name] += l.stems
        top = sorted(cust.items(), key=lambda kv: -kv[1])
        if len(top) > 8: top = top[:7] + [("Other customers", sum(v for _, v in top[7:]))]
        out.append({"id": "customers", "kind": "hbar", "title": "Top customers", "unit": "stems", "note": "Stems booked, last 4 weeks including this one.",
                    "labels": [k for k, _ in top], "series": [{"name": "Stems", "values": [v for _, v in top]}]})
        var = defaultdict(int)
        for l in OrderLine.objects.exclude(order__status="CANCELLED").filter(order__week_start__range=(this, this + timedelta(weeks=3))).select_related("variety"):
            var[l.variety.name] += l.stems
        top = sorted(var.items(), key=lambda kv: -kv[1])
        if len(top) > 8: top = top[:7] + [("Other varieties", sum(v for _, v in top[7:]))]
        out.append({"id": "varieties", "kind": "hbar", "title": "Booked by variety", "unit": "stems", "note": "Stems booked, this week and the next 3.",
                    "labels": [k for k, _ in top], "series": [{"name": "Stems", "values": [v for _, v in top]}]})
    if u.has_perm("packhouse.view_receiving"):
        from packhouse.models import Receiving
        weeks = [this - timedelta(weeks=i) for i in range(7, -1, -1)]
        rec = defaultdict(lambda: [0, 0])
        for r in Receiving.objects.filter(received_at__date__gte=weeks[0]).values("received_at", "stems_received", "stems_rejected"):
            k = monday(timezone.localtime(r["received_at"]).date()); rec[k][0] += r["stems_received"]; rec[k][1] += r["stems_rejected"]
        out.append({"id": "rejects", "kind": "line", "title": "Packhouse reject rate", "unit": "%", "note": "Stems rejected as a share of stems received, last 8 weeks.",
                    "labels": [_wk(w) for w in weeks], "now": len(weeks) - 1,
                    "series": [{"name": "Reject %", "values": [round(rec[w][1] * 100 / rec[w][0], 1) if rec[w][0] else None for w in weeks]}]})
    if u.has_perm("packhouse.view_box"):
        from packhouse.models import Box
        mx, now = settings.COLD_STORE_MAX_DAYS, timezone.now()
        b = [0, 0, 0, 0]
        for s in Box.objects.filter(status__in=["COLD_ROOM", "ALLOCATED"]).values_list("stored_at", flat=True):
            d = (now - s).days if s else 0
            b[0 if d <= 2 else 1 if d <= 5 else 2 if d <= mx else 3] += 1
        out.append({"id": "age", "kind": "bar", "title": "Cold-store stock by age", "unit": "boxes", "note": f"Boxes in the cold store now. Over {mx} days: sell first.",
                    "labels": ["0–2 days", "3–5 days", f"6–{mx} days", f"Over {mx} days"], "flag": 3, "series": [{"name": "Boxes", "values": b}]})
    return out
