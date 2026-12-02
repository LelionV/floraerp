from datetime import date, datetime, timedelta
from django.conf import settings
from django.utils import timezone

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

def next_code(model, prefix):
    y = timezone.now().year
    n = model.objects.filter(code__startswith=f"{prefix}-{y}-").count() + 1
    return f"{prefix}-{y}-{n:05d}"

def monday(d):
    return d - timedelta(days=d.weekday())

# ---------- week and day numbers: Day 1 = Monday ... Day 7 = Sunday ----------
def _as_date(d):
    if isinstance(d, datetime):
        return (timezone.localtime(d) if timezone.is_aware(d) else d).date()
    return d

def day_no(d):
    """1 for Monday ... 7 for Sunday."""
    return _as_date(d).isoweekday()

def week_no(d):
    return _as_date(d).isocalendar()[1]

def week_day(d, short=False, year=None):
    """'Week 45 · Day 2' (or 'W45 D2' when short). The ISO year is added when it is not this year, or year=True.
    With SHOW_CALENDAR_DATES on in settings, the calendar date follows in brackets."""
    if d is None or d == "": return ""
    x = _as_date(d)
    y, w, n = x.isocalendar()
    out = f"W{w:02d} D{n}" if short else f"Week {w} · Day {n}"
    if year or (year is None and y != date.today().isocalendar()[0]): out += f" {y}" if short else f", {y}"
    if getattr(settings, "SHOW_CALENDAR_DATES", False): out += f" ({x:%d/%m/%Y})"
    return out

def week_label(d, year=None):
    """'Week 45' for the week a date falls in (ISO year added when not this year)."""
    if d is None: return ""
    y, w, _ = _as_date(d).isocalendar()
    return f"Week {w}" + (f", {y}" if year or (year is None and y != date.today().isocalendar()[0]) else "")

def from_week_day(year, week, day=1):
    """Date of ISO year/week/day (day 1 = Monday)."""
    return date.fromisocalendar(int(year), int(week), int(day))

def nearest_week(week, day=1, today=None):
    """Date for a week number given without a year: this ISO year, or next year when that week is more than 8 weeks back."""
    today = today or date.today()
    y, w, _ = today.isocalendar()
    week = int(week)
    if week < w - 8: y += 1
    try: return date.fromisocalendar(y, week, int(day))
    except ValueError: raise ValueError(f"Week {week} day {day} does not exist in {y}.")
