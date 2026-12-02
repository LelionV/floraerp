from datetime import date, timedelta
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from farm.testing import world
from farm.utils import monday
from sales.availability import save_order

class BoxFlow(TestCase):
    def setUp(self): self.w = world(loc_capacity=1)

    def test_states_move_forward_only_with_required_data(self):
        b, u = self.w.box(), self.w.user
        with self.assertRaises(ValueError): b.move("ALLOCATED", u)        # can't skip the cold store
        with self.assertRaises(ValueError): b.move("COLD_ROOM", u)        # needs a location
        b.location = self.w.loc; b.move("COLD_ROOM", u)
        self.assertIsNotNone(b.stored_at)
        with self.assertRaises(ValueError): b.move("ALLOCATED", u)        # needs an order
        self.assertEqual(b.events.count(), 2)

    def test_full_location_refuses_more_boxes(self):
        self.w.box(days=0)
        b = self.w.box(); b.location = self.w.loc
        with self.assertRaises(ValueError): b.move("COLD_ROOM", self.w.user)

    def test_trace_walks_back_to_the_site(self):
        stages = dict(self.w.box(days=0).trace())
        self.assertEqual((stages["Site"], stages["Variety"], stages["Grade"]), ("Naivasha", "Explorer", "Grade A"))

    def test_label_facts_and_reprint_flag(self):
        b = self.w.box(days=0)
        y, wk, _ = date.today().isocalendar()
        self.assertEqual(b.harvest_week, f"{wk:02d}/{y % 100:02d}")
        self.assertEqual(b.label_status, "Not printed")

class Arrival(TestCase):
    """Boxes entering the cold store are given to the most urgent confirmed order line."""
    def setUp(self):
        self.w = world(loc_capacity=5)
        d = date.today() + timedelta(days=5)
        line = lambda n: {"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": n, "price_per_stem": 0.3}
        self.late = save_order(self.w.user, None, self.w.customer, d + timedelta(days=4), [line(1)])
        self.soon = save_order(self.w.user, None, self.w.customer, d, [line(1)])
        self.draft = save_order(self.w.user, None, self.w.customer, d - timedelta(days=1), [line(1)], status="DRAFT")

    def test_earliest_confirmed_delivery_gets_the_box_and_drafts_do_not(self):
        b = self.w.box(days=0)
        b.refresh_from_db()
        self.assertEqual((b.status, b.order_id), ("ALLOCATED", self.soon.pk))
        self.soon.refresh_from_db(); self.assertEqual(self.soon.status, "ALLOCATED")
        b2 = self.w.box(days=0); b2.refresh_from_db()
        self.assertEqual(b2.order_id, self.late.pk)
        b3 = self.w.box(days=0); b3.refresh_from_db()
        self.assertEqual(b3.status, "COLD_ROOM")                                   # nothing left that needs it

    def test_write_off_releases_the_order_and_needs_a_reason(self):
        b = self.w.box(days=0); b.refresh_from_db()
        with self.assertRaises(ValueError): b.write_off(self.w.user, "")
        b.write_off(self.w.user, "Botrytis found")
        self.soon.refresh_from_db()
        self.assertEqual((b.status, b.order_id, self.soon.status), ("WRITTEN_OFF", None, "CONFIRMED"))
