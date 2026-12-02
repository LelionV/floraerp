"""Text for the i (info) button on every page, and the page-by-page part of the generated SOP.
Each page: title, purpose, steps (what to do, in order), fields (what the boxes and columns mean), tips, mistakes (what goes wrong
and how to avoid it) and related pages. Form and list pages also explain each field of their record automatically.
Day 1 = Monday ... Day 7 = Sunday everywhere."""

def P(title, purpose, steps=(), fields=(), tips=(), mistakes=(), related=()):
    return {"title": title, "purpose": purpose, "steps": list(steps), "fields": list(fields), "tips": list(tips), "mistakes": list(mistakes), "related": list(related)}

PAGES = {
    "dashboard": P("Overview", "The farm at a glance: stems per week, what is due this week, who is buying, stock age in the cold store and the next deliveries.",
        ["Start the day here: look at “Boxes due this week” for today's Day number.", "Check “Cold-store stock by age”: anything over the limit must be sold first.",
         "Open the next deliveries that are not fully allocated and allocate them.", "Use the buttons at the top for Calendar, Reports, Harvest & pack and orders."],
        [("Stems per week", "Forecast stems to cut, stems actually cut and stems booked, for the last 8 and next 4 weeks."),
         ("Boxes due this week", "Boxes on orders for each delivery day, Day 1 to Day 7."),
         ("Packhouse reject rate", "Stems rejected as a share of stems received, per week."),
         ("Weekly outlook", "Sellable forecast, harvested, booked and open stems per week.")],
        ["Hover any chart for exact numbers; “Show as table” lists them for printing.", "The numbers follow your role: you only see what your modules allow."],
        ["A rising reject rate lowers the real sellable stems: update the variety's reject rate on Forecast → Grade mix."],
        [("Forecast", "/forecast/"), ("Deliveries", "/deliveries/"), ("Calendar", "/calendar/")]),
    "calendar": P("Planning calendar", "Everything planned or done, week by week (rows) and Day 1 to Day 7 (columns): deliveries, shipments, harvest batches, harvest due, packing, plantings, treatments.",
        ["Tick the layers you need above the calendar.", "Move with Earlier / Later, or type a week number in “Go to week”.",
         "Filter by variety to plan one crop.", "Hover a day: “+ order” books an order for that day, “+ harvest” records a batch."],
        [("Week column", "Sellable forecast, stems to cut, booked and open for the week, and the top varieties."),
         ("Harvest due", "Plantings due a batch on that day (from each planting's harvest interval) and the stems to expect."),
         ("Treatments", "Sprays applied, and the day each planting is safe to harvest again.")],
        ["Print the calendar for the weekly planning meeting.", "Red pills on the week column mean more is booked than forecast."],
        ["Orders without a delivery day appear in the week column as “no day”; give them a day so the packhouse can plan."],
        [("Harvest board", "/harvest/"), ("Deliveries", "/deliveries/")]),
    "trace": P("Trace a box", "Follow a box back to its harvest batch, planting, block, farm and site, and see every movement with who did it.",
        ["Scan the QR code or type the box code.", "Read the chain from the box down to the site.", "Check the movements table for times and people."],
        [("Harvest", "The Week · Day it was cut and its batch code (HB-…)."), ("Cold store", "The current location, if it is in the cold store.")],
        ["Use it for customer quality claims: the batch tells you the block and the day."], [], [("Boxes", "/m/packhouse.box/")]),
    "order_new": P("New order", "Book an order: customer, delivery Week and Day, and the lines. Prices fill from the price list.",
        ["Choose the customer. “Repeat” copies their last order.", "Set the delivery Week, Day (1 = Monday) and Year.",
         "Pick a variety (recommended first). The panel shows stems to cut, rejects, sellable, booked and open per grade.",
         "Choose the grade, boxes and stem length; the price fills from the price list or the last order.", "Add each line, then Save (or Save & print labels)."],
        [("Stock check", "Compares the line with the sellable forecast of that grade; “Uses cold-store stock” is fine, “Over by …” is not."),
         ("Allocate when I save", "Gives the order boxes already in the cold store straight away."),
         ("Status", "Draft still counts as booked against the forecast.")],
        ["Check “Open by grade” before promising a grade.", "A price typed on the line always wins over the price list."],
        ["Booking a grade the forecast doesn't give: the check says “Over … in this grade”. Offer another grade or week.",
         "Delivery days in the past are refused."],
        [("Forecast by grade", "/forecast/"), ("Price lists", "/price-lists/"), ("Standing orders", "/standing-orders/")]),
    "order_edit": P("Edit order", "Change the delivery day, the lines or the status of an order.",
        ["Change what is needed.", "Give a reason: it goes to the order's History.", "Save."],
        [("Allocated", "Boxes already given to a line; the line can't go below that number.")],
        ["To skip a week of a standing order, set its order to Cancelled."], ["Removing a line with allocated boxes is refused; release the boxes first."], []),
    "order": P("Order", "One order: customer, delivery Week · Day, lines with grade and price, and the boxes allocated.",
        ["Allocate boxes from the cold store, then print labels.", "Print the confirmation for the customer and the allocation (pick) sheet for the packhouse.",
         "“Make it a standing order” repeats it on the same day every week."],
        [("Allocated", "Boxes given to each line, oldest first."), ("Value", "Stems × price per stem, in the order's currency.")],
        ["History shows every change to the order and its lines."], ["Labels printed before an allocation change are flagged for reprint."],
        [("Deliveries", "/deliveries/"), ("Box labels", "/labels/")]),
    "deliveries": P("Deliveries", "The week's orders by delivery day, Day 1 to Day 7, with allocation progress.",
        ["Move between weeks or type a week number.", "Open each order that is not fully allocated.", "Or click “Allocate all orders” to fill them from the cold store, earliest first."],
        [("Needs allocation", "Due within 2 days and not fully allocated.")],
        ["Standing orders top up automatically when this page opens."], ["An order with no day sits under “Booked for the week, no day set”."],
        [("Box labels", "/labels/"), ("Standing orders", "/standing-orders/")]),
    "schedule": P("Availability by week", "Per variety and week: sellable forecast, booked and open stems.",
        ["Look for open stems to sell.", "Red means more is booked than the sellable forecast.", "Export to Excel to share availability with customers."],
        [("Forecast", "Sellable stems: stems to cut less the variety's expected rejects."), ("Open", "Sellable forecast minus booked.")],
        ["For open stems per grade, use Forecast → By variety and grade."], [], [("Forecast", "/forecast/")]),
    "forecast": P("Forecast", "What the farm will give, week by week: stems to cut, expected rejects, sellable stems per grade, what customers booked per grade and what is still open. Plus the accuracy of past forecasts.",
        ["By variety and grade: check each grade's open stems for the coming weeks before selling.",
         "By planting: see which plantings give the stems and when they start.",
         "Accuracy: compare past forecasts with stems really cut; apply the suggested yield where a variety is always off.",
         "Set or learn each variety's reject rate and grade mix under “Grade mix & reject rates”."],
        [("Cut", "Plants × stems per plant per week, with the ramp-up at the start and the taper at the end."),
         ("− Rejects", "Cut × the variety's reject rate."), ("= Sellable", "Cut minus rejects."),
         ("Grade rows", "Sellable × the grade's share: forecast · booked · open. Red open = booked beyond the forecast."),
         ("graded", "In past weeks, the stems the packhouse actually put in that grade."),
         ("Accuracy", "100% − weekly misses as a share of the forecast. Bias + = forecast too high.")],
        ["The grade mix comes from your settings, or from the last 12 weeks of grading when none is set.",
         "Recalculate after changing plantings or variety yields; weeks edited by hand are kept.",
         "Export gives three sheets: by grade, by planting and accuracy."],
        ["“Not split by grade” means the variety has no grade mix and no grading history: set one on Grade mix.",
         "Missing harvest records make accuracy look low; record every batch before applying a suggested yield."],
        [("Grade mix & reject rates", "/forecast/grade-mix/"), ("Plantings", "/m/production.planting/"), ("Availability by week", "/schedule/")]),
    "grade_mix": P("Grade mix & reject rates", "For each variety: the share of stems expected to be rejected, and how the sellable stems split across grades.",
        ["Compare your figures with the grey “actual” figures from the last 12 weeks of grading.",
         "Type the reject rate and the grade shares (they must add up to 100%), or tick “Use learned”.", "Give a reason and Save. The forecast changes straight away."],
        [("Reject rate %", "Share of stems cut that the packhouse is expected to reject."),
         ("Grade %", "Share of the sellable stems that falls in that grade."), ("actual", "What really happened in the packhouse recently.")],
        ["Review it each season: grades shift with weather and plant age.", "Leave a variety's grades empty to follow the learned mix automatically."],
        ["Shares that don't add up to 100% are refused for that variety."], [("Forecast", "/forecast/")]),
    "surplus": P("Cold-store surplus", "Boxes in the cold store that no order has claimed, oldest first.",
        ["Offer the oldest boxes to customers first.", "Export the list to send it out."], [("Vase life left", "The variety's vase life minus days in store.")],
        [], ["Boxes past the age limit lose value every day."], [("Box labels", "/labels/")]),
    "labels": P("Box labels", "Print labels for boxes that need one, grouped by order.",
        ["Allocate first, so labels carry the customer.", "Print per order, or all labels needed.", "Mark them as printed."],
        [("Label", "Box code, QR, planting week, harvest week and batch, stems and customer.")], [], ["A box whose customer changed is flagged “Reprint”."], []),
    "labels_print": P("Print labels", "Labels ready to print.", ["Choose label printer (one per page) or A4 (8 per sheet).", "Print, then “Mark as printed”."], [], [], [], []),
    "harvest_board": P("Harvest day", "Which plantings are due a batch on this day, what each should give, and the batches already cut.",
        ["Pick the day in the Day 1–7 strip (or Previous / Next day).", "Cut the overdue plantings first, then the due ones.",
         "Click “Harvest batch” on a row to record it; “Another batch” for a second cut the same day.", "Under Recent batches, click Pack for anything still to grade and box."],
        [("Every", "The planting's harvest interval in days."), ("Expected", "The week's forecast per day × days since the last batch."),
         ("Batches", "The codes and stems already cut on this day.")],
        ["Future days show how many plantings will be due and the stems to expect.", "Set the interval on the variety, or on one planting to override it."],
        ["A planting not cut for several days shows as overdue; its expected stems grow with every day missed."],
        [("Harvest & pack", "/harvest/pack/"), ("Forecast", "/forecast/")]),
    "harvest_pack": P("Harvest & pack a batch", "Record one harvest batch and, if you want, grade and box it in the same step.",
        ["Choose the planting (starred = due on this day), the Week and Day, and the stems cut.",
         "Leave “Pack now” ticked to grade: stems per grade, plus rejects and the reason.",
         "Set box type, bunches per box and stems per bunch; optionally a cold-store location.",
         "Save, “Save & next batch” (same planting) or “Save & another planting”."],
        [("Batch code", "HB-26W45-D2-03 = the 3rd batch of Week 45, Day 2, 2026."), ("Loose stems", "Stems that don't make a full bunch; reported, not boxed.")],
        ["Untick “Pack now” to leave grading to the packhouse.", "Boxes put into the cold store go to waiting orders automatically."],
        ["Graded plus rejected can't be more than the stems cut.", "Harvesting inside a pre-harvest interval is refused."],
        [("Harvest board", "/harvest/"), ("Grade mix", "/forecast/grade-mix/")]),
    "harvest_pack_existing": P("Pack a batch", "Grade and box the stems of a batch that are not packed yet.",
        ["Enter stems per grade and rejects.", "Choose boxes and, if you like, a cold-store location.", "Save."], [], [], [], []),
    "order_import": P("Import orders", "Create many orders from an Excel sheet.",
        ["Download the template and fill one row per line (Week + Day, or a date).", "Upload and check every order and error.", "Click Import."],
        [("Grade", "Must match a grade name in the system; leave it empty only if there is one grade."), ("Price", "Empty = from the price list.")],
        ["Rows with the same customer, PO, day and destination become one order."], ["Orders with errors or a PO already in the system are skipped."], []),
    "price_lists": P("Price lists", "Prices per stem that fill orders automatically.",
        ["Make a list for everyone first.", "Add customer-type or customer lists for special prices.", "Use “Check a customer's prices” to see what applies."],
        [], ["Most specific wins: customer > type > everyone; grade + length > grade > length > variety."], ["Lists only apply to customers with the same currency."], []),
    "price_list_new": P("New price list", "Who the list is for, its weeks and prices.",
        ["Name it; choose customer or customer type (or neither for everyone) and currency.", "Add a row per variety; grade and length are optional.", "Save."],
        [], ["“Copy” on the list page is the fastest way to start next season's prices."], [], []),
    "price_list_edit": P("Edit price list", "Change prices, weeks or who the list is for.", ["Edit rows, add or remove prices.", "Give a reason and Save."], [], ["Every price change shows in History."], [], []),
    "price_check": P("Customer prices", "Which price lists a customer gets on a day, most specific first.", ["Choose the customer and the Week and Day.", "Read the lists in order."], [], [], [], []),
    "standing_orders": P("Standing orders", "Repeat orders that create real orders a few weeks ahead.",
        ["Create one, or use “Make it a standing order” on an order.", "Check coming deliveries: green = created, grey = coming.", "Pause to stop; cancel one week's order to skip it."],
        [], ["Changes only affect orders not yet created."], [], []),
    "standing_order_new": P("New standing order", "Customer, delivery Day and lines repeated every week (or every N weeks).",
        ["Choose customer, Day (1–7), how often and the first week.", "Add the lines with their grade; leave price empty for the price list.", "Save: orders for the coming weeks are created."], [], [], [], []),
    "standing_order_edit": P("Edit standing order", "Change the schedule or lines for future orders.", ["Edit, give a reason, Save."], [], ["Orders already created are not changed."], [], []),
    "reports": P("Reports", "Ready-made reports and your saved custom reports.",
        ["Open a report, set the weeks, filter, then print or export."],
        [("Varieties booked per customer", "Each customer's bookings by variety and grade: grid, by week or by Day 1–7."),
         ("Grade forecast against bookings", "Per variety and grade: sellable forecast, booked, open and who booked it."),
         ("Forecast accuracy", "Forecast against stems really cut.")], ["Build your own with the Report builder."], [], []),
    "report": P("Report", "A ready-made report.", ["Pick the weeks (presets or From/To week).", "Set the options (grades, customer, variety) and click Show.", "Export to Excel or Print."],
        [("Grades", "“Show each grade” splits every variety into its grades.")], [], [], []),
    "report_builder": P("Report builder", "Make your own report.",
        ["Choose the data.", "Pick up to three groupings (e.g. Customer, Variety, Grade) and the numbers.", "Add filters and weeks, Run.", "Name it and Save to keep it."],
        [("Spread across columns", "Turns one grouping (e.g. Grade or Day) into columns.")], [], [], []),
    "report_builder_edit": P("Edit custom report", "Change and re-save a saved report.", ["Change the settings, Run to check, Save changes."], [], [], [], []),
    "report_custom": P("Custom report", "A saved report.", ["Change the weeks if needed.", "Export or Print."], [], [], [], []),
    "history_module": P("History", "Every change in this module: who, when, what changed and why.", ["Filter by person, kind of change, time or text."], [], [], [], []),
    "history_list": P("History", "Every change to this kind of record.", ["Filter by person, kind of change, time or text."], [], [], [], []),
    "history_record": P("History", "Every change to this one record.", ["Read newest first; the reason is what the person typed."], [], [], [], []),
    "sop": P("SOP", "The how-to guide for this system, generated from its own settings and your role.",
        ["Read your sections, or tick “All sections”.", "Print or Save as PDF from the browser, or download Word or Markdown."], [], ["It updates itself when settings, roles or page help change."], [], []),
}

