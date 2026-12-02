from datetime import date, timedelta
from io import BytesIO
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from openpyxl import Workbook
from farm.testing import world
from farm.utils import monday
from sales.availability import availability, save_order

B = "/api/desktop/v1/"

class DesktopAPI(TestCase):
    def setUp(self):
        self.w = world()
        self.boss = User.objects.create_superuser("boss", password="pw")
        r = self.client.post(B + "auth/login/", {"username": "boss", "password": "pw"}, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.h = {"HTTP_AUTHORIZATION": f"Token {r.json()['token']}"}
        self.day = monday(date.today()) + timedelta(weeks=1, days=1)

    def get(self, url, **q): return self.client.get(B + url, q, **self.h)
    def post(self, url, data): return self.client.post(B + url, data, content_type="application/json", **self.h)

    def test_login_profile_and_modules(self):
        me = self.get("me/").json()
        self.assertEqual(me["user"]["username"], "boss")
        self.assertEqual({m["id"] for m in me["modules"]}, {"dashboard", "orders", "harvest", "forecast", "calendar", "stock", "reports", "history", "sop"})
        self.assertTrue(me["can"]["add_order"])
        self.assertEqual(self.client.post(B + "auth/login/", {"username": "boss", "password": "no"}, content_type="application/json").status_code, 401)
        self.assertEqual(self.client.get(B + "me/").status_code, 401)

    def test_modules_follow_the_role(self):
        call_command("seed_roles", verbosity=0)
        u = User.objects.create_user("clerk", password="pw"); u.groups.add(Group.objects.get(name="Cold Store Clerk"))
        tok = self.client.post(B + "auth/login/", {"username": "clerk", "password": "pw"}, content_type="application/json").json()
        ids = {m["id"] for m in tok["modules"]}
        self.assertIn("stock", ids); self.assertNotIn("harvest", ids)
        self.assertEqual(self.client.get(B + "harvest/day/", HTTP_AUTHORIZATION=f"Token {tok['token']}").status_code, 403)

    def test_order_same_rules_as_web(self):
        r = self.post("orders/", {"customer": self.w.customer.pk, "delivery_date": self.day.isoformat(), "lines": [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 2}]})
        self.assertEqual(r.status_code, 201, r.content)
        o = r.json()
        self.assertIn("Day 2", o["delivery_label"])
        self.assertEqual(self.post("orders/", {"id": o["id"], "customer": self.w.customer.pk, "delivery_date": self.day.isoformat(), "lines": []}).status_code, 400)  # reason + lines needed
        self.assertEqual(self.post("orders/", {"customer": self.w.customer.pk, "delivery_date": "2000-01-03", "lines": [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1}]}).status_code, 400)
        d = self.get("deliveries/", week=self.day.isoformat()).json()
        self.assertEqual(d["days"][1]["orders"][0]["code"], o["code"])
        self.assertEqual(self.get(f"orders/{o['id']}/").json()["lines"][0]["boxes"], 2)
        api = self.get("availability/", date=self.day.isoformat()).json()
        web = availability(monday(self.day), all_varieties=True)
        self.assertEqual([(a["id"], a["forecast"], a["booked"], a["open"]) for a in api], [(a["id"], a["forecast"], a["booked"], a["open"]) for a in web])

    def test_harvest_batch_and_day(self):
        r = self.post("harvest/batch/", {"planting": self.w.planting.pk, "harvested_on": date.today().isoformat(), "stems": 500, "pack": True,
                                         "grades": [{"grade": self.w.grade.pk, "stems": 500}], "bunches_per_box": 10, "stems_per_bunch": 25})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.json()["batch"]["code"].startswith("HB-"))
        self.assertEqual(len(r.json()["boxes"]), 2)
        day = self.get("harvest/day/", day=date.today().isoformat()).json()
        self.assertEqual(len(day["strip"]), 7)
        self.assertTrue(any(x["planting"] == "EXP-1" for x in day["rows"]))

    def test_forecast_calendar_reports_history_sop_stock(self):
        for url, q in [("forecast/grade/", {}), ("forecast/accuracy/", {"n": 4}), ("forecast/grade-mix/", {}), ("calendar/", {"weeks": 2}), ("reports/", {}),
                       ("reports/bookings_customer_variety/", {"p": "next_4", "layout": "daily"}), ("history/", {}), ("history/", {"module": "sales-orders"}),
                       ("sop/", {}), ("boxes/", {}), ("dashboard/", {}), ("lookups/", {}), ("help/", {}), ("help/forecast/", {}), ("standing-orders/", {}),
                       ("price-check/", {"customer": self.w.customer.pk})]:
            r = self.get(url, **q)
            self.assertEqual(r.status_code, 200, f"{url} {r.content[:200]}")
        self.assertIn("spreadsheetml", self.get("reports/sales_by_customer/", format="xlsx")["Content-Type"])
        self.assertIn("wordprocessingml", self.get("sop/", format="docx")["Content-Type"])
        self.assertEqual(self.get("help/forecast/").json()["title"], "Forecast")

    def test_box_move_and_trace(self):
        b = self.w.box()
        r = self.post(f"boxes/{b.pk}/move/", {"location": self.w.loc.pk})
        self.assertEqual(r.json()["status"], "COLD_ROOM")
        self.assertEqual(self.get(f"trace/{b.code}/").json()["box"]["code"], b.code)

    def test_import_check_then_confirm(self):
        wb = Workbook(); ws = wb.active; ws.title = "Orders"
        ws.append(["Customer", "Customer PO", "Week", "Day", "Variety", "Grade", "Boxes"])
        ws.append(["Bloemen BV", "PO-77", self.day.isocalendar()[1], 2, "Explorer", "Grade A", 3])
        buf = BytesIO(); wb.save(buf)
        def send(confirm):
            buf.seek(0); buf.name = "o.xlsx"
            return self.client.post(B + "orders/import/", {"file": buf, "confirm": confirm}, **self.h)
        self.assertEqual(len(send("0").json()["orders"]), 1)
        self.assertEqual(len(send("1").json()["created"]), 1)
