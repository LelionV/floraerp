from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from rest_framework.authtoken.models import Token
from exports.models import Shipment
from farm.testing import world
from sales.availability import save_order
from datetime import date, timedelta

API = "/api/mobile/v1/"

class MobileStock(TestCase):
    def setUp(self):
        call_command("seed_roles", verbosity=0)
        self.w = world(loc_capacity=2)
        self.user = User.objects.create_user("clerk", password="pw")
        self.user.groups.add(Group.objects.get(name="Cold Store Clerk"))
        self.auth = {"HTTP_AUTHORIZATION": "Token " + self.login("clerk", "pw")["token"]}

    def login(self, u, p):
        return self.client.post(API + "login/", {"username": u, "password": p}, content_type="application/json").json()

    def post(self, path, data): return self.client.post(API + path, data, content_type="application/json", **self.auth)

    def test_login_and_profile(self):
        self.assertEqual(self.client.post(API + "login/", {"username": "clerk", "password": "no"}, content_type="application/json").status_code, 401)
        me = self.client.get(API + "me/", **self.auth).json()
        self.assertTrue(me["can"]["book_in"]); self.assertEqual(me["config"]["label_mm"], [90, 60])
        self.assertEqual(self.client.get(API + "me/").status_code, 401)            # no token, no access

    def test_book_in_scan_relocate_and_idempotent_retry(self):
        b = self.w.box()
        r = self.post("stock/in/", {"code": b.code.lower(), "location": "CR1 / R1", "client_ref": "abc-1"}).json()
        self.assertTrue(r["ok"]); self.assertEqual(r["results"][0]["box"]["status"], "COLD_ROOM")
        again = self.post("stock/in/", {"code": b.code, "location": "CR1 / R1", "client_ref": "abc-1"}).json()
        self.assertTrue(again["results"][0]["duplicate"]); self.assertEqual(b.events.count(), 2)   # not applied twice
        self.assertEqual(self.post("stock/in/", {"code": b.code, "location": "CR1 / R1"}).json()["results"][0]["error_code"], "already_there")

    def test_batch_reports_each_scan_separately(self):
        a, b = self.w.box(), self.w.box()
        r = self.post("stock/in/", {"items": [{"code": a.code, "location": "R1"}, {"code": "BX-NOPE", "location": "R1"}, {"code": b.code, "location": "R9"}]}).json()
        self.assertEqual([x["ok"] for x in r["results"]], [True, False, False])
        self.assertEqual([x.get("error_code") for x in r["results"][1:]], ["box_not_found", "location_not_found"])
        self.assertFalse(r["ok"])

    def test_full_location_is_refused(self):
        for _ in range(2): self.w.box(days=0)
        r = self.post("stock/in/", {"code": self.w.box().code, "location": "R1"}).json()
        self.assertEqual(r["results"][0]["error_code"], "location_full")
        self.assertEqual(self.client.get(API + "locations/?free=1", **self.auth).json(), [])

    def test_book_out_allocates_loads_and_dispatches(self):
        b = self.w.box(days=0)
        order = save_order(self.w.user, None, self.w.customer, date.today() + timedelta(days=2), [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1, "price_per_stem": 0.3}])
        ship = Shipment.objects.create(customer=self.w.customer, destination="AMS")
        self.assertEqual(self.post("stock/out/", {"code": b.code}).json()["results"][0]["error_code"], "not_allocated")   # not on an order yet
        r = self.post("stock/out/", {"code": b.code, "order": order.code, "shipment": ship.code}).json()
        self.assertTrue(r["ok"], r); self.assertEqual(r["results"][0]["box"]["status"], "SHIPPED")
        ship.refresh_from_db(); self.assertEqual(ship.status, "LOADED")
        self.assertEqual(self.post("stock/out/", {"code": b.code}).json()["results"][0]["error_code"], "nothing_to_do")
        self.assertEqual(self.post(f"shipments/{ship.code}/dispatch/", {}).status_code, 403)       # a clerk can load but not dispatch a truck
        self.user.groups.add(Group.objects.get(name="Export Officer"))
        self.assertEqual(self.post(f"shipments/{ship.code}/dispatch/", {}).json()["boxes_dispatched"], 1)
        b.refresh_from_db(); ship.refresh_from_db()
        self.assertEqual((b.status, ship.status), ("DISPATCHED", "DISPATCHED"))

    def test_wrong_customer_shipment_is_refused(self):
        from sales.models import Customer
        b = self.w.box(days=0)
        order = save_order(self.w.user, None, self.w.customer, date.today() + timedelta(days=2), [{"variety": self.w.variety.pk, "grade": self.w.grade.pk, "boxes": 1}])
        other = Shipment.objects.create(customer=Customer.objects.create(name="Someone Else"))
        r = self.post("stock/out/", {"code": b.code, "order": order.code, "shipment": other.code}).json()
        self.assertEqual(r["results"][0]["error_code"], "wrong_customer")

    def test_write_off_needs_a_reason_and_scan_detail_shows_history(self):
        b = self.w.box(days=0)
        self.assertFalse(self.post("stock/writeoff/", {"code": b.code}).json()["ok"])
        self.assertTrue(self.post("stock/writeoff/", {"code": b.code, "reason": "Crushed in handling"}).json()["ok"])
        d = self.client.get(API + f"boxes/{b.code}/", **self.auth).json()
        self.assertEqual((d["status"], d["events"][0]["status"]), ("WRITTEN_OFF", "WRITTEN_OFF"))
        self.assertEqual(self.client.get(API + "stock/summary/", **self.auth).json()["by_status"]["WRITTEN_OFF"], 1)

    def test_roles_without_box_rights_cannot_book(self):
        auditor = User.objects.create_user("aud", password="pw"); auditor.groups.add(Group.objects.get(name="Auditor"))
        t = self.login("aud", "pw")["token"]
        r = self.client.post(API + "stock/in/", {"code": self.w.box().code, "location": "R1"}, content_type="application/json", HTTP_AUTHORIZATION="Token " + t)
        self.assertEqual(r.status_code, 403)