# Who sees each page's guide in the generated SOP (no entry = everyone who can log in).
PAGE_PERMS = {"trace": "packhouse.view_box", "order_new": "sales.add_order", "order_edit": "sales.change_order", "order": "sales.view_order",
              "deliveries": "sales.view_order", "schedule": "sales.view_order", "forecast": "production.view_planting", "grade_mix": "farm.view_variety",
              "surplus": "packhouse.view_surplus", "labels": "packhouse.view_box", "labels_print": "packhouse.view_box", "harvest_board": "production.view_harvest",
              "harvest_pack": "production.add_harvest", "harvest_pack_existing": "packhouse.add_receiving", "order_import": "sales.add_order",
              "price_lists": "sales.view_pricelist", "price_list_new": "sales.add_pricelist", "price_list_edit": "sales.change_pricelist",
              "price_check": "sales.view_pricelist", "standing_orders": "sales.view_standingorder", "standing_order_new": "sales.add_standingorder",
              "standing_order_edit": "sales.change_standingorder", "report_builder": "reports.add_savedreport", "report_builder_edit": "reports.add_savedreport"}

GENERIC_LIST = ["Search with the box at the top (it looks in every text column).", "Add a new record with the button on the right.",
                "Each row has Edit, Delete and History; Export Excel downloads the whole list.", "Dates show as Week · Day."]
