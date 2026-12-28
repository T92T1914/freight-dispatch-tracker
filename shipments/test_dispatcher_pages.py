"""FR5, FR7, FR8 and FR9 through the forms a dispatcher fills in."""

import uuid
from datetime import datetime, timezone
from unittest import mock

from django.db import DatabaseError
from django.urls import reverse

from . import rules
from .factories import act, assign, correct, make_user
from .models import HistoryEvent, Shipment, SubmissionToken
from .tests import ViewTestCase

DETAILS = {
    "customer_label": "Cedar Hollow Foods",
    "pickup_location": "Memphis, TN",
    "delivery_location": "Jackson, TN",
    "scheduled_pickup": "2026-12-08T08:00",
    "scheduled_delivery": "2026-12-08T10:30",
}


class DispatcherFormCase(ViewTestCase):
    def setUp(self):
        self.client.force_login(self.dispatcher)

    def post(self, page, shipment, token=None, version=None, **fields):
        """Send a form the way the page does, with the shipment's current version unless told otherwise."""
        shipment.refresh_from_db()
        data = {"token": token or uuid.uuid4(), "expected_version": version or shipment.record_version, **fields}
        return self.client.post(reverse(page, args=[shipment.shipment_number]), data)

    def assert_unchanged(self, shipment):
        before = (shipment.record_version, shipment.customer_label, shipment.status)
        shipment.refresh_from_db()
        self.assertEqual((shipment.record_version, shipment.customer_label, shipment.status), before)
        self.assertEqual(shipment.history.count(), shipment.record_version)


class NewShipmentPageTests(DispatcherFormCase):
    def create(self, token=None, **changes):
        data = {"token": token or uuid.uuid4(), "shipment_number": "load-001", **DETAILS, **changes}
        return self.client.post(reverse("new_shipment"), data)

    def test_new_shipment_is_planned_unassigned_and_recorded_once(self):
        response = self.create(shipment_number=" load-001 ", customer_label="  Cedar Hollow Foods ")
        self.assertRedirects(response, "/shipments/LOAD-001/")
        shipment = Shipment.objects.get(shipment_number="LOAD-001")
        self.assertEqual((shipment.status, shipment.record_version), (rules.PLANNED, 1))
        self.assertEqual(shipment.customer_label, "Cedar Hollow Foods")
        self.assertEqual(shipment.scheduled_pickup, datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc))
        self.assertIsNone(shipment.current_assignment())
        event = shipment.history.get()
        self.assertEqual((event.event_type, event.actor), (HistoryEvent.CREATED, self.dispatcher))

    def test_each_bad_field_is_named_and_the_rest_is_kept(self):
        too_long = "Ensure this value has at most {} characters (it has {})."
        cases = [
            ("shipment_number", "", "This field is required."),
            ("shipment_number", "LOAD_001", "Use 1 to 30 letters, digits or hyphens."),
            ("shipment_number", "x" * 31, too_long.format(30, 31)),
            ("shipment_number", "fdt-1001", "That shipment number is already in use."),
            ("customer_label", "   ", "This field is required."),
            ("customer_label", "x" * 101, too_long.format(100, 101)),
            ("pickup_location", "", "This field is required."),
            ("pickup_location", "x" * 201, too_long.format(200, 201)),
            ("delivery_location", "", "This field is required."),
            ("scheduled_pickup", "", "This field is required."),
            ("scheduled_pickup", "yesterday", "Enter a valid date/time."),
            ("scheduled_delivery", "2026-12-08T07:59", "Delivery can't be earlier than pickup."),
        ]
        shipments, events = Shipment.objects.count(), HistoryEvent.objects.count()
        for field, value, message in cases:
            with self.subTest(field=field, value=value[:12]):
                response = self.create(**{field: value})
                self.assertEqual(response.status_code, 400)
                self.assertFormError(response.context["form"], field, message)
                if field != "delivery_location":
                    self.assertContains(response, 'value="Jackson, TN"', status_code=400)
        self.assertEqual((Shipment.objects.count(), HistoryEvent.objects.count()), (shipments, events))

    def test_delivery_at_the_pickup_time_is_allowed(self):
        self.assertEqual(self.create(scheduled_delivery=DETAILS["scheduled_pickup"]).status_code, 302)

    def test_double_submit_creates_one_shipment(self):
        token = uuid.uuid4()
        self.create(token)
        response = self.create(token)
        self.assertRedirects(response, "/shipments/LOAD-001/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/shipments/LOAD-001/"), "LOAD-001 was already saved.")
        self.assertEqual(HistoryEvent.objects.filter(shipment__shipment_number="LOAD-001").count(), 1)

    def test_shipment_called_new_has_its_own_page(self):
        self.create(shipment_number="new")
        self.assertContains(self.client.get("/shipments/new/"), '<h1 class="h3 m-0">NEW</h1>', html=True)

    def test_missing_token_and_a_failing_database_save_nothing(self):
        data = {"shipment_number": "LOAD-001", **DETAILS}
        response = self.client.post(reverse("new_shipment"), data)
        self.assertContains(response, "The form was incomplete.", status_code=400)
        with mock.patch.object(SubmissionToken.objects, "create", side_effect=DatabaseError("simulated failure")):
            with self.assertLogs("shipments.views", level="ERROR"):
                response = self.create()
        self.assertContains(response, "safe to try again", status_code=503)
        self.assertContains(response, 'value="Cedar Hollow Foods"', status_code=503)
        self.assertFalse(Shipment.objects.filter(shipment_number="LOAD-001").exists())