class MobileV17(TestCase):
    """Phone app v1.7: box history, harvesting, grading, stock take, temperatures, sprays."""
    def setUp(self):
        self.w = world(loc_capacity=5)
        from coldstore.models import ColdRoom
        ColdRoom.objects.filter(name="CR1").update(min_temp_c=1, max_temp_c=4, target_temp_c=2)
        User.objects.create_superuser("boss", password="pw")
        tok = self.client.post(API + "login/", {"username": "boss", "password": "pw"}, content_type="application/json").json()["token"]
        self.auth = {"HTTP_AUTHORIZATION": "Token " + tok}

    def get(self, path): return self.client.get(API + path, **self.auth)
    def post(self, path, data): return self.client.post(API + path, data, content_type="application/json", **self.auth)

    def test_profile_lists_new_abilities_and_lookups(self):
        can = self.get("me/").json()["can"]
        for k in ("harvest", "pack", "temperature", "treatment", "stocktake", "reprint"): self.assertTrue(can[k], k)
        lk = self.get("lookups/").json()
        self.assertEqual([g["name"] for g in lk["grades"]], ["Grade A"]); self.assertEqual(lk["locations"][0]["name"], "CR1 / R1")

    def test_box_detail_has_trace_events_and_changes(self):
        b = self.w.box(days=0)
        d = self.get(f"boxes/{b.code}/").json()
        self.assertEqual(d["status"], "COLD_ROOM")
        self.assertIn("Planting", [t["stage"] for t in d["trace"]])
        self.assertTrue(d["events"][0]["when"].startswith("Week "))
        self.assertIn("changes", d)

    def test_reprint_flags_the_label(self):
        b = self.w.box()
        from django.utils import timezone
        b.label_printed_at = timezone.now(); b.save()
        self.assertEqual(self.post(f"boxes/{b.code}/reprint/", {}).json()["box"]["label"], "Not printed")

    def test_harvest_then_pack_on_the_phone_and_retry_is_safe(self):
        r = self.post("harvest/", {"planting": "exp-1", "stems": 1200, "client_ref": "h-1"})
        self.assertEqual(r.status_code, 201, r.content)
        code = r.json()["batch"]["code"]; self.assertEqual(r.json()["batch"]["left_to_pack"], 1200)
        self.assertTrue(self.post("harvest/", {"planting": "EXP-1", "stems": 1200, "client_ref": "h-1"}).json()["duplicate"])
        g = self.w.grade.pk
        from farm.models import RejectReason
        rr = RejectReason.objects.create(name="Bent neck")
        bad = self.post(f"batches/{code}/pack/", {"grades": [{"grade": g, "stems": 1000}], "rejected": 300, "reject_reason": rr.pk})
        self.assertEqual(bad.status_code, 400)                                                # 1,300 > 1,200
        ok = self.post(f"batches/{code}/pack/", {"grades": [{"grade": g, "stems": 1000}], "rejected": 200, "reject_reason": rr.pk, "location": "CR1 / R1", "client_ref": "p-1"})
        self.assertEqual(ok.status_code, 201, ok.content)
        self.assertEqual(ok.json()["batch"]["left_to_pack"], 0); self.assertEqual(len(ok.json()["boxes"]), 4)   # 1,000 stems = 40 bunches = 4 boxes
        self.assertTrue(self.post(f"batches/{code}/pack/", {"grades": [{"grade": g, "stems": 10}], "client_ref": "p-1"}).json()["duplicate"])
        self.assertEqual(self.post(f"batches/{code}/pack/", {"grades": [{"grade": g, "stems": 10}]}).status_code, 400)

    def test_reject_needs_a_reason_and_future_day_is_refused(self):
        from datetime import date, timedelta
        self.assertEqual(self.post("harvest/", {"planting": "EXP-1", "stems": 10, "day": str(date.today() + timedelta(days=1))}).json()["error_code"], "future_day")
        r = self.post("harvest/", {"planting": "EXP-1", "stems": 100, "pack": True, "grades": [{"grade": self.w.grade.pk, "stems": 90}], "rejected": 10})
        self.assertEqual(r.json()["error_code"], "reason_required")

    def test_spray_blocks_harvest_until_safe(self):
        r = self.post("treatments/", {"planting": "EXP-1", "kind": "fungicide", "product": "Switch", "pre_harvest_interval_days": 3})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.post("harvest/", {"planting": "EXP-1", "stems": 50}).status_code, 400)
        self.assertEqual(len(self.get("plantings/EXP-1/").json()["blocked"]), 1)

    def test_temperature_out_of_range_is_flagged(self):
        r = self.post("temperature/", {"room": "CR1", "temperature_c": "5.4"}).json()
        self.assertFalse(r["in_range"])
        self.assertTrue(self.post("temperature/", {"room": "CR1", "temperature_c": 2}).json()["in_range"])
        self.assertTrue(self.get("rooms/").json()[0]["last"]["ok"])

    def test_stocktake_finds_missing_and_misplaced(self):
        here, gone, loose = self.w.box(days=0), self.w.box(days=0), self.w.box()
        r = self.post("stocktake/", {"location": "R1", "codes": [here.code, loose.code, "BX-NOPE"]}).json()
        self.assertEqual(r["ok"], [here.code]); self.assertEqual([m["code"] for m in r["missing"]], [gone.code])
        self.assertEqual([e["code"] for e in r["elsewhere"]], [loose.code]); self.assertEqual(r["unknown"], ["BX-NOPE"])
        fixed = self.post("stocktake/", {"location": "R1", "codes": [here.code, gone.code, loose.code], "fix": True}).json()
        self.assertEqual(fixed["moved"], [loose.code])

    def test_harvest_day_lists_batches_to_pack(self):
        self.post("harvest/", {"planting": "EXP-1", "stems": 300})
        d = self.get("harvest/day/").json()
        self.assertTrue(any(x["left_to_pack"] == 300 for x in d["to_pack"]))


