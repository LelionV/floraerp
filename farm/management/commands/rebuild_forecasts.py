from django.core.management.base import BaseCommand
from production.forecast import rebuild
from production.models import Planting

class Command(BaseCommand):
    help = "Regenerate the cultivation schedule (harvest forecast) of every active planting. Rows edited by hand are kept."
    def handle(self, *a, **kw):
        n = sum(rebuild(p) for p in Planting.objects.exclude(stage="RETIRED"))
        self.stdout.write(f"{n} forecast rows generated.")
