"""Report periods in weeks. A period is a run of ISO weeks: from the Monday of the first week to the Sunday of the last.
Query string: p=<preset> or fw/fy (from week, year) and tw/ty (to week, year)."""
from datetime import date, timedelta
from farm.utils import monday, week_label

PRESETS = [("this_week", "This week", 0, 0), ("next_week", "Next week", 1, 1), ("last_week", "Last week", -1, -1),
           ("next_4", "This + next 3 weeks", 0, 3), ("last_4", "Last 4 weeks", -3, 0), ("next_13", "Next 13 weeks", 0, 12),
           ("last_13", "Last 13 weeks", -12, 0), ("this_year", "This year to date", None, None)]
PRESET_KEYS = {k for k, *_ in PRESETS}

class Period:
    def __init__(self, start, end, preset=""):
        self.start, self.end, self.preset = monday(start), monday(end) + timedelta(days=6), preset
        if self.end < self.start: self.start, self.end = monday(end), monday(start) + timedelta(days=6)
    @property
    def weeks(self):
        out, w = [], self.start
        while w <= self.end: out.append(w); w += timedelta(weeks=1)
        return out
    @property
    def label(self):
        a, b = week_label(self.start, year=True), week_label(self.end, year=True)
        return a if a == b else f"{a} to {b}"
    def query(self):
        fy, fw, _ = self.start.isocalendar(); ty, tw, _ = self.end.isocalendar()
        return f"fw={fw}&fy={fy}&tw={tw}&ty={ty}"
    def fields(self):
        fy, fw, _ = self.start.isocalendar(); ty, tw, _ = self.end.isocalendar()
        return {"fw": fw, "fy": fy, "tw": tw, "ty": ty}

def preset(key, today=None):
    t = monday(today or date.today())
    for k, _, a, b in PRESETS:
        if k == key:
            if a is None: return Period(date.fromisocalendar(t.isocalendar()[0], 1, 1), t, k)
            return Period(t + timedelta(weeks=a), t + timedelta(weeks=b), k)
    raise KeyError(key)

def from_request(get, default="next_4"):
    """Period from a query dict; falls back to the preset `default`."""
    p = get.get("p", "")
    if p in PRESET_KEYS: return preset(p)
    try:
        start = date.fromisocalendar(int(get["fy"]), int(get["fw"]), 1)
        end = date.fromisocalendar(int(get.get("ty") or get["fy"]), int(get.get("tw") or get["fw"]), 1)
        return Period(start, end)
    except (KeyError, ValueError, TypeError):
        return preset(default)
