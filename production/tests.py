from datetime import date, timedelta
from django.test import TestCase
from farm.testing import world
from farm.utils import monday
from production.forecast import curve, forecast_planting
from production.models import HarvestForecast, Planting

class Forecast(TestCase):
    def setUp(self):
        self.w = world()
        self.v = self.w.variety
        self.v.reject_rate_pct, self.v.days_to_harvest, self.v.stems_per_plant_per_week = 10, 84, "0.25"
        self.v.harvest_period_weeks, self.v.ramp_weeks = 10, 2
        self.v.save()

    def planting(self, **kw):
        base = dict(code="NEW-1", block=self.w.planting.block, variety=self.v, planted_on=date(2026, 3, 2), plants_required=1000)
        return Planting.objects.create(**{**base, **kw})

    def test_no_buffer_is_added(self):
        p = self.planting(plants_required=200)
        self.assertEqual((p.plants_count, p.buffer_plants), (200, 0))              # 200 means 200; rejects are forecast per stem

    def test_first_harvest_follows_planting_date_and_days_to_harvest(self):
        p = self.planting()
        self.assertEqual(p.first_harvest_date, date(2026, 3, 2) + timedelta(days=84))
        self.assertEqual(self.planting(code="NEW-2", expected_first_harvest=date(2026, 7, 1)).first_harvest_date, date(2026, 7, 1))

    def test_forecast_rows_are_generated_with_a_ramp(self):
        p = self.planting()
        rows = list(HarvestForecast.objects.filter(planting=p).order_by("week_start"))
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0].week_start, monday(p.first_harvest_date))
        self.assertTrue(all(r.auto for r in rows))
        self.assertEqual(rows[2].expected_stems, 250)                              # 1000 plants x 0.25 at full production
        self.assertLess(rows[0].expected_stems, rows[1].expected_stems)            # building up
        self.assertEqual(curve(5, 10, 0), 1.0)

    def test_hand_edited_weeks_survive_a_rebuild_and_variety_changes_regenerate(self):
        p = self.planting()
        row = HarvestForecast.objects.filter(planting=p).order_by("week_start")[3]
        row.expected_stems, row.auto = 999, False; row.save()
        self.v.stems_per_plant_per_week = "0.5"; self.v.save()                    # changing the variety rebuilds its plantings
        self.assertEqual(HarvestForecast.objects.get(pk=row.pk).expected_stems, 999)
        self.assertEqual(max(r.expected_stems for r in HarvestForecast.objects.filter(planting=p, auto=True)), 500)

    def test_retired_plantings_drop_out(self):
        p = self.planting(); p.stage = "RETIRED"; p.save()
        self.assertFalse(HarvestForecast.objects.filter(planting=p).exists())
