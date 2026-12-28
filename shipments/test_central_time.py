"""Typed times on the two nights a year when Central Time jumps. In 2027 those are March 14 and November 7."""

from datetime import datetime, timezone

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import central_time
from .factories import make_shipment, make_user
from .models import Shipment


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


class CentralTimeTests(SimpleTestCase):
    def test_ordinary_times_use_the_offset_of_their_date(self):
        self.assertEqual(central_time.to_utc(datetime(2027, 1, 15, 8, 0)), utc(2027, 1, 15, 14, 0))
        self.assertEqual(central_time.to_utc(datetime(2027, 7, 15, 8, 0)), utc(2027, 7, 15, 13, 0))

    def test_skipped_hour_is_refused(self):
        for minute in (0, 30, 59):
            with self.subTest(minute=minute), self.assertRaises(central_time.NonexistentTime):
                central_time.to_utc(datetime(2027, 3, 14, 2, minute))
        self.assertEqual(central_time.to_utc(datetime(2027, 3, 14, 1, 59)), utc(2027, 3, 14, 7, 59))
        self.assertEqual(central_time.to_utc(datetime(2027, 3, 14, 3, 0)), utc(2027, 3, 14, 8, 0))

    def test_repeated_hour_needs_a_choice(self):
        wall_clock = datetime(2027, 11, 7, 1, 30)
        with self.assertRaises(central_time.AmbiguousTime):
            central_time.to_utc(wall_clock)
        self.assertEqual(central_time.to_utc(wall_clock, "CDT"), utc(2027, 11, 7, 6, 30))
        self.assertEqual(central_time.to_utc(wall_clock, "CST"), utc(2027, 11, 7, 7, 30))

    def test_only_the_repeated_hour_reports_a_zone_name(self):
        self.assertEqual(central_time.zone_name_if_ambiguous(utc(2027, 11, 7, 6, 30)), "CDT")
        self.assertEqual(central_time.zone_name_if_ambiguous(utc(2027, 11, 7, 7, 30)), "CST")
        self.assertEqual(central_time.zone_name_if_ambiguous(utc(2027, 11, 7, 8, 0)), "")
        self.assertEqual(central_time.zone_name_if_ambiguous(utc(2027, 7, 1, 6, 30)), "")


class ClockChangeFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dispatcher = make_user("dana_dispatch", "dispatcher")

    def setUp(self):
        self.client.force_login(self.dispatcher)

    def create(self, **changes):
        data = {
            "token": "7d9c1b5e-6a0f-4a55-9d0e-0c3b1f5f2a10",
            "shipment_number": "DST-1",
            "customer_label": "Night Shift Foods",
            "pickup_location": "Memphis, TN",
            "delivery_location": "Nashville, TN",
            "scheduled_pickup": "2027-11-06T20:00",
            "scheduled_delivery": "2027-11-07T01:30",
        }
        return self.client.post(reverse("new_shipment"), {**data, **changes})

    def test_repeated_hour_asks_which_one_and_then_saves_it(self):
        self.assertNotContains(self.client.get(reverse("new_shipment")), "scheduled_delivery_zone")
        response = self.create()
        self.assertContains(response, "That time happens twice that night.", status_code=400)
        self.assertContains(response, 'name="scheduled_delivery_zone"', status_code=400)
        self.assertNotContains(response, 'name="scheduled_pickup_zone"', status_code=400)
        self.assertFalse(Shipment.objects.exists())
        self.assertEqual(self.create(scheduled_delivery_zone="CST").status_code, 302)
        self.assertEqual(Shipment.objects.get().scheduled_delivery, utc(2027, 11, 7, 7, 30))
        self.assertContains(self.client.get("/shipments/DST-1/"), "Nov 7, 2027, 1:30 AM CST")

    def test_skipped_hour_is_refused(self):
        response = self.create(scheduled_pickup="2027-03-14T02:30", scheduled_delivery="2027-03-14T09:00")
        self.assertContains(response, "That time doesn&#x27;t exist.", status_code=400)
        self.assertFalse(Shipment.objects.exists())

    def test_correcting_another_field_keeps_a_repeated_hour(self):
        due = utc(2027, 11, 7, 7, 30)
        make_shipment(self.dispatcher, "DST-2", pickup=utc(2027, 11, 7, 1, 0), scheduled_delivery=due)
        page = self.client.get(reverse("correct_shipment", args=["DST-2"]))
        self.assertContains(page, '<option value="CST" selected>')
        data = {
            "token": "7d9c1b5e-6a0f-4a55-9d0e-0c3b1f5f2a11",
            "expected_version": 1,
            "customer_label": "Night Shift Foods",
            "pickup_location": "Memphis, TN",
            "delivery_location": "Nashville, TN",
            "scheduled_pickup": "2027-11-06T20:00",
            "scheduled_delivery": "2027-11-07T01:30",
            "scheduled_delivery_zone": "CST",
        }
        self.assertEqual(self.client.post(reverse("correct_shipment", args=["DST-2"]), data).status_code, 302)
        shipment = Shipment.objects.get(shipment_number="DST-2")
        self.assertEqual(shipment.scheduled_delivery, due)
        self.assertEqual(shipment.history.last().corrections(), [("Customer", "Test Customer", "Night Shift Foods")])