GENERIC_FORM = ["Fill the fields marked *.", "Dropdowns filter as you type; a missing simple record (site, variety, grade…) can be created from the dropdown.",
                "Dates are entered as Week + Day + Year (Day 1 = Monday).", "Save, or Save & add another."]

def _fields(model, label):
    """(name, meaning) for the editable fields of a model: the field's own help or the page hint."""
    from .views import HINTS
    out = []
    for f in model._meta.fields:
        if not f.editable or f.name in ("id",) or f.auto_created: continue
        text = HINTS.get(f"{label}.{f.name}") or str(f.help_text or "")
        if f.choices and not text: text = "One of: " + ", ".join(str(c[1]) for c in f.choices[:8])
        if text: out.append((str(f.verbose_name).capitalize(), text))
    return out

def page_help(request):
    """Context processor: {"page_help": {...}} for the current page."""
    if not request.user.is_authenticated: return {}
    m = getattr(request, "resolver_match", None)
    if not m: return {}
    name, label = m.url_name, m.kwargs.get("label")
    if name == "report" and m.kwargs.get("key"):
        from reports.builtin import BY_KEY
        r = BY_KEY.get(m.kwargs["key"])
        if r:
            h = dict(PAGES["report"]); h["title"] = r["title"]; h["purpose"] = r["description"]
            h["fields"] = [(o[1], "Pick one: " + ", ".join(n for _, n in o[2]()[:6])) for o in r["options"]]
            return {"page_help": h}
    if name in PAGES: return {"page_help": PAGES[name]}
    if label and name in ("list", "new", "edit", "delete"):
        from django.apps import apps
        from .views import HELP
        try: mdl = apps.get_model(label)
        except (LookupError, ValueError): return {}
        noun = mdl._meta.verbose_name
        steps = GENERIC_LIST if name == "list" else GENERIC_FORM if name in ("new", "edit") else ["Give the reason.", "Click Delete. Records still used by others can't be deleted."]
        title = {"list": mdl._meta.verbose_name_plural.title(), "new": f"Add {noun}", "edit": f"Edit {noun}", "delete": f"Delete {noun}"}[name]
        tips = ["Changes need a reason and show in History."] if name == "edit" else ["History at the top shows every change to these records."] if name == "list" else []
        return {"page_help": P(title, HELP.get(label, ""), steps, _fields(mdl, label) if name in ("new", "edit", "list") else [], tips)}
    return {}
