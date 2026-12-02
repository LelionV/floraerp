from django.contrib.auth.models import User
from django.test import TestCase
from audit.context import audit_ctx
from audit.models import AuditLog
from farm.testing import world

class AuditTrail(TestCase):
    def test_edit_logs_the_change_the_user_and_the_reason(self):
        w = world()
        with audit_ctx(w.user, "Renamed after survey"):
            w.site.name = "Naivasha North"; w.site.save()
        log = AuditLog.objects.get(action="UPDATE", model_name="Site")
        self.assertEqual((log.reason, log.user), ("Renamed after survey", w.user))
        self.assertIn("name: Naivasha → Naivasha North", log.changes)

    def test_api_edits_must_carry_a_reason(self):
        w = world()
        self.client.force_login(User.objects.create_superuser("boss", password="x"))
        url = f"/api/farm/site/{w.site.pk}/"
        self.assertEqual(self.client.patch(url, {"name": "X"}, content_type="application/json").status_code, 400)
        r = self.client.patch(url, {"name": "X", "reason": "Typo"}, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(reason="Typo").exists())
