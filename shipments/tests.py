"""The driver workflow through the web pages, the way a browser would use it."""

import uuid
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.contrib.sessions.models import Session
from django.db import DatabaseError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from unittest import mock

from . import rules
from .factories import TEST_PASSWORD, act, make_shipment, make_user
from .models import HistoryEvent, SubmissionToken


class ViewTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dispatcher = make_user("dana_dispatch", "dispatcher", display_name="Dana Ortiz")
        cls.driver = make_user("drew_driver", "driver", display_name="Drew Patel")
        cls.other_driver = make_user("riley_driver", "driver", display_name="Riley Chen")
        cls.mine = make_shipment(cls.dispatcher, "FDT-1001", driver=cls.driver)
        cls.theirs = make_shipment(cls.dispatcher, "FDT-1002", driver=cls.other_driver)
        cls.unassigned = make_shipment(cls.dispatcher, "FDT-1003")

    def detail_url(self, shipment):
        return reverse("shipment_detail", args=[shipment.shipment_number])

    def update_url(self, shipment):
        return reverse("record_update", args=[shipment.shipment_number])

    def post_update(self, shipment, action, *, version=None, token=None, note=""):
        shipment.refresh_from_db()
        data = {
            "action": action,
            "expected_version": shipment.record_version if version is None else version,
            "token": str(token or uuid.uuid4()),
            "note": note,
        }
        return self.client.post(self.update_url(shipment), data)