class CorrectionPageTests(DispatcherFormCase):
    def test_form_opens_filled_in_and_saves_a_correction(self):
        page = self.client.get(reverse("correct_shipment", args=["FDT-1001"]))
        self.assertContains(page, 'value="2026-12-08T08:00"')
        self.assertNotContains(page, 'name="shipment_number"')
        response = self.post("correct_shipment", self.mine, **DETAILS)
        self.assertRedirects(response, "/shipments/FDT-1001/")
        detail = self.client.get("/shipments/FDT-1001/")
        self.assertContains(detail, "Details corrected")
        self.assertContains(detail, "Customer: Test Customer changed to Cedar Hollow Foods")
        self.assertContains(detail, "Delivery time: Dec 8, 2026, 12:00 PM CST changed to Dec 8, 2026, 10:30 AM CST")

    def test_fixed_fields_in_the_form_are_ignored(self):
        extra = {"shipment_number": "HACKED", "status": "delivered", "record_version": 90, "driver": 1}
        self.post("correct_shipment", self.mine, **DETAILS, **extra)
        self.mine.refresh_from_db()
        self.assertEqual(
            (self.mine.shipment_number, self.mine.status, self.mine.record_version), ("FDT-1001", "planned", 3)
        )
        self.assertEqual(self.mine.current_assignment().driver, self.driver)

    def test_stale_correction_keeps_what_was_typed_and_stays_stale(self):
        act(self.driver, self.mine, rules.PICKUP)
        self.mine.refresh_from_db()
        response = self.post("correct_shipment", self.mine, version=2, **DETAILS)
        self.assertContains(response, "Someone saved a newer change to this shipment first.", status_code=409)
        self.assertContains(response, 'value="Cedar Hollow Foods"', status_code=409)
        self.assertContains(response, 'name="expected_version" value="2"', status_code=409)
        self.assert_unchanged(self.mine)

    def test_bad_values_no_change_and_a_missing_version_are_refused(self):
        response = self.post("correct_shipment", self.mine, **{**DETAILS, "scheduled_delivery": "2026-12-08T07:00"})
        self.assertFormError(response.context["form"], "scheduled_delivery", "Delivery can't be earlier than pickup.")
        same = {
            "customer_label": "Test Customer",
            "pickup_location": "Memphis, TN",
            "delivery_location": "Nashville, TN",
            "scheduled_pickup": "2026-12-08T08:00",
            "scheduled_delivery": "2026-12-08T12:00",
        }
        response = self.post("correct_shipment", self.mine, **same)
        self.assertContains(response, "there was nothing to save", status_code=400)
        response = self.client.post(reverse("correct_shipment", args=["FDT-1001"]), {"token": uuid.uuid4(), **DETAILS})
        self.assertContains(response, "The form was incomplete.", status_code=400)
        self.assert_unchanged(self.mine)


