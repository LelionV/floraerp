from datetime import date, timedelta
from io import BytesIO
from django.contrib.auth.models import User
from django.test import TestCase
from openpyxl import Workbook, load_workbook
from farm.testing import world
from farm.utils import monday, nearest_week, week_day
from sales.availability import save_order
from . import builtin, datasets
from .models import SavedReport
from .period import from_request, preset

class Base(TestCase):
    def setUp(self):
        self.w = world()
        self.day = monday(date.today()) + timedelta(weeks=1, days=1)          # next week, Day 2
        self.order = save_order(self.w.user, None, self.w.customer, self.day,
                                [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 3, "price_per_stem": "0.20"}])
        self.admin = User.objects.create_superuser("boss", password="x")
        self.client.force_login(self.admin)

class WeekDays(Base):
    def test_week_and_day_labels(self):
        d = date(2026, 11, 3)                                                    # a Tuesday
        self.assertTrue(week_day(d).startswith("Week 45 · Day 2"))
        self.assertEqual(nearest_week(45, 2, today=date(2026, 11, 1)), d)
        self.assertEqual(nearest_week(2, 1, today=date(2026, 12, 20)), date(2027, 1, 11))   # early weeks roll into next year

    def test_order_shows_day_number(self):
        self.assertIn("Day 2", self.order.delivery_label)
        self.assertContains(self.client.get(f"/order/{self.order.pk}/"), "Day 2")

class BuiltIn(Base):
    def test_every_report_opens_and_exports(self):
        for r in builtin.REPORTS:
            url = f"/reports/r/{r['key']}/?p=next_4"
            self.assertEqual(self.client.get(url).status_code, 200, url)
            x = self.client.get(url + "&export=xlsx")
            self.assertIn("spreadsheetml", x["Content-Type"], url)
            load_workbook(BytesIO(x.content))

    def test_varieties_per_customer_grid(self):
        out = builtin.run("bookings_customer_variety", preset("next_4"), {"measure": "boxes", "layout": "matrix"})
        self.assertEqual(out["headers"], ["Customer", "Explorer · Grade A", "Total"])         # grades shown by default
        self.assertEqual(out["rows"], [["Bloemen BV", 3, 3]])
        out = builtin.run("bookings_customer_variety", preset("next_4"), {"measure": "boxes", "layout": "matrix", "split": "0"})
        self.assertEqual(out["headers"], ["Customer", "Explorer", "Total"])

    def test_varieties_per_customer_by_day(self):
        out = builtin.run("bookings_customer_variety", preset("next_4"), {"measure": "boxes", "layout": "daily"})
        self.assertIn("Day 2 · Tue", out["headers"])
        i = out["headers"].index("Day 2 · Tue")
        self.assertEqual(out["rows"][1][i], 3)

    def test_reports_need_permission(self):
        self.client.force_login(User.objects.create_user("nobody", password="x"))
        self.assertEqual(self.client.get("/reports/r/sales_by_customer/").status_code, 403)

class Builder(Base):
    def test_customer_by_variety_pivot_by_day(self):
        out = datasets.run("orderlines", ["customer", "day"], ["boxes"], [], preset("next_4"), pivot="day")
        self.assertEqual(out["headers"], ["Customer", "Day 2", "Total Boxes"])
        self.assertEqual(out["rows"], [["Bloemen BV", 3, 3]])

    def test_filters_and_ratios(self):
        out = datasets.run("orderlines", ["variety"], ["stems", "value", "avg_price"], [["customer", "contains", "bloem"]], preset("next_4"))
        self.assertEqual(out["rows"][0][0], "Explorer")
        self.assertAlmostEqual(out["rows"][0][3], 0.2)
        self.assertEqual(datasets.run("orderlines", ["variety"], ["boxes"], [["customer", "is", "Someone else"]], preset("next_4"))["rows"], [])

    def test_save_open_and_export_a_custom_report(self):
        q = "ds=orderlines&dim=customer&dim=variety&m=boxes&p=next_4"
        self.assertContains(self.client.get(f"/reports/builder/?run=1&{q}"), "Bloemen BV")
        r = self.client.post("/reports/builder/", {"ds": "orderlines", "dim": ["customer", "variety"], "m": ["boxes"], "name": "Bookings",
                                                   "save_period": "next_4", "shared": "on", "fw": "1", "fy": str(date.today().year)})
        rep = SavedReport.objects.get()
        self.assertRedirects(r, f"/reports/custom/{rep.pk}/")
        self.assertContains(self.client.get(f"/reports/custom/{rep.pk}/"), "Explorer")
        self.assertIn("spreadsheetml", self.client.get(f"/reports/custom/{rep.pk}/?export=xlsx")["Content-Type"])
        self.assertContains(self.client.get("/reports/"), "Bookings")

    def test_period_from_weeks(self):
        p = from_request({"fw": "45", "fy": "2026", "tw": "46", "ty": "2026"})
        self.assertEqual((p.start, p.end), (date(2026, 11, 2), date(2026, 11, 15)))