class SignInTests(ViewTestCase):
    def test_pages_need_a_signed_in_user(self):
        response = self.client.get(reverse("driver_shipments"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('driver_shipments')}")

    def test_sign_in_ignores_case_and_routes_by_role(self):
        response = self.client.post(reverse("login"), {"username": " DREW_Driver ", "password": TEST_PASSWORD}, follow=True)
        self.assertRedirects(response, reverse("driver_shipments"))
        self.client.logout()
        response = self.client.post(reverse("login"), {"username": "dana_dispatch", "password": TEST_PASSWORD}, follow=True)
        self.assertRedirects(response, reverse("dispatcher_shipments"))

    def test_wrong_password_gets_one_generic_message(self):
        response = self.client.post(reverse("login"), {"username": "drew_driver", "password": "wrong"})
        self.assertContains(response, "match an active account")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_inactive_account_cannot_sign_in(self):
        make_user("old_driver", "driver", is_active=False)
        response = self.client.post(reverse("login"), {"username": "old_driver", "password": TEST_PASSWORD})
        self.assertContains(response, "match an active account")

    def test_session_cookie_is_http_only_lax_and_lasts_30_minutes(self):
        response = self.client.post(reverse("login"), {"username": "drew_driver", "password": TEST_PASSWORD})
        cookie = response.cookies["sessionid"]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(cookie["max-age"], 1800)

    def test_session_expires_after_30_minutes_without_activity(self):
        self.client.post(reverse("login"), {"username": "drew_driver", "password": TEST_PASSWORD})
        self.assertEqual(self.client.get(reverse("driver_shipments")).status_code, 200)
        Session.objects.update(expire_date=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get(reverse("driver_shipments")).status_code, 302)

    def test_old_session_cookie_is_dead_after_logout(self):
        self.client.post(reverse("login"), {"username": "drew_driver", "password": TEST_PASSWORD})
        old_session = self.client.cookies["sessionid"].value
        self.client.post(reverse("logout"))
        self.client.cookies["sessionid"] = old_session
        self.assertEqual(self.client.get(reverse("driver_shipments")).status_code, 302)

    def test_logout_needs_post(self):
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertEqual(self.client.get(reverse("driver_shipments")).status_code, 302)


class DriverPageTests(ViewTestCase):
    def setUp(self):
        self.client.force_login(self.driver)

    def test_list_shows_only_my_shipments(self):
        response = self.client.get(reverse("driver_shipments"))
        self.assertContains(response, "FDT-1001")
        self.assertNotContains(response, "FDT-1002")
        self.assertNotContains(response, "FDT-1003")

    def test_list_shows_pickup_and_delivery_times(self):
        response = self.client.get(reverse("driver_shipments"))
        self.assertContains(response, "Pickup Dec 8, 8:00 AM CST")
        self.assertContains(response, "Deliver by Dec 8, 12:00 PM CST")

    def test_list_pages_hold_25_in_delivery_order(self):
        for i in range(25):
            make_shipment(self.dispatcher, f"FDT-3{i:03d}", driver=self.driver, hours=1 + i)
        first = self.client.get(reverse("driver_shipments"))
        second = self.client.get(reverse("driver_shipments") + "?page=2")
        self.assertEqual(len(first.context["page"].object_list), 25)
        self.assertEqual([s.shipment_number for s in second.context["page"].object_list], ["FDT-3024"])
        # FDT-1001 and FDT-3003 are both due at 18:00 UTC, so the shipment number breaks the tie.
        numbers = [s.shipment_number for s in first.context["page"].object_list]
        self.assertEqual(numbers[:5], ["FDT-3000", "FDT-3001", "FDT-3002", "FDT-1001", "FDT-3003"])

    def test_driver_with_nothing_assigned_sees_empty_state(self):
        self.client.force_login(make_user("new_driver", "driver"))
        response = self.client.get(reverse("driver_shipments"))
        self.assertContains(response, "No shipments are assigned to you right now.")

    def test_other_shipments_are_not_found(self):
        self.assertEqual(self.client.get(self.detail_url(self.theirs)).status_code, 404)
        self.assertEqual(self.client.get(self.detail_url(self.unassigned)).status_code, 404)

    def test_dispatcher_pages_are_forbidden(self):
        self.assertEqual(self.client.get(reverse("dispatcher_shipments")).status_code, 403)

    def test_detail_shows_history_in_order_and_one_next_step(self):
        response = self.client.get(self.detail_url(self.mine))
        self.assertContains(response, "Record pickup")
        self.assertNotContains(response, "Record delivery")
        body = response.content.decode()
        self.assertLess(body.index("Shipment created"), body.index("Assigned to Drew Patel"))

    def test_pickup_saves_and_redirects(self):
        response = self.post_update(self.mine, rules.PICKUP)
        # Don't let assertRedirects fetch the page, or it would use up the one time message.
        self.assertRedirects(response, self.detail_url(self.mine), fetch_redirect_response=False)
        page = self.client.get(response.url)
        self.assertContains(page, "Saved. Status is now Picked Up.")
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, rules.PICKED_UP)

    def test_double_submit_saves_once(self):
        token = uuid.uuid4()
        before = HistoryEvent.objects.filter(shipment=self.mine).count()
        first = self.post_update(self.mine, rules.PICKUP, version=2, token=token)
        second = self.post_update(self.mine, rules.PICKUP, version=2, token=token)
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertContains(self.client.get(second.url), "already saved")
        self.assertEqual(HistoryEvent.objects.filter(shipment=self.mine).count(), before + 1)

    def test_stale_form_gets_a_conflict_page(self):
        act(self.driver, self.mine, rules.DELAY, note="Running late.")
        response = self.post_update(self.mine, rules.PICKUP, version=2)
        self.assertContains(response, "saved a newer change", status_code=409)
        self.assertContains(response, "Reload this shipment", status_code=409)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, rules.PLANNED)

    def test_conflict_page_keeps_the_typed_delay_note(self):
        act(self.driver, self.mine, rules.PICKUP)
        response = self.post_update(self.mine, rules.DELAY, version=2, note="Dock door 4 is closed.")
        self.assertContains(response, ">Dock door 4 is closed.</textarea>", status_code=409)

    def test_refused_step_shows_the_rule(self):
        response = self.post_update(self.mine, rules.DELIVER)
        self.assertContains(response, "needs the status In Transit", status_code=400)

    def test_blank_delay_note_is_refused(self):
        response = self.post_update(self.mine, rules.DELAY, note="   ")
        self.assertContains(response, "Enter a delay note.", status_code=400)

    def test_delay_note_with_a_null_character_is_refused(self):
        response = self.post_update(self.mine, rules.DELAY, note="Flat\x00 tire")
        self.assertContains(response, "Remove it and try again.", status_code=400)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.record_version, 2)

    def test_address_that_cannot_be_a_shipment_number_is_not_found(self):
        for number in ("%00", "FDT-1001%00", "FDT_1001", "x" * 31):
            with self.subTest(number=number):
                self.assertEqual(self.client.get(f"/shipments/{number}/").status_code, 404)
                self.assertEqual(self.client.post(f"/shipments/{number}/update/").status_code, 404)

    def test_lowercase_shipment_number_still_opens(self):
        self.assertContains(self.client.get("/shipments/fdt-1001/"), "FDT-1001")

    def test_broken_form_fields_are_refused(self):
        response = self.client.post(
            self.update_url(self.mine), {"action": rules.PICKUP, "expected_version": "two", "token": "x"}
        )
        self.assertEqual(response.status_code, 400)
        response = self.post_update(self.mine, "teleport")
        self.assertEqual(response.status_code, 400)

    def test_database_failure_shows_a_visible_error_and_saves_nothing(self):
        with mock.patch.object(SubmissionToken.objects, "create", side_effect=DatabaseError("simulated failure")):
            with self.assertLogs("shipments.views", level="ERROR"):
                response = self.post_update(self.mine, rules.PICKUP)
        self.assertContains(response, "safe to try again", status_code=503)
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.status, self.mine.record_version), (rules.PLANNED, 2))

    def test_update_url_needs_post(self):
        self.assertEqual(self.client.get(self.update_url(self.mine)).status_code, 405)

    def test_posting_to_another_drivers_shipment_is_not_found(self):
        response = self.post_update(self.theirs, rules.PICKUP)
        self.assertEqual(response.status_code, 404)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.status, rules.PLANNED)

    def test_delay_note_is_escaped(self):
        self.post_update(self.mine, rules.DELAY, note="<script>alert(1)</script>")
        response = self.client.get(self.detail_url(self.mine))
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert(1)</script>")

    def test_csrf_token_is_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.driver)
        response = client.post(
            self.update_url(self.mine),
            {"action": rules.PICKUP, "expected_version": 2, "token": str(uuid.uuid4())},
        )
        self.assertEqual(response.status_code, 403)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, rules.PLANNED)


