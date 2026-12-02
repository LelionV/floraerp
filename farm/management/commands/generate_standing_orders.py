from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from sales.standing import generate, weeks_ahead

class Command(BaseCommand):
    help = "Create the orders that standing orders need for the coming weeks (run daily, e.g. from cron)."
    def add_arguments(self, p):
        p.add_argument("--weeks", type=int, default=None, help="Weeks ahead (default STANDING_ORDER_WEEKS_AHEAD).")
    def handle(self, *a, weeks=None, **kw):
        user = User.objects.filter(is_superuser=True).order_by("pk").first()
        made = generate(user, ahead=weeks)
        self.stdout.write(f"Created {len(made)} order(s) from standing orders ({weeks if weeks is not None else weeks_ahead()} weeks ahead).")
        for o in made: self.stdout.write(f"  {o.code} {o.customer} {o.delivery_label}")
