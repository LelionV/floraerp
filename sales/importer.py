"""Import customer orders from an Excel (.xlsx) sheet: one row per order line.
Rows with the same customer, PO, delivery day and destination become one order.
Delivery is given as Week + Day (Day 1 = Monday ... Day 7 = Sunday), with an optional Year, or as a date."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from farm.utils import DAY_NAMES, nearest_week, week_day

COLUMNS = [  # key, header in the template, other accepted headers, required
    ("customer", "Customer", ["customer name", "customer code", "client", "buyer"], True),
    ("po", "Customer PO", ["po", "po number", "customer po number", "order ref", "reference"], False),
    ("week", "Week", ["week no", "week number", "delivery week", "wk"], False),
    ("day", "Day", ["day no", "day number", "delivery day", "weekday"], False),
    ("year", "Year", [], False),
    ("date", "Delivery date", ["date", "delivery"], False),
    ("destination", "Destination", ["airport", "city"], False),
    ("variety", "Variety", ["product", "item", "variety name"], True),
    ("grade", "Grade", ["length grade", "quality"], False),
    ("boxes", "Boxes", ["no of boxes", "qty", "quantity", "boxes ordered"], True),
    ("stem_length_cm", "Stem cm", ["stem length", "length", "stem length cm", "cm"], False),
    ("price_per_stem", "Price per stem", ["price", "unit price", "price/stem"], False),
    ("bunches_per_box", "Bunches per box", ["bunches", "bunches/box"], False),
    ("status", "Status", [], False),
    ("instructions", "Delivery instructions", ["instructions", "notes", "remarks"], False),
]
HEAD = PatternFill("solid", fgColor="123A2B")
DAYWORDS = {n.lower(): i + 1 for i, n in enumerate(DAY_NAMES)} | {n[:3].lower(): i + 1 for i, n in enumerate(DAY_NAMES)}

def _norm(s): return re.sub(r"[^a-z0-9/]+", " ", str(s or "").lower()).strip()

def _header_map(row):
    out = {}
    for idx, cell in enumerate(row):
        h = _norm(cell)
        if not h: continue
        for key, head, alts, _ in COLUMNS:
            if key not in out and (h == _norm(head) or h in {_norm(a) for a in alts}):
                out[key] = idx; break
    return out

def _int(v, what, lo=None, hi=None, required=False):
    if v in (None, ""):
        if required: raise ValueError(f"{what} is missing")
        return None
    try: n = int(float(str(v).strip()))
    except ValueError: raise ValueError(f"{what} “{v}” is not a whole number")
    if (lo is not None and n < lo) or (hi is not None and n > hi): raise ValueError(f"{what} must be between {lo} and {hi}")
    return n

def _day(v):
    if v in (None, ""): return None
    s = str(v).strip().lower()
    if s in DAYWORDS: return DAYWORDS[s]
    m = re.search(r"\d+", s)
    if not m: raise ValueError(f"Day “{v}” is not a day: use 1 (Monday) to 7 (Sunday)")
    n = int(m.group())
    if not 1 <= n <= 7: raise ValueError(f"Day {n} is not a day: use 1 (Monday) to 7 (Sunday)")
    return n

def _date(v):
    if v in (None, ""): return None
    if isinstance(v, datetime): return v.date()
    if isinstance(v, date): return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try: return datetime.strptime(s, fmt).date()
        except ValueError: pass
    raise ValueError(f"Delivery date “{v}” is not a date")

def parse(fileobj, today=None):
    """Read the workbook. Returns (orders, problems). Each order: {customer, customer_name, po, delivery, destination, status,
    instructions, lines: [...], errors: [...], duplicate: bool}. Problems are sheet-level messages."""
    from farm.models import Grade, Variety
    from .models import Customer, Order
    today = today or date.today()
    try: wb = load_workbook(fileobj, data_only=True, read_only=True)
    except Exception: return [], ["That file could not be read as an Excel workbook (.xlsx)."]
    ws = wb["Orders"] if "Orders" in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    hdr_i, cols = None, {}
    for i, r in enumerate(rows[:20]):
        m = _header_map(r)
        if "variety" in m and "boxes" in m: hdr_i, cols = i, m; break
    if hdr_i is None: return [], ["No header row found. The sheet needs at least the columns Customer, Variety and Boxes (download the template to see the layout)."]
    missing = [head for key, head, _, req in COLUMNS if req and key not in cols]
    if missing: return [], [f"Missing column(s): {', '.join(missing)}."]
    if not any(k in cols for k in ("week", "date")): return [], ["Add a Week column (with Day) or a Delivery date column."]
    customers = {}
    for c in Customer.objects.filter(is_active=True):
        customers[_norm(c.name)] = c; customers[_norm(c.code)] = c
    varieties = {_norm(v.name): v for v in Variety.objects.all()}
    grades = {_norm(g.name): g for g in Grade.objects.all()}
    only_grade = next(iter(grades.values())) if len(grades) == 1 else None
    orders = {}
    for n, r in enumerate(rows[hdr_i + 1:], start=hdr_i + 2):
        val = lambda k: (r[cols[k]] if k in cols and cols[k] < len(r) else None)
        if all(v in (None, "") for v in r): continue
        if str(val("customer") or "").strip().lower().startswith("example") or str(val("variety") or "").strip().startswith("#"): continue
        errs = []
        cust = customers.get(_norm(val("customer")))
        if not cust: errs.append(f"customer “{val('customer') or ''}” not found" if val("customer") else "customer is missing")
        delivery = None
        try:
            delivery = _date(val("date"))
            if not delivery:
                wk = _int(val("week"), "Week", 1, 53, required=True)
                dy = _day(val("day")) or 1
                yr = _int(val("year"), "Year", 2000, 2100)
                delivery = date.fromisocalendar(yr, wk, dy) if yr else nearest_week(wk, dy, today)
        except ValueError as e: errs.append(str(e))
        v = varieties.get(_norm(val("variety")))
        if not v: errs.append(f"variety “{val('variety') or ''}” not found" if val("variety") else "variety is missing")
        g = grades.get(_norm(val("grade"))) if val("grade") not in (None, "") else only_grade
        if not g: errs.append(f"grade “{val('grade')}” not found" if val("grade") not in (None, "") else "grade is missing")
        boxes = stem = bpb = None; price = Decimal("0")
        try: boxes = _int(val("boxes"), "Boxes", 1, 100000, required=True)
        except ValueError as e: errs.append(str(e))
        try: stem = _int(val("stem_length_cm"), "Stem cm", 1, 300)
        except ValueError as e: errs.append(str(e))
        try: bpb = _int(val("bunches_per_box"), "Bunches per box", 1, 200)
        except ValueError as e: errs.append(str(e))
        if val("price_per_stem") not in (None, ""):
            try: price = Decimal(str(val("price_per_stem")).replace(",", ".").strip()).quantize(Decimal("0.001"))
            except InvalidOperation: errs.append(f"price “{val('price_per_stem')}” is not a number")
        st = str(val("status") or "").strip().upper()
        status = "DRAFT" if st.startswith("DRAFT") else "CONFIRMED"
        po, dest = str(val("po") or "").strip(), str(val("destination") or "").strip()
        key = (cust.pk if cust else f"?{val('customer')}", po, delivery.isoformat() if delivery else "?", dest)
        o = orders.setdefault(key, {"customer": cust.pk if cust else None, "customer_name": cust.name if cust else str(val("customer") or "?"), "po": po,
                                    "delivery": delivery.isoformat() if delivery else "", "delivery_label": week_day(delivery) if delivery else "?",
                                    "destination": dest or (cust.city if cust else ""), "status": status, "instructions": str(val("instructions") or "").strip(),
                                    "lines": [], "errors": [], "rows": []})
        o["rows"].append(n)
        if errs:
            o["errors"].append(f"Row {n}: " + "; ".join(errs)); continue
        if delivery < today: o["errors"].append(f"Row {n}: delivery {week_day(delivery)} is in the past"); continue
        ex = next((l for l in o["lines"] if l["variety"] == v.pk and l["grade"] == g.pk and l["stem_length_cm"] == (stem or v.stem_length_min_cm)), None)
        if ex: ex["boxes"] += boxes; continue
        o["lines"].append({"variety": v.pk, "vname": v.name, "grade": g.pk, "gname": g.name, "boxes": boxes, "stem_length_cm": stem or v.stem_length_min_cm,
                           "price_per_stem": str(price), "bunches_per_box": bpb or 10, "stems": boxes * (bpb or 10) * v.stems_per_bunch})
    out = list(orders.values())
    for o in out:
        o["duplicate"] = bool(o["po"] and o["customer"] and Order.objects.filter(customer_id=o["customer"], customer_po__iexact=o["po"]).exclude(status="CANCELLED").exists())
        o["boxes"] = sum(l["boxes"] for l in o["lines"]); o["stems"] = sum(l["stems"] for l in o["lines"])
    if not out: return [], ["The sheet has a header row but no order lines under it."]
    return sorted(out, key=lambda o: (o["delivery"], o["customer_name"])), []

@transaction.atomic
def create(user, orders, allocate=False, include_duplicates=False):
    """Create the orders that have no errors, all or nothing. Returns (created orders, skipped count)."""
    from .availability import save_order
    from .models import Customer
    made, skipped = [], 0
    for o in orders:
        if o["errors"] or not o["lines"] or (o["duplicate"] and not include_duplicates): skipped += 1; continue
        lines = [{k: l[k] for k in ("variety", "grade", "boxes", "stem_length_cm", "price_per_stem", "bunches_per_box")} for l in o["lines"]]
        made.append(save_order(user, None, Customer.objects.get(pk=o["customer"]), date.fromisoformat(o["delivery"]), lines, reason="Imported from Excel",
                               status=o["status"], allocate=allocate, customer_po=o["po"], destination=o["destination"], delivery_instructions=o["instructions"]))
    return made, skipped

def template_workbook():
    """The import template: an Orders sheet with example rows, instructions and lists of valid customers, varieties and grades."""
    from farm.models import Grade, Variety
    from .models import Customer
    wb = Workbook(); ws = wb.active; ws.title = "Orders"
    heads = [h for _, h, _, _ in COLUMNS]
    for c, h in enumerate(heads, 1):
        cell = ws.cell(1, c, h); cell.font = Font(bold=True, color="FFFFFF"); cell.fill = HEAD; cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[cell.column_letter].width = max(12, len(h) + 4)
    cust = Customer.objects.filter(is_active=True).order_by("name").first()
    vs = list(Variety.objects.order_by("name")[:2]); g = Grade.objects.order_by("name").first()
    wk = date.today().isocalendar()[1] % 52 + 1
    ex = [[f"Example: {cust.name if cust else 'Customer name'}", "PO-1001", wk, 2, "", "", "AMS", vs[0].name if vs else "Variety", g.name if g else "Grade", 5, 50, 0.25, 10, "Confirmed", ""],
          [f"Example: {cust.name if cust else 'Customer name'}", "PO-1001", wk, 2, "", "", "AMS", vs[-1].name if vs else "Variety", g.name if g else "Grade", 3, 60, 0.30, 10, "Confirmed", ""]]
    for r, row in enumerate(ex, 2):
        for c, v in enumerate(row, 1): ws.cell(r, c, v).font = Font(italic=True, color="888888")
    ws.freeze_panes = "A2"
    dv = DataValidation(type="whole", operator="between", formula1="1", formula2="7", showErrorMessage=True, error="Day 1 = Monday ... Day 7 = Sunday")
    dv.add("D2:D2000"); ws.add_data_validation(dv)
    dw = DataValidation(type="whole", operator="between", formula1="1", formula2="53", showErrorMessage=True, error="Week 1 to 53")
    dw.add("C2:C2000"); ws.add_data_validation(dw)
    lists = [("Customers", ["Name", "Code", "Country", "City"], [[c.name, c.code, c.country, c.city] for c in Customer.objects.filter(is_active=True).order_by("name")]),
             ("Varieties", ["Variety", "Colour", "Stems per bunch", "Stem cm (min)"], [[v.name, v.colour, v.stems_per_bunch, v.stem_length_min_cm] for v in Variety.objects.order_by("name")]),
             ("Grades", ["Grade"], [[x.name] for x in Grade.objects.order_by("name")])]
    for title, h, data in lists:
        s = wb.create_sheet(title)
        for c, x in enumerate(h, 1): cell = s.cell(1, c, x); cell.font = Font(bold=True, color="FFFFFF"); cell.fill = HEAD; s.column_dimensions[cell.column_letter].width = 24
        for r, row in enumerate(data, 2):
            for c, x in enumerate(row, 1): s.cell(r, c, x)
    if Grade.objects.exists():
        dg = DataValidation(type="list", formula1=f"=Grades!$A$2:$A${Grade.objects.count() + 1}", showErrorMessage=False)
        dg.add("I2:I2000"); ws.add_data_validation(dg)
    if Variety.objects.exists():
        dvv = DataValidation(type="list", formula1=f"=Varieties!$A$2:$A${Variety.objects.count() + 1}", showErrorMessage=False)
        dvv.add("H2:H2000"); ws.add_data_validation(dvv)
    info = wb.create_sheet("Instructions", 0)
    text = ["How to import orders",
            "",
            "Fill in the Orders sheet: one row per order line. Grey example rows (Customer starting with “Example”) are ignored; delete or overwrite them.",
            "Rows with the same Customer, Customer PO, delivery day and Destination become one order.",
            "Delivery: give Week and Day (Day 1 = Monday, Day 2 = Tuesday ... Day 7 = Sunday). Year is optional: without it the coming occurrence of that week is used.",
            "   You can give a Delivery date instead of Week and Day.",
            "Customer: the customer name or code as in the system (see the Customers sheet).",
            "Variety and Grade: names as in the system (see the Varieties and Grades sheets). Grade can be left empty when there is only one grade.",
            "Boxes is required. Stem cm, Price per stem and Bunches per box are optional (defaults: the variety's minimum stem length, 0, 10).",
            "Status: Confirmed (default) or Draft.",
            "",
            "Upload the file on Sales & Orders → Import orders. You see every order before anything is saved."]
    for i, t in enumerate(text, 1):
        info.cell(i, 1, t).font = Font(bold=(i == 1), size=14 if i == 1 else 11)
    info.column_dimensions["A"].width = 140
    wb.active = 1
    buf = BytesIO(); wb.save(buf)
    return buf.getvalue()