class DispatcherPageTests(ViewTestCase):
    def setUp(self):
        self.client.force_login(self.dispatcher)

    def test_list_shows_every_shipment_and_driver(self):
        response = self.client.get(reverse("dispatcher_shipments"))
        for text in ("FDT-1001", "FDT-1002", "FDT-1003", "Drew Patel", "Riley Chen", "Unassigned"):
            self.assertContains(response, text)

    def test_dispatcher_cannot_use_driver_pages(self):
        self.assertEqual(self.client.get(reverse("driver_shipments")).status_code, 403)
        self.assertEqual(self.post_update(self.mine, rules.PICKUP).status_code, 403)

    def test_dispatcher_sees_detail_without_update_forms(self):
        response = self.client.get(self.detail_url(self.mine))
        self.assertContains(response, "FDT-1001")
        self.assertNotContains(response, "Update this shipment")

    def test_delivered_shipment_offers_no_driver_form(self):
        self.assertContains(self.client.get(self.detail_url(self.mine)), "Move to another driver")
        for action in (rules.PICKUP, rules.TRANSIT, rules.DELIVER):
            act(self.driver, self.mine, action)
        response = self.client.get(self.detail_url(self.mine))
        self.assertNotContains(response, "Move to another driver")
        self.assertNotContains(response, "Assign a driver")
        self.assertContains(response, "Correct details")

    def test_times_show_in_central_time_on_both_sides_of_dst(self):
        winter = make_shipment(
            self.dispatcher, "FDT-2001", pickup=datetime(2026, 12, 8, 18, 0, tzinfo=dt_timezone.utc)
        )
        summer = make_shipment(
            self.dispatcher, "FDT-2002", pickup=datetime(2026, 7, 8, 17, 0, tzinfo=dt_timezone.utc)
        )
        self.assertContains(self.client.get(self.detail_url(winter)), "Dec 8, 2026, 12:00 PM CST")
        self.assertContains(self.client.get(self.detail_url(summer)), "Jul 8, 2026, 12:00 PM CDT")
