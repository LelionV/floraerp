from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

A = {"a": "add", "c": "change", "d": "delete", "v": "view"}
ALL = ("farm", "production", "packhouse", "coldstore", "sales", "exports")
ROLES = {
    "Administrator": {**{k: "acdv" for k in ALL}, "audit": "v", "reports": "acdv"},
    "Farm Manager": {"farm": "acdv", "production": "acdv", "packhouse": "v", "coldstore": "v", "sales": "v", "exports": "v", "audit": "v", "reports": "av"},
    "Packhouse Supervisor": {"packhouse": "acv", "coldstore": "acv", "production": "v", "farm": "v", "sales": "v", "reports": "av"},
    "Cold Store Clerk": {"coldstore": "acv", "packhouse": "cv", "farm": "v", "sales": "v", "reports": "av"},
    "Sales Officer": {"sales": "acdv", "packhouse": "cv", "coldstore": "v", "exports": "v", "farm": "v", "reports": "av"},
    "Export Officer": {"exports": "acdv", "packhouse": "cv", "sales": "v", "coldstore": "v", "reports": "av"},
    "Auditor": {**{k: "v" for k in ALL}, "audit": "v", "reports": "v"},
}

class Command(BaseCommand):
    help = "Create default role groups with permissions."
    def handle(self, *a, **kw):
        for role, spec in ROLES.items():
            g, _ = Group.objects.get_or_create(name=role)
            perms = [p for app, acts in spec.items() for p in Permission.objects.filter(content_type__app_label=app)
                     if p.codename.split("_")[0] in {A[x] for x in acts}]
            g.permissions.set(perms)
            self.stdout.write(f"{role}: {len(perms)} permissions")
