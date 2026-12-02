"""Week and day-number filters, loaded for every template (see TEMPLATES builtins in settings).
Day 1 = Monday ... Day 7 = Sunday.
  {{ d|wkday }}        -> Week 45 · Day 2
  {{ d|wkday_short }}  -> W45 D2
  {{ d|dayno }}        -> Day 2
  {{ d|weekno }}       -> Week 45
  {{ dt|wkday_time }}  -> Week 45 · Day 2 · 14:30
  {{ value|cell }}     -> a list cell: dates as week/day, everything else as is
"""
from datetime import date, datetime
from django import template
from django.utils import timezone
from farm import utils

register = template.Library()

@register.filter
def wkday(d): return utils.week_day(d) if d else ""

@register.filter
def wkday_short(d): return utils.week_day(d, short=True) if d else ""

@register.filter
def dayno(d): return f"Day {utils.day_no(d)}" if d else ""

@register.filter
def dayname(d): return utils.DAY_NAMES[utils.day_no(d) - 1] if d else ""

@register.filter
def weekno(d, year=None): return utils.week_label(d, year=year or None) if d else ""

@register.filter
def wkday_time(d):
    if not d: return ""
    if isinstance(d, datetime):
        t = timezone.localtime(d) if timezone.is_aware(d) else d
        return f"{utils.week_day(t)} · {t:%H:%M}"
    return utils.week_day(d)

@register.filter
def cell(v):
    if isinstance(v, datetime): return wkday_time(v)
    if isinstance(v, date): return utils.week_day(v)
    return v

@register.filter
def isodate(d): return d.isoformat() if isinstance(d, (date, datetime)) else ""

@register.filter
def get(d, k):
    try: return d.get(k) if hasattr(d, "get") else d[k]
    except (KeyError, IndexError, TypeError): return None

@register.filter
def isnum(v): return isinstance(v, (int, float)) and not isinstance(v, bool)

@register.filter
def num(v):
    """Thousands separators for report numbers; other values pass through (dates as week/day)."""
    if isinstance(v, bool): return "Yes" if v else "No"
    if isinstance(v, int): return f"{v:,}"
    if isinstance(v, float): return f"{int(v):,}" if v.is_integer() else f"{v:,.3f}" if abs(v) < 10 else f"{v:,.2f}"
    return cell(v)

@register.filter
def split_pairs(s):
    """"1:Today,7:Week" -> [("1", "Today"), ("7", "Week")] for small fixed choice lists in templates."""
    return [tuple(x.split(":", 1)) for x in s.split(",")]
