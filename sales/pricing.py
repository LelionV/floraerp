"""Price lists: find the price per stem for a customer, variety, grade and stem length on a delivery day.
Most specific list first: the customer's own > their customer type > everyone; later start date first.
Inside a list: grade + length > grade only > length only > variety only."""
from django.db.models import Q

def lists_for(customer, on):
    from .models import PriceList
    qs = (PriceList.objects.filter(is_active=True, currency=customer.currency)
          .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=on)).filter(Q(valid_to__isnull=True) | Q(valid_to__gte=on))
          .filter(Q(customer=customer) | Q(customer__isnull=True, customer_type=customer.customer_type) | Q(customer__isnull=True, customer_type=""))
          .prefetch_related("items"))
    rank = lambda l: (0 if l.customer_id else 1 if l.customer_type else 2, -(l.valid_from.toordinal() if l.valid_from else 0), -l.pk)
    return sorted(qs, key=rank)

def _match(items, grade_id, stem):
    best = None
    for i in items:
        if i.grade_id not in (None, grade_id) or i.stem_length_cm not in (None, stem): continue
        score = (i.grade_id is not None) * 2 + (i.stem_length_cm is not None)
        if best is None or score > best[0]: best = (score, i)
    return best[1] if best else None

def price_for(customer, variety_id, grade_id, stem_length_cm, on):
    """Decimal price per stem, or None when no list covers it."""
    for pl in lists_for(customer, on):
        hit = _match([i for i in pl.items.all() if i.variety_id == int(variety_id)], int(grade_id) if grade_id else None, int(stem_length_cm) if stem_length_cm else None)
        if hit: return hit.price_per_stem
    return None

def price_map(customer, on):
    """{variety_id: {"grade_id|*": {"cm|*": price}}} merged across the lists that apply, for the order screen to match as you type."""
    out = {}
    for pl in reversed(lists_for(customer, on)):           # least specific first, so the most specific overwrites
        for i in pl.items.all():
            out.setdefault(i.variety_id, {}).setdefault(str(i.grade_id or "*"), {})[str(i.stem_length_cm or "*")] = float(i.price_per_stem)
    return out
