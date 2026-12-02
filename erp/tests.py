from io import BytesIO
from datetime import date, timedelta
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from openpyxl import load_workbook
from farm.testing import world
from farm.utils import monday
from sales.availability import save_order

class Access(TestCase):
    def setUp(self):
        call_command("seed_roles", verbosity=0)
        self.w = world()

    def login(self, group=None, superuser=False):
        u = User.objects.create_user(f"u{User.objects.count()}", password="x", is_superuser=superuser)
        if group: u.groups.add(Group.objects.get(name=group))
        self.client.force_login(u)

    def test_user_without_a_role_sees_nothing(self):
        self.login()
        for url in ["/m/farm.site/", "/orders/new/", "/surplus/", "/m/audit.auditlog/", "/m/farm.site/export/"]:
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_sales_officer_can_book_orders_but_not_edit_the_farm(self):
        self.login("Sales Officer")
        self.assertEqual(self.client.get("/orders/new/").status_code, 200)
        self.assertEqual(self.client.get("/m/farm.site/new/").status_code, 403)

    def test_excel_exports_open_as_workbooks(self):
        self.login(superuser=True)
        for url in ["/m/farm.site/export/", "/m/audit.auditlog/export/", "/surplus/export/", "/schedule/export/"]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertIn("spreadsheetml", r["Content-Type"])
            load_workbook(BytesIO(r.content))

    def test_order_documents_print_and_export(self):
        self.login(superuser=True)
        week = monday(date.today()) + timedelta(weeks=1)
        o = save_order(self.w.user, None, self.w.customer, week, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 2, "price_per_stem": 0.3}])
        for tail in ["confirmation/", "allocation/", "confirmation/export/", "allocation/export/"]:
            self.assertEqual(self.client.get(f"/order/{o.pk}/{tail}").status_code, 200, tail)
        self.assertContains(self.client.get(f"/order/{o.pk}/confirmation/"), o.code)

    def test_forms_render_in_sections(self):
        self.login(superuser=True)
        self.assertContains(self.client.get("/m/sales.customer/new/"), "Commercial terms")

    def _order(self, days=3):
        d = date.today() + timedelta(days=days)
        return save_order(self.w.user, None, self.w.customer, d, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 2, "price_per_stem": 0.3}])

    def test_order_page_requires_a_delivery_date_that_is_not_past(self):
        self.login(superuser=True)
        base = {"customer": self.w.customer.pk, "payload": '[{"id":null,"variety":%d,"grade":%d,"boxes":1}]' % (self.w.variety.pk, self.w.grade.pk)}
        past = date.today() - timedelta(days=1)
        self.assertEqual(self.client.post("/orders/new/", {**base, "delivery_date": past.isoformat()}).status_code, 200)   # refused, form shown again
        ok = self.client.post("/orders/new/", {**base, "delivery_date": (date.today() + timedelta(days=4)).isoformat()})
        self.assertEqual(ok.status_code, 302)

    def test_deliveries_agenda_shows_orders_on_their_day(self):
        self.login(superuser=True)
        o = self._order(days=1)
        r = self.client.get("/deliveries/?week=" + o.requested_delivery.isoformat())
        self.assertContains(r, o.code)

    def test_copy_and_repeat_order(self):
        self.login(superuser=True)
        o = self._order()
        self.assertContains(self.client.get(f"/orders/new/?copy={o.pk}"), "Explorer")
        data = self.client.get(f"/api/customers/{self.w.customer.pk}/last-order/").json()
        self.assertEqual((data["code"], len(data["lines"])), (o.code, 1))

    def test_quick_find_respects_permissions(self):
        o = self._order()
        self.login("Packhouse Supervisor")                                  # can see boxes, plantings, varieties; not orders
        kinds = {h["type"] for h in self.client.get("/api/search/?q=Ex").json()}
        self.assertNotIn("Order", kinds); self.assertIn("Variety", kinds)
        self.login(superuser=True)
        self.assertIn(o.code, [h["label"].split(" ")[0] for h in self.client.get("/api/search/?q=" + o.code).json()])

    def test_long_dropdowns_get_most_used_suggestions(self):
        from farm.models import Variety
        from production.models import Planting
        self.login(superuser=True)
        for i in range(7): Variety.objects.create(name=f"V{i}")
        self.assertContains(self.client.get("/m/production.planting/new/"), f'data-rec="{self.w.variety.pk}"')


class LabelsAndWindows(TestCase):
    def setUp(self):
        call_command("seed_roles", verbosity=0)
        self.w = world()
        self.client.force_login(User.objects.create_superuser("boss", password="x"))
        d = date.today() + timedelta(days=3)
        self.order = save_order(self.w.user, None, self.w.customer, d, [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1, "price_per_stem": 0.3}])
        self.box = self.w.box(days=0); self.box.refresh_from_db()

    def test_label_shows_everything_the_user_asked_for(self):
        r = self.client.get(f"/labels/print/?order={self.order.pk}")
        for text in [self.box.code, "Bloemen BV", self.box.planting_week, self.box.harvest_week, str(self.box.stems), "<svg", "90mm 60mm"]:
            self.assertContains(r, text)
        self.assertContains(self.client.get("/labels/print/?stock=1"), "No labels to print")      # the only box is allocated

    def test_marking_printed_and_reprint_when_the_customer_changes(self):
        self.client.post("/labels/mark/", {"ids": str(self.box.pk)})
        self.box.refresh_from_db(); self.assertEqual(self.box.label_status, "Printed")
        self.assertContains(self.client.get(f"/labels/print/?order={self.order.pk}&need=1"), "No labels to print")
        self.box.order = None; self.box.save()
        self.assertTrue(self.box.label_status.startswith("Reprint"))

    def test_allocate_and_print_from_the_order_page(self):
        extra = self.w.box(days=0)                                                 # unallocated stock; the order is already covered
        self.assertEqual(self.client.post(f"/order/{self.order.pk}/allocate/", {"then": "labels"}).status_code, 302)

    def test_week_windows_page_back_and_forward(self):
        for url in ["/schedule/?back=6&ahead=20", "/forecast/?back=8&ahead=30", f"/?start={date.today().isoformat()}&back=4&ahead=10"]:
            r = self.client.get(url); self.assertEqual(r.status_code, 200, url)
        self.assertContains(self.client.get("/schedule/?back=6&ahead=2"), "harvested")

    def test_quick_create_from_a_dropdown_and_hints(self):
        import json
        r = self.client.post("/quick-create/", json.dumps({"label": "farm.variety", "name": "Pink Floyd"}), content_type="application/json")
        data = r.json(); self.assertEqual(r.status_code, 200); self.assertIn("params", data)
        again = self.client.post("/quick-create/", json.dumps({"label": "farm.variety", "name": "pink floyd"}), content_type="application/json").json()
        self.assertEqual(again["id"], data["id"])                                  # no duplicate
        self.assertEqual(self.client.post("/quick-create/", json.dumps({"label": "packhouse.box", "name": "x"}), content_type="application/json").status_code, 400)
        page = self.client.get("/m/production.planting/new/")
        self.assertContains(page, 'data-quick="farm.variety"'); self.assertContains(page, "What this planting will give")
        self.assertContains(self.client.get("/m/production.planting/"), "A planting is one planting")
