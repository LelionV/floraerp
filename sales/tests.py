from datetime import date, timedelta
from django.test import TestCase
from farm.testing import world
from farm.utils import monday
from production.models import HarvestForecast
from sales.availability import availability, save_order, surplus

class Orders(TestCase):
    def setUp(self):
        self.w = world()
        self.week = monday(date.today()) + timedelta(weeks=2)
        HarvestForecast.objects.create(planting=self.w.planting, week_start=self.week, expected_stems=5000)

    def line(self, boxes, **kw): return {"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": boxes, "price_per_stem": 0.3, **kw}
    def save(self, order, *lines): return save_order(self.w.user, order, self.w.customer, self.week, list(lines), reason="test")

    def test_booked_stems_reduce_what_is_open(self):
        row = availability(self.week)[0]
        self.assertEqual((row["forecast"], row["booked"], row["open"]), (5000, 0, 5000))
        o = self.save(None, self.line(4))                                  # 4 boxes x 10 bunches x 25 stems
        row = availability(self.week)[0]
        self.assertEqual((row["booked"], row["open"]), (1000, 4000))
        self.assertEqual(availability(self.week, exclude_order=o.pk)[0]["booked"], 0)   # editing an order ignores its own lines

    def test_order_needs_a_line_with_boxes(self):
        with self.assertRaises(ValueError): self.save(None, self.line(0))

    def test_allocation_is_oldest_first_and_allocated_lines_are_protected(self):
        old, new = self.w.box(days=5), self.w.box(days=1)
        o = self.save(None, self.line(1))
        self.assertEqual(o.auto_allocate(self.w.user), 1)
        old.refresh_from_db(); new.refresh_from_db()
        self.assertEqual((old.status, new.status, o.status), ("ALLOCATED", "COLD_ROOM", "ALLOCATED"))
        with self.assertRaises(ValueError): self.save(o, self.line(2))     # would drop the line that already has a box
        self.assertEqual([g["boxes"] for g in surplus()], [1])             # only the unclaimed box is surplus

    def test_cold_store_stock_shows_in_availability(self):
        self.w.box(days=10)
        row = availability(self.week)[0]
        self.assertEqual((row["cold_boxes"], row["cold_old"], row["rank"]), (1, 1, 0))   # ageing stock is recommended first

    def test_delivery_day_sets_the_week_and_label(self):
        d = monday(date.today()) + timedelta(weeks=2, days=3)             # a Thursday
        o = self.save(None, self.line(1))
        o = save_order(self.w.user, o, self.w.customer, d, [self.line(1, id=o.lines.get().pk)], reason="Set the day")
        self.assertEqual((o.requested_delivery, o.week_start), (d, monday(d)))
        self.assertIn(f"Day {d.isoweekday()}", o.delivery_label)
        self.assertEqual(o.days_to_delivery, (d - date.today()).days)
