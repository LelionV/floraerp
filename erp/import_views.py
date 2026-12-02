"""Import orders from Excel: download the template, upload, check every order, then create them."""
from datetime import date
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render

KEY = "order_import"

def _check(u):
    if not (u.has_perm("sales.add_order") and u.has_perm("sales.add_orderline")): raise PermissionDenied

@login_required
def template(request):
    from sales.importer import template_workbook
    _check(request.user)
    r = HttpResponse(template_workbook(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = 'attachment; filename="order-import-template.xlsx"'
    return r

@login_required
def import_orders(request):
    from sales.importer import create, parse
    u = request.user
    _check(u)
    orders, problems = request.session.get(KEY, {}).get("orders", []), []
    fname = request.session.get(KEY, {}).get("file", "")
    if request.method == "POST" and request.POST.get("action") == "upload":
        f = request.FILES.get("file")
        if not f: messages.error(request, "Choose the Excel file to upload.")
        elif not f.name.lower().endswith((".xlsx", ".xlsm")): messages.error(request, "Upload an .xlsx file (Excel workbook). Save .xls or .csv files as .xlsx first.")
        elif f.size > 5 * 1024 * 1024: messages.error(request, "That file is over 5 MB. Split it into smaller files.")
        else:
            orders, problems = parse(f)
            fname = f.name
            request.session[KEY] = {"orders": orders, "file": f.name}
            for p in problems: messages.error(request, p)
    elif request.method == "POST" and request.POST.get("action") == "confirm":
        if not orders: messages.error(request, "Nothing to import. Upload the file again.")
        else:
            try:
                made, skipped = create(u, orders, allocate=request.POST.get("allocate") == "on", include_duplicates=request.POST.get("duplicates") == "on")
            except (ValueError, KeyError) as e:
                messages.error(request, f"Nothing was imported: {e}")
                return redirect("order_import")
            request.session.pop(KEY, None)
            messages.success(request, f"Imported {len(made)} order(s)" + (f"; {skipped} skipped (errors or PO already in the system)" if skipped else "") + ".")
            if made: request.session["order_import_done"] = [o.pk for o in made]
            return redirect("order_import")
    elif request.method == "POST" and request.POST.get("action") == "clear":
        request.session.pop(KEY, None)
        return redirect("order_import")
    done = []
    if request.method == "GET" and request.session.get("order_import_done"):
        from sales.models import Order
        done = list(Order.objects.filter(pk__in=request.session.pop("order_import_done")).select_related("customer").order_by("requested_delivery", "customer__name"))
    good = [o for o in orders if not o["errors"] and o["lines"] and not o["duplicate"]]
    return render(request, "order_import.html", {"orders": orders, "file": fname, "good": len(good), "bad": sum(1 for o in orders if o["errors"]),
        "dups": sum(1 for o in orders if o["duplicate"] and not o["errors"]), "boxes": sum(o["boxes"] for o in good), "done": done})
