from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEAD = PatternFill("solid", fgColor="123A2B")

def clean(v):
    if v is None: return ""
    if isinstance(v, bool): return "Yes" if v else "No"
    if isinstance(v, Decimal): return float(v)
    if isinstance(v, datetime): return timezone.localtime(v).replace(tzinfo=None) if timezone.is_aware(v) else v
    if isinstance(v, (int, float, date, str)): return v
    return str(v)

def workbook_response(filename, sheets):
    """sheets: [{"title", "headers", "rows", "intro": [(label, value)], "totals": [...]}] -> downloadable .xlsx"""
    wb = Workbook(); wb.remove(wb.active)
    for s in sheets:
        ws, r = wb.create_sheet(s["title"][:31]), 1
        for k, v in s.get("intro", []):
            ws.cell(r, 1, k).font = Font(bold=True); ws.cell(r, 2, clean(v)); r += 1
        if s.get("intro"): r += 1
        head = r
        for c, h in enumerate(s["headers"], 1):
            cell = ws.cell(r, c, h); cell.font = Font(bold=True, color="FFFFFF"); cell.fill = HEAD; cell.alignment = Alignment(vertical="center")
        for row in s["rows"]:
            r += 1
            for c, v in enumerate(row, 1):
                v = clean(v); cell = ws.cell(r, c, v)
                if isinstance(v, datetime): cell.number_format = "dd/mm/yyyy hh:mm"
                elif isinstance(v, date): cell.number_format = "dd/mm/yyyy"
                elif isinstance(v, float): cell.number_format = "#,##0.00"
        if s.get("totals"):
            r += 1
            for c, v in enumerate(s["totals"], 1): ws.cell(r, c, clean(v)).font = Font(bold=True)
        ws.freeze_panes = ws.cell(head + 1, 1)
        if s["rows"]: ws.auto_filter.ref = f"A{head}:{get_column_letter(len(s['headers']))}{head + len(s['rows'])}"
        for c in range(1, len(s["headers"]) + 1):
            w = max(len(str(ws.cell(i, c).value if ws.cell(i, c).value is not None else "")) for i in range(head, r + 1))
            ws.column_dimensions[get_column_letter(c)].width = min(max(w + 2, 10), 50)
    buf = BytesIO(); wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp
