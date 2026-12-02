from datetime import date, timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase
from audit.context import audit_ctx
from farm.models import Grade
from farm.testing import world
from farm.utils import monday
from sales.availability import save_order
from sales.models import Order, PriceList, PriceListItem, StandingOrder, StandingOrderLine
from sales.pricing import price_for
from sales.standing import generate

class Base(TestCase):
    def setUp(self):
        self.w = world()
        self.admin = User.objects.create_superuser("boss", password="x")
        self.client.force_login(self.admin)
        self.next = monday(date.today()) + timedelta(weeks=1)

class PriceLists(Base):
    def test_most_specific_price_wins(self):
        c, v, g = self.w.customer, self.w.variety, self.w.grade                       # customer pays EUR
        everyone = PriceList.objects.create(name="Base", currency="EUR")
        PriceListItem.objects.create(price_list=everyone, variety=v, price_per_stem=Decimal("0.200"))
        PriceListItem.objects.create(price_list=everyone, variety=v, grade=g, stem_length_cm=60, price_per_stem=Decimal("0.300"))
        self.assertEqual(price_for(c, v.pk, g.pk, 50, self.next), Decimal("0.200"))
        self.assertEqual(price_for(c, v.pk, g.pk, 60, self.next), Decimal("0.300"))
        own = PriceList.objects.create(name="Bloemen", currency="EUR", customer=c)
        PriceListItem.objects.create(price_list=own, variety=v, price_per_stem=Decimal("0.250"))
        self.assertEqual(price_for(c, v.pk, g.pk, 60, self.next), Decimal("0.250"))
        PriceList.objects.create(name="USD only", currency="USD", customer=c).items.create(variety=v, price_per_stem=Decimal("9"))
        self.assertEqual(price_for(c, v.pk, g.pk, 60, self.next), Decimal("0.250"))   # other currency ignored

    def test_orders_without_a_price_take_the_list_price(self):
        PriceList.objects.create(name="Base", currency="EUR").items.create(variety=self.w.variety, price_per_stem=Decimal("0.180"))
        o = save_order(self.w.user, None, self.w.customer, self.next, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1}])
        self.assertEqual(o.lines.get().price_per_stem, Decimal("0.180"))
        o2 = save_order(self.w.user, None, self.w.customer, self.next, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1, "price_per_stem": "0.5"}])
        self.assertEqual(o2.lines.get().price_per_stem, Decimal("0.500"))

    def test_price_list_pages(self):
        r = self.client.post("/price-lists/new/", {"name": "Season", "currency": "EUR", "is_active": "on", "variety": [self.w.variety.pk], "grade": [""],
                                                   "stem": [""], "price": ["0.22"]})
        self.assertRedirects(r, "/price-lists/")
        pl = PriceList.objects.get()
        self.assertEqual(pl.items.get().price_per_stem, Decimal("0.220"))
        for url in ["/price-lists/", f"/price-lists/{pl.pk}/edit/", f"/price-lists/{pl.pk}/export/", f"/price-lists/check/?customer={self.w.customer.pk}",
                    f"/m/sales.pricelist/{pl.pk}/history/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

class StandingOrders(Base):
    def make(self, **kw):
        so = StandingOrder.objects.create(customer=self.w.customer, day_no=3, first_week=self.next, **kw)
        StandingOrderLine.objects.create(standing_order=so, variety=self.w.variety, grade=self.w.grade, boxes=2, price_per_stem=Decimal("0.3"))
        return so

    def test_generates_each_week_once(self):
        so = self.make()
        made = generate(self.w.user, ahead=3)
        self.assertEqual(len(made), 3)                                          # next week and the two after (this week is before the first week)
        self.assertTrue(all(o.requested_delivery.isoweekday() == 3 for o in made))
        self.assertEqual(generate(self.w.user, ahead=3), [])
        o = made[0]; o.status = "CANCELLED"
        with audit_ctx(self.w.user, "skip"): o.save()
        self.assertEqual(generate(self.w.user, ahead=3), [])                   # a cancelled week is not made again

    def test_every_two_weeks_and_pause(self):
        so = self.make(every_weeks=2)
        self.assertEqual(len(generate(self.w.user, ahead=4)), 2)
        self.make(is_active=False)
        self.assertEqual(generate(self.w.user, ahead=4), [])

    def test_pages_and_new_from_order(self):
        o = save_order(self.w.user, None, self.w.customer, self.next, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 4}])
        self.assertContains(self.client.get(f"/standing-orders/new/?from_order={o.pk}"), "Bloemen BV")
        r = self.client.post("/standing-orders/new/", {"customer": self.w.customer.pk, "day_no": 2, "every_weeks": 1, "first_week": self.next.isoformat(),
                                                       "order_status": "CONFIRMED", "is_active": "on", "variety": [self.w.variety.pk], "grade": [self.w.grade.pk],
                                                       "boxes": ["5"], "stem": [""], "bpb": ["10"], "price": [""]})
        self.assertRedirects(r, "/standing-orders/", fetch_redirect_response=False)
        so = StandingOrder.objects.get()
        self.assertTrue(Order.objects.filter(standing_order=so).exists())
        self.assertEqual(self.client.get("/standing-orders/").status_code, 200)

