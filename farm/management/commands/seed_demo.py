import random
from datetime import date, timedelta
from decimal import Decimal as D
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone
from coldstore.models import ColdRoom, StorageLocation, TemperatureReading
from exports.models import Shipment
from farm.models import *
from farm.utils import monday
from production.models import HarvestForecast
from packhouse.models import Box, Grading, Receiving
from production.models import CropTreatment, Harvest, Planting
from sales.models import Customer, Order, OrderLine

class Command(BaseCommand):
    help = "Load demo data and one demo user per role (password: flora1234; admin / admin1234)."
    def handle(self, *a, **kw):
        call_command("seed_roles", verbosity=0)
        random.seed(4)
        for name, grp in [("packhouse", "Packhouse Supervisor"), ("farm", "Farm Manager"), ("sales", "Sales Officer"), ("coldstore", "Cold Store Clerk"), ("export", "Export Officer"), ("auditor", "Auditor")]:
            u, new = User.objects.get_or_create(username=name)
            if new: u.set_password("flora1234"); u.save()
            u.groups.set([Group.objects.get(name=grp)])
        if not User.objects.filter(username="admin").exists(): User.objects.create_superuser("admin", "admin@example.com", "admin1234")
        me = User.objects.get(username="packhouse")
        site, _ = Site.objects.get_or_create(name="Naivasha", defaults={"location": "Nakuru County, Kenya"})
        farm, _ = Farm.objects.get_or_create(site=site, name="Farm 01", defaults={"area_ha": 14})
        rose, _ = PlantSpecies.objects.get_or_create(common_name="Rose", defaults={"botanical_name": "Rosa hybrida", "category": "CUT"})
        vs = {n: Variety.objects.get_or_create(name=n, defaults={"species": rose, "colour": c, "vase_life_days": v, "stems_per_bunch": 25, "reject_rate_pct": 8})[0]
              for n, c, v in [("Explorer", "Deep red", 14), ("Mondial", "White", 12), ("Pink Floyd", "Pink", 12)]}
        gr = {n: Grade.objects.get_or_create(name=n, defaults={"min_stem_length_cm": l})[0] for n, l in [("Grade A", 60), ("Grade B", 50)]}
        for r in ("Bent neck", "Botrytis", "Short stem", "Thrips damage"): RejectReason.objects.get_or_create(name=r)
        rr = RejectReason.objects.first()
        cr = {n: ColdRoom.objects.get_or_create(site=site, name=n, defaults={"capacity_boxes": 300})[0] for n in ("Cold Room 1", "Cold Room 2")}
        locs = [StorageLocation.objects.get_or_create(room=r, label=f"R{i}-B{j}", defaults={"capacity_boxes": 8})[0] for r in cr.values() for i in (1, 2) for j in (1, 2)]
        for r, base in zip(cr.values(), (2.0, 5.5)):
            for h in range(6):
                TemperatureReading.objects.create(room=r, temperature_c=D(str(round(base + random.uniform(-.3, .4), 1))), humidity_pct=D("88.5"), recorded_by=me,
                                                  recorded_at=timezone.now() - timedelta(hours=6 - h))
        for i, (vn, bl) in enumerate([("Explorer", "A-01"), ("Mondial", "A-02"), ("Pink Floyd", "B-01")], 1):
            block, _ = Block.objects.get_or_create(code=bl, defaults={"farm": farm, "area_m2": 4200})
            p, _ = Planting.objects.get_or_create(code=f"{vn[:3].upper()}-0326-0{i}", defaults={"block": block, "variety": vs[vn], "bed_reference": f"Beds 1-{10*i}", "plants_required": 16000,
                    "propagation_source": "Tissue culture - Kenya nursery", "planted_on": date(2026, 3, 10), "stage": "HARVESTING"})
            CropTreatment.objects.get_or_create(planting=p, kind="FUNGICIDE", applied_on=date.today() - timedelta(days=3), defaults={"product": "Amistar", "dose": "0.5 l/ha", "pre_harvest_interval_days": 1, "applied_by": me})
            h = Harvest.objects.create(planting=p, harvested_on=date.today() - timedelta(days=6 - i), stems=4000, recorded_by=me)
            rc = Receiving.objects.create(harvest=h, stems_received=3950, stems_rejected=50, reject_reason=rr, received_by=me)
            for g, n in (("Grade A", 2) , ("Grade B", 1)):
                gd = Grading.objects.create(receiving=rc, grade=gr[g], stems=n * 1000)
                for k in range(n * 4):
                    b = Box.objects.create(grading=gd, box_type="HB", bunches=10, stems_per_bunch=25)
                    if k < n * 3:
                        b.location = locs[(i + k) % len(locs)]; b.move("COLD_ROOM", me)
        Box.objects.filter(code__endswith="1").update(stored_at=timezone.now() - timedelta(days=9))
        c, _ = Customer.objects.get_or_create(name="Bloemen Groothandel BV", defaults={"customer_type": "WHOLESALER", "contact_person": "Jan de Vries", "email": "purchasing@bloemen.example",
            "phone": "+31 20 555 0101", "city": "Aalsmeer", "country": "Netherlands", "currency": "EUR", "payment_terms_days": 21, "credit_limit": 50000, "incoterm": "FCA",
            "delivery_address": "Legmeerdijk 313, Aalsmeer", "packing_notes": "Sleeve each bunch; customer barcode label on box end; 60 cm minimum."})
        Customer.objects.get_or_create(name="Sunrise Supermarkets UK", defaults={"customer_type": "RETAILER", "contact_person": "Amy Clarke", "city": "Bristol", "country": "United Kingdom", "currency": "GBP", "incoterm": "CIP"})
        if not Order.objects.exists():
            o = Order.objects.create(customer=c, status="CONFIRMED", customer_po="PO-88213", destination="AMS", requested_delivery=date.today() + timedelta(days=4), created_by=me,
                                     delivery_instructions="Deliver to dock 4 before 06:00.")
            OrderLine.objects.create(order=o, variety=vs["Explorer"], grade=gr["Grade A"], stem_length_cm=60, boxes_ordered=5, bunches_per_box=10, stems_per_bunch=25, price_per_stem=D("0.32"))
            OrderLine.objects.create(order=o, variety=vs["Mondial"], grade=gr["Grade A"], stem_length_cm=60, boxes_ordered=3, bunches_per_box=10, stems_per_bunch=25, price_per_stem=D("0.29"))
            c2 = Customer.objects.get(name="Sunrise Supermarkets UK")
            o2 = Order.objects.create(customer=c2, status="CONFIRMED", customer_po="SR-4471", destination="LHR", requested_delivery=date.today() + timedelta(days=1), created_by=me)
            OrderLine.objects.create(order=o2, variety=vs["Pink Floyd"], grade=gr["Grade A"], stem_length_cm=60, boxes_ordered=3, bunches_per_box=10, stems_per_bunch=25, price_per_stem=D("0.27"))
            Shipment.objects.create(customer=c, destination="AMS", airline="KLM Cargo", flight_no="KL564", awb="074-55510021", etd=timezone.now() + timedelta(days=3))
        self.stdout.write("Demo data loaded.")
