"""Standing orders: create the real orders a few weeks ahead. An order already made for a week (even if later cancelled) is never made again."""
from datetime import date, timedelta
from django.conf import settings
from farm.utils import monday

def weeks_ahead(): return getattr(settings, "STANDING_ORDER_WEEKS_AHEAD", 3)

def upcoming(so, ahead=None, today=None):
    """Weeks (Mondays) from this week to `ahead` weeks on where the standing order delivers."""
    today = today or date.today()
    start = monday(today)
    return [w for w in (start + timedelta(weeks=i) for i in range((ahead if ahead is not None else weeks_ahead()) + 1))
            if so.due_in(w) and w + timedelta(days=so.day_no - 1) >= today]

def generate(user, standing=None, ahead=None, today=None):
    """Create missing orders. Returns the orders created. Problems (e.g. no lines) are skipped, not raised."""
    from .availability import save_order
    from .models import Order, StandingOrder
    qs = StandingOrder.objects.filter(is_active=True).select_related("customer").prefetch_related("lines")
    if standing is not None: qs = qs.filter(pk=standing.pk)
    made = []
    for so in qs:
        lines = [{"variety": l.variety_id, "grade": l.grade_id, "boxes": l.boxes, "stem_length_cm": l.stem_length_cm, "bunches_per_box": l.bunches_per_box,
                  "price_per_stem": l.price_per_stem} for l in so.lines.all()]
        if not lines: continue
        for w in upcoming(so, ahead, today):
            if Order.objects.filter(standing_order=so, week_start=w).exists(): continue
            day = w + timedelta(days=so.day_no - 1)
            try:
                o = save_order(user, None, so.customer, day, [dict(l) for l in lines], reason=f"Generated from standing order {so.code}", status=so.order_status,
                               allocate=False, standing_order=so, customer_po=so.customer_po.replace("{week}", str(w.isocalendar()[1])),
                               destination=so.destination or so.customer.city, delivery_instructions=so.delivery_instructions)
                made.append(o)
            except ValueError:
                continue
    return made