class DriverChoicePageTests(DispatcherFormCase):
    def test_first_assignment(self):
        self.assertContains(self.client.get(self.detail_url(self.unassigned)), "Assign a driver")
        response = self.post("assign_shipment", self.unassigned, driver=self.driver.pk)
        self.assertRedirects(response, self.detail_url(self.unassigned), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.detail_url(self.unassigned)), "FDT-1003 is assigned to Drew Patel.")
        self.client.force_login(self.driver)
        self.assertContains(self.client.get(reverse("driver_shipments")), "FDT-1003")

    def test_only_active_drivers_are_offered_or_accepted(self):
        gone = make_user("gone_driver", "driver", display_name="Gone Driver", is_active=False)
        self.assertNotContains(self.client.get(self.detail_url(self.unassigned)), "Gone Driver")
        for driver in (gone.pk, self.dispatcher.pk, 999999, "", "x"):
            with self.subTest(driver=driver):
                self.assertEqual(self.post("assign_shipment", self.unassigned, driver=driver).status_code, 400)
        self.assertIsNone(self.unassigned.current_assignment())
        self.assert_unchanged(self.unassigned)

    def test_reassignment_moves_access_to_the_new_driver(self):
        old, new = self.client_class(), self.client_class()
        old.force_login(self.driver)
        new.force_login(self.other_driver)
        self.assertEqual(
            (old.get(self.detail_url(self.mine)).status_code, new.get(self.detail_url(self.mine)).status_code),
            (200, 404),
        )
        self.assertRedirects(
            self.post("reassign_shipment", self.mine, driver=self.other_driver.pk), self.detail_url(self.mine)
        )
        self.assertEqual(
            (old.get(self.detail_url(self.mine)).status_code, new.get(self.detail_url(self.mine)).status_code),
            (404, 200),
        )
        self.assertNotContains(old.get(reverse("driver_shipments")), "FDT-1001")
        update = {"action": rules.PICKUP, "expected_version": 3, "token": uuid.uuid4()}
        self.assertEqual(old.post(self.update_url(self.mine), update).status_code, 404)
        self.assertContains(self.client.get(self.detail_url(self.mine)), "Reassigned from Drew Patel to Riley Chen")

    def test_wrong_kind_of_assignment_is_refused(self):
        response = self.post("assign_shipment", self.mine, driver=self.other_driver.pk)
        self.assertContains(response, "Only an unassigned Planned shipment", status_code=400)
        response = self.post("reassign_shipment", self.unassigned, driver=self.driver.pk)
        self.assertContains(response, "assign one first", status_code=400)
        response = self.post("reassign_shipment", self.mine, driver=self.driver.pk)
        self.assertContains(response, "Drew Patel already has this shipment.", status_code=400)
        self.assert_unchanged(self.mine)
        self.assert_unchanged(self.unassigned)

    def test_stale_and_repeated_assignments(self):
        correct(self.dispatcher, self.unassigned, customer_label="New Name")
        self.unassigned.refresh_from_db()
        response = self.post("assign_shipment", self.unassigned, version=1, driver=self.driver.pk)
        self.assertContains(response, "Reload this shipment", status_code=409)
        self.assert_unchanged(self.unassigned)
        token = uuid.uuid4()
        self.post("assign_shipment", self.unassigned, token=token, version=2, driver=self.driver.pk)
        response = self.post("assign_shipment", self.unassigned, token=token, version=2, driver=self.driver.pk)
        self.assertRedirects(response, self.detail_url(self.unassigned), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.detail_url(self.unassigned)), "That was already saved.")
        self.assertEqual(self.unassigned.assignments.count(), 1)


class DispatcherAccessTests(ViewTestCase):
    """FR4: hiding a button isn't protection, so every address is asked for directly."""

    def test_drivers_and_visitors_are_refused(self):
        assign(self.dispatcher, self.unassigned, self.driver)
        data = {"token": uuid.uuid4(), "expected_version": 2, "driver": self.driver.pk, **DETAILS}
        forms = [reverse("new_shipment"), reverse("correct_shipment", args=["FDT-1001"])]
        posts = [*forms, *(reverse(name, args=["FDT-1001"]) for name in ("assign_shipment", "reassign_shipment"))]
        self.client.force_login(self.driver)
        for page in forms:
            self.assertEqual(self.client.get(page).status_code, 403, page)
        for page in posts:
            self.assertEqual(self.client.post(page, data).status_code, 403, page)
        self.client.logout()
        for page in posts:
            self.assertRedirects(self.client.post(page, data), f"{reverse('login')}?next={page}")
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.customer_label, self.mine.record_version), ("Test Customer", 2))

    def test_unknown_shipments_are_not_found(self):
        self.client.force_login(self.dispatcher)
        for name in ("correct_shipment", "assign_shipment", "reassign_shipment"):
            self.assertEqual(self.client.post(reverse(name, args=["NOPE-1"])).status_code, 404, name)
