"""Shared test fixtures: a small but complete farm-to-cold-store chain."""
from datetime import date, timedelta
from types import SimpleNamespace
from django.contrib.auth.models import User
from django.utils import timezone

def world(loc_capacity=12):
    from coldstore.models import ColdRoom, StorageLocation
    from farm.models import Block, Farm, Grade, Site, Variety
    from packhouse.models import Box, Grading, Receiving
    from production.models import Harvest, Planting
    from sales.models import Customer
    site = Site.objects.create(name="Naivasha")
    block = Block.objects.create(farm=Farm.objects.create(site=site, name="Farm 01"), code="A-01")
    variety = Variety.objects.create(name="Explorer", stems_per_bunch=25)
    grade = Grade.objects.create(name="Grade A")
    planting = Planting.objects.create(code="EXP-1", block=block, variety=variety, planted_on=date.today() - timedelta(days=90))
    harvest = Harvest.objects.create(planting=planting, harvested_on=date.today(), stems=5000)
    grading = Grading.objects.create(receiving=Receiving.objects.create(harvest=harvest, stems_received=5000), grade=grade, stems=5000)
    loc = StorageLocation.objects.create(room=ColdRoom.objects.create(site=site, name="CR1"), label="R1", capacity_boxes=loc_capacity)
    customer = Customer.objects.create(name="Bloemen BV", currency="EUR")
    user = User.objects.create_user("tester", password="x")

    def box(days=None):
        """A 10-bunch box. days=None leaves it boxed; days=N puts it in the cold store, stored N days ago."""
        b = Box.objects.create(grading=grading, bunches=10, stems_per_bunch=25)
        if days is not None:
            b.location = loc; b.move("COLD_ROOM", user)
            Box.objects.filter(pk=b.pk).update(stored_at=timezone.now() - timedelta(days=days)); b.refresh_from_db()
        return b
    return SimpleNamespace(site=site, variety=variety, grade=grade, planting=planting, loc=loc, customer=customer, user=user, box=box)