class HistoryAndHelp(Base):
    def test_module_list_and_record_history(self):
        o = save_order(self.w.user, None, self.w.customer, self.next, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1}], reason="Phone call")
        self.assertContains(self.client.get("/history/sales-orders/"), "Phone call")
        self.assertContains(self.client.get("/m/sales.order/history/"), o.code)
        r = self.client.get(f"/m/sales.order/{o.pk}/history/")
        self.assertContains(r, "Order Line")                                    # the lines' changes show with the order

    def test_history_needs_the_module(self):
        self.client.force_login(User.objects.create_user("nobody", password="x"))
        self.assertEqual(self.client.get("/history/sales-orders/").status_code, 403)

    def test_info_button_and_charts_on_pages(self):
        r = self.client.get("/")
        self.assertContains(r, 'id="info-btn"')
        self.assertContains(r, "chart-data")
        for url in ["/calendar/", "/harvest/", "/m/farm.variety/", "/m/farm.variety/new/", "/reports/", "/standing-orders/", "/price-lists/"]:
            self.assertContains(self.client.get(url), 'id="info-pane"', msg_prefix=url)

class HarvestBatches(Base):
    def test_batch_codes_count_per_day(self):
        from production.models import Harvest
        d = date(2020, 1, 7)                                                    # Week 2, Day 2, 2020
        a = Harvest.objects.create(planting=self.w.planting, harvested_on=d, stems=100)
        b = Harvest.objects.create(planting=self.w.planting, harvested_on=d, stems=50)
        self.assertEqual((a.batch_code, b.batch_code), ("HB-20W02-D2-01", "HB-20W02-D2-02"))
    def test_due_every_n_days(self):
        from production.harvest_plan import due_days, plan_for_day
        p = self.w.planting
        p.harvest_interval_days = 3; p.save()
        last = date.today()
        days = due_days(p, last + timedelta(days=1), last + timedelta(days=9), last)
        self.assertEqual(days, [last + timedelta(days=3), last + timedelta(days=6), last + timedelta(days=9)])
        rows = {r["p"].pk: r for r in plan_for_day(last + timedelta(days=4))}
        self.assertEqual((rows[p.pk]["status"], rows[p.pk]["late"]), ("overdue", 1))
    def test_board_pages(self):
        for url in ["/harvest/", f"/harvest/?day={(date.today() + timedelta(days=2)).isoformat()}", "/harvest/?wk=10&d=3", "/reports/r/harvest_batches/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

class GeneratedSOP(Base):
    def test_sop_page_and_downloads(self):
        from io import BytesIO
        from zipfile import ZipFile
        r = self.client.get("/sop/")
        self.assertContains(r, "SOP 2: Harvest in daily batches")
        self.assertContains(r, "next 3 weeks")
        d = self.client.get("/sop/download.docx")
        self.assertIn("wordprocessingml", d["Content-Type"])
        z = ZipFile(BytesIO(d.content))
        self.assertIn("Harvest in daily batches", z.read("word/document.xml").decode())
        self.assertIn("word/media/image1.png", z.namelist())
        self.assertContains(self.client.get("/sop/download.md?all=1"), "# ")

    def test_sop_follows_the_role(self):
        from django.contrib.auth.models import Group
        from django.core.management import call_command
        call_command("seed_roles", verbosity=0)
        u = User.objects.create_user("clerk", password="x"); u.groups.add(Group.objects.get(name="Cold Store Clerk"))
        self.client.force_login(u)
        r = self.client.get("/sop/")
        self.assertNotContains(r, "SOP 1: Taking orders")
        self.assertContains(r, "SOP 3: Cold store")
        self.assertContains(self.client.get("/sop/?all=1"), "SOP 1: Taking orders")

class GradeForecast(Base):
    def setUp(self):
        super().setUp()
        from farm.models import VarietyGrade
        self.b = Grade.objects.create(name="Grade B")
        v = self.w.variety; v.reject_rate_pct = Decimal("10"); v.save()
        VarietyGrade.objects.create(variety=v, grade=self.w.grade, share_pct=Decimal("70"))
        VarietyGrade.objects.create(variety=v, grade=self.b, share_pct=Decimal("30"))

    def test_split_rejects_then_grades(self):
        from production.grade_forecast import profiles, split
        p = profiles([self.w.variety])[self.w.variety.pk]
        rej, sell, grades, ung = split(1000, p)
        self.assertEqual((rej, sell, grades[self.w.grade.pk], grades[self.b.pk], ung), (100, 900, 630, 270, 0))

    def test_by_grade_matches_bookings_per_grade(self):
        from production.grade_forecast import by_grade
        from production.models import HarvestForecast
        HarvestForecast.objects.update_or_create(planting=self.w.planting, week_start=self.next, defaults={"expected_stems": 1000})
        save_order(self.w.user, None, self.w.customer, self.next, [{"variety": self.w.variety.pk, "grade": self.b.pk, "boxes": 1}])   # 250 stems of Grade B
        weeks, grades, rows = by_grade(self.next, 1)
        c = rows[0]["cells"][0]
        self.assertEqual((c["gross"], c["reject"], c["sellable"]), (1000, 100, 900))
        self.assertEqual(c["grades"][self.b.pk], {"forecast": 270, "booked": 250, "open": 20, "graded": 0})

    def test_forecast_pages_and_grade_mix(self):
        for url in ["/forecast/", "/forecast/?view=planting", "/forecast/?view=accuracy", "/forecast/export/", "/forecast/grade-mix/",
                    "/reports/r/grade_forecast/", "/reports/r/forecast_accuracy/?p=last_4"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        v = self.w.variety
        r = self.client.post("/forecast/grade-mix/", {f"rej_{v.pk}": "12", f"g_{v.pk}_{self.w.grade.pk}": "60", f"g_{v.pk}_{self.b.pk}": "40"})
        self.assertRedirects(r, "/forecast/grade-mix/")
        v.refresh_from_db()
        self.assertEqual(v.reject_rate_pct, Decimal("12"))
        self.assertEqual(sorted(float(x.share_pct) for x in v.grade_mix.all()), [40.0, 60.0])

    def test_planting_has_no_buffer(self):
        from production.models import Planting
        p = Planting.objects.create(code="P-200", block=self.w.planting.block, variety=self.w.variety, planted_on=date.today(), plants_required=200)
        self.assertEqual(p.plants_count, 200)