class QrLinks(TestCase):
    """Labels hold a link (/s/?c=CODE) that a normal camera opens; the app and API read the code out of it."""
    def setUp(self):
        self.w = world()
        User.objects.create_superuser("boss", password="pw")
        tok = self.client.post(API + "login/", {"username": "boss", "password": "pw"}, content_type="application/json").json()["token"]
        self.auth = {"HTTP_AUTHORIZATION": "Token " + tok}

    def test_api_accepts_the_link(self):
        b = self.w.box()
        link = f"http://testserver/s/?c={b.code}"
        r = self.client.post(API + "stock/in/", {"code": link, "location": "http://testserver/s/?c=CR1%20%2F%20R1"}, content_type="application/json", **self.auth).json()
        self.assertTrue(r["ok"], r); self.assertEqual(r["results"][0]["code"], b.code)

    def test_link_opens_the_record_on_the_website(self):
        b = self.w.box()
        self.client.login(username="boss", password="pw")
        self.assertRedirects(self.client.get(f"/s/?c={b.code}"), f"/trace/?code={b.code}", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/s/?c=EXP-1").status_code, 302)
        page = self.client.get(f"/labels/print/?boxes={b.pk}").content.decode()
        self.assertIn("<svg", page)


class PhoneLabels(TestCase):
    """v1.8: box numbers and labels straight from the phone after cutting and boxing."""
    def setUp(self):
        self.w = world(loc_capacity=20)
        User.objects.create_superuser("boss", password="pw")
        tok = self.client.post(API + "login/", {"username": "boss", "password": "pw"}, content_type="application/json").json()["token"]
        self.auth = {"HTTP_AUTHORIZATION": "Token " + tok}

    def test_harvest_by_boxes_returns_box_numbers_and_labels(self):
        # 3 boxes × 10 bunches × 25 stems, sent as 750 stems: exactly 3 full boxes
        r = self.client.post(API + "harvest/", {"planting": "EXP-1", "stems": 800, "pack": True, "grades": [{"grade": self.w.grade.pk, "stems": 750}],
                                                "bunches_per_box": 10, "client_ref": "cut-1"}, content_type="application/json", **self.auth)
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertEqual(len(d["boxes"]), 3); self.assertEqual(d["loose_stems"], 0)
        lab = d["labels"][0]
        self.assertTrue(lab["qr"].endswith("/s/?c=" + lab["code"])); self.assertEqual(lab["stems"], 250); self.assertEqual(lab["label"], "Not printed")
        again = self.client.post(API + "harvest/", {"planting": "EXP-1", "stems": 800, "client_ref": "cut-1"}, content_type="application/json", **self.auth).json()
        self.assertEqual(again["boxes"], d["boxes"])                       # a resend gives the same box numbers

    def test_pending_labels_and_mark_printed(self):
        a, b = self.w.box(), self.w.box()
        pend = self.client.get(API + "labels/?pending=1", **self.auth).json()
        self.assertEqual({x["code"] for x in pend["labels"]}, {a.code, b.code}); self.assertEqual(pend["size_mm"], [90, 60])
        self.client.post(API + "labels/printed/", {"codes": [a.code]}, content_type="application/json", **self.auth)
        self.assertEqual([x["code"] for x in self.client.get(API + "labels/?pending=1", **self.auth).json()["labels"]], [b.code])
        self.assertEqual(self.client.get(API + f"labels/?codes={a.code}", **self.auth).json()["labels"][0]["label"], "Printed")