class Calendar(Base):
    def test_calendar_shows_the_delivery(self):
        r = self.client.get(f"/calendar/?start={monday(self.day).isoformat()}&weeks=1")
        self.assertContains(r, "Bloemen BV")
        self.assertContains(r, "Day 7")

class HarvestAndPack(Base):
    def test_harvest_grade_box_and_store_in_one_step(self):
        from packhouse.models import Box
        before = Box.objects.count()
        r = self.client.post("/harvest/pack/", {"planting": self.w.planting.pk, "harvested_on": date.today().isoformat(), "stems": "1000", "pack": "on",
                                                "rejected": "100", "grade": [self.w.grade.pk], "grade_stems": ["900"], "box_type": "HB",
                                                "bunches_per_box": "10", "stems_per_bunch": "25", "location": self.w.loc.pk})
        self.assertRedirects(r, f"/harvest/?day={date.today().isoformat()}")
        new = Box.objects.count() - before
        self.assertEqual(new, 4)                                       # 900 stems = 36 bunches of 25 = 3 full boxes + 1 of 6 bunches
        self.assertEqual(Box.objects.filter(status="ALLOCATED").count(), 3)   # the waiting order takes 3 boxes on arrival

    def test_harvest_only_leaves_packing_to_the_packhouse(self):
        from production.harvesting import unpacked
        from production.models import Harvest
        self.client.post("/harvest/pack/", {"planting": self.w.planting.pk, "harvested_on": date.today().isoformat(), "stems": "500"})
        h = Harvest.objects.order_by("-pk").first()
        self.assertEqual((h.stems, unpacked(h)), (500, 500))
        self.assertEqual(self.client.get(f"/harvest/{h.pk}/pack/").status_code, 200)
        self.assertEqual(self.client.get("/harvest/").status_code, 200)

    def test_cannot_grade_more_than_was_cut(self):
        from production.models import Harvest
        n = Harvest.objects.count()
        self.client.post("/harvest/pack/", {"planting": self.w.planting.pk, "harvested_on": date.today().isoformat(), "stems": "100", "pack": "on",
                                            "grade": [self.w.grade.pk], "grade_stems": ["150"]})
        self.assertEqual(Harvest.objects.count(), n)

class ImportOrders(Base):
    def sheet(self, rows):
        wb = Workbook(); ws = wb.active; ws.title = "Orders"
        ws.append(["Customer", "Customer PO", "Week", "Day", "Variety", "Grade", "Boxes", "Price per stem"])
        for r in rows: ws.append(r)
        buf = BytesIO(); wb.save(buf); buf.seek(0); buf.name = "orders.xlsx"
        return buf

    def test_template_downloads(self):
        r = self.client.get("/orders/import/template/")
        self.assertIn("Orders", load_workbook(BytesIO(r.content)).sheetnames)

    def test_upload_check_and_import(self):
        from sales.models import Order
        wk = (date.today() + timedelta(weeks=2)).isocalendar()[1]
        f = self.sheet([["Bloemen BV", "PO-9", wk, 3, "Explorer", "Grade A", 2, 0.3], ["Bloemen BV", "PO-9", wk, 3, "Explorer", "Grade A", 1, 0.3],
                        ["Nobody Ltd", "PO-10", wk, 1, "Explorer", "Grade A", 1, 0.3]])
        r = self.client.post("/orders/import/", {"action": "upload", "file": f})
        self.assertContains(r, "customer “Nobody Ltd” not found")
        n = Order.objects.count()
        self.client.post("/orders/import/", {"action": "confirm"})
        self.assertEqual(Order.objects.count(), n + 1)
        o = Order.objects.get(customer_po="PO-9")
        self.assertEqual((o.requested_delivery.isoweekday(), o.lines.get().boxes_ordered), (3, 3))
