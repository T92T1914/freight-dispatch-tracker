"""FR6, FR19 and FR20: finding shipments, totals across pages, late shipments and freshness."""

from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import rules
from .factories import act, assign, make_shipment, make_user
from .models import Shipment

NOW = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)  # noon in Memphis


class OverdueRuleTests(SimpleTestCase):
    def test_late_means_before_now_and_not_delivered(self):
        second = timedelta(seconds=1)
        for status in rules.STATUS_ORDER:
            undelivered = status != rules.DELIVERED
            with self.subTest(status=status):
                self.assertEqual(rules.is_overdue(status, NOW - second, NOW), undelivered)
                self.assertFalse(rules.is_overdue(status, NOW, NOW))
                self.assertFalse(rules.is_overdue(status, NOW + second, NOW))


class DashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dispatcher = make_user("dana_dispatch", "dispatcher", display_name="Dana Ortiz")
        cls.drew = make_user("drew_driver", "driver", display_name="Drew Patel")
        cls.riley = make_user("riley_driver", "driver", display_name="Riley Chen")
        # Thirty loads due an hour apart from 12:30 PM on Dec 7. Drew has the even ones and picks up every fourth.
        start = NOW - timedelta(hours=24, minutes=-30)
        for i in range(30):
            driver = cls.drew if i % 2 == 0 else cls.riley
            customer = "Cedar Hollow Foods" if i < 10 else "Bluegate 100% Hardware"
            pickup = start + timedelta(hours=i - 1)
            shipment = make_shipment(
                cls.dispatcher, f"LOAD-{i:03d}", driver=driver, customer_label=customer, pickup=pickup, hours=1
            )
            if i % 4 == 0:
                act(cls.drew, shipment, rules.PICKUP)

    def setUp(self):
        self.client.force_login(self.dispatcher)
        clock = mock.patch("shipments.views.dispatcher.timezone.now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def get(self, **query):
        return self.client.get(reverse("dispatcher_shipments"), query)

    def numbers(self, response):
        return [shipment.shipment_number for shipment in response.context["page"].object_list]

    def all_numbers(self, **query):
        first = self.get(**query)
        pages = range(1, first.context["page"].paginator.num_pages + 1)
        return [number for page in pages for number in self.numbers(self.get(page=page, **query))]

    def test_blank_search_lists_everything_in_delivery_order(self):
        response = self.get(text="")
        self.assertEqual(len(self.numbers(response)), 25)
        self.assertEqual(self.all_numbers(), [f"LOAD-{i:03d}" for i in range(30)])

    def test_equal_delivery_times_fall_back_to_the_number(self):
        due = {"pickup": NOW - timedelta(days=9), "hours": 1}
        for number in ("TIE-B", "TIE-A", "TIE-C"):
            make_shipment(self.dispatcher, number, **due)
        self.assertEqual(self.numbers(self.get())[:3], ["TIE-A", "TIE-B", "TIE-C"])

    def test_search_matches_part_of_a_number_or_customer_in_any_case(self):
        self.assertEqual(self.all_numbers(text="load-02"), [f"LOAD-{i:03d}" for i in range(20, 30)])
        self.assertEqual(self.all_numbers(text="CEDAR hollow"), [f"LOAD-{i:03d}" for i in range(10)])
        self.assertEqual(self.all_numbers(text="  007 "), ["LOAD-007"])
        # A percent sign is a character to find, not a wildcard.
        self.assertEqual(len(self.all_numbers(text="100%")), 20)
        self.assertEqual(self.all_numbers(text="%7"), [])

    def test_no_match_says_so_and_counts_zero(self):
        response = self.get(text="nothing like this")
        self.assertContains(response, "No shipments match those filters.")
        summary = response.context["summary"]
        self.assertEqual((summary.total, summary.overdue), (0, 0))
        self.assertEqual([count for _label, count in summary.by_status], [0, 0, 0, 0])

    def test_totals_cover_every_page(self):
        response = self.get()
        self.assertEqual(len(self.numbers(response)), 25)
        summary = response.context["summary"]
        self.assertEqual(summary.total, 30)
        self.assertEqual(summary.by_status, [("Planned", 22), ("Picked Up", 8), ("In Transit", 0), ("Delivered", 0)])
        self.assertEqual(summary.overdue, 24)

    def test_driver_and_status_filters_combine(self):
        self.assertEqual(self.all_numbers(driver=self.drew.pk), [f"LOAD-{i:03d}" for i in range(0, 30, 2)])
        self.assertEqual(self.all_numbers(status="picked_up"), [f"LOAD-{i:03d}" for i in range(0, 30, 4)])
        response = self.get(driver=self.drew.pk, status="planned", text="cedar")
        self.assertEqual(self.numbers(response), ["LOAD-002", "LOAD-006"])
        self.assertEqual(response.context["summary"].total, 2)
        self.assertEqual(self.numbers(self.get(driver=self.riley.pk, status="picked_up")), [])

    def test_driver_filter_follows_a_reassignment(self):
        assign(self.dispatcher, Shipment.objects.get(shipment_number="LOAD-002"), self.riley, reassign=True)
        self.assertNotIn("LOAD-002", self.all_numbers(driver=self.drew.pk))
        self.assertIn("LOAD-002", self.all_numbers(driver=self.riley.pk))

    def test_days_are_central_time_and_inclusive(self):
        # LOAD-011 is due at 11:30 PM Central on Dec 7, which is already Dec 8 in UTC.
        december_7 = self.all_numbers(first_day="2026-12-07", last_day="2026-12-07")
        self.assertEqual(december_7, [f"LOAD-{i:03d}" for i in range(12)])
        self.assertEqual(self.all_numbers(first_day="2026-12-08"), [f"LOAD-{i:03d}" for i in range(12, 30)])
        response = self.get(first_day="2026-12-08", last_day="2026-12-08", driver=self.drew.pk, status="picked_up")
        self.assertEqual(self.numbers(response), ["LOAD-012", "LOAD-016", "LOAD-020", "LOAD-024", "LOAD-028"])

    def test_day_filter_across_a_clock_change(self):
        # March 14, 2027 has 23 hours in Central Time. Both of these are late that evening.
        edge = datetime(2027, 3, 15, 4, 59, tzinfo=timezone.utc)
        make_shipment(self.dispatcher, "MARCH-14", pickup=edge, scheduled_delivery=edge)
        make_shipment(self.dispatcher, "MARCH-15", pickup=edge, scheduled_delivery=edge + timedelta(minutes=1))
        self.assertEqual(self.all_numbers(first_day="2027-03-14", last_day="2027-03-14"), ["MARCH-14"])

    def test_first_day_after_last_day_is_refused(self):
        response = self.get(first_day="2026-12-09", last_day="2026-12-08")
        self.assertContains(response, "be before the first day.", status_code=400)
        self.assertNotIn("page", response.context)

    def test_broken_filters_are_refused_and_not_ignored(self):
        for query in (
            {"driver": "999999"},
            {"driver": "x"},
            {"status": "lost"},
            {"first_day": "soon"},
            {"text": "a\x00"},
        ):
            with self.subTest(query=query):
                self.assertEqual(self.get(**query).status_code, 400)

    def test_page_links_keep_the_filters(self):
        self.assertContains(self.get(text="LOAD"), 'href="?text=LOAD&amp;page=2"')

    def test_late_shipments_are_labeled(self):
        due_now = make_shipment(self.dispatcher, "EDGE-NOW", pickup=NOW, hours=0)
        make_shipment(self.dispatcher, "EDGE-LATE", pickup=NOW - timedelta(seconds=1), hours=0)
        rows = {s.shipment_number: s.overdue for s in self.get(text="EDGE").context["page"].object_list}
        self.assertEqual(rows, {"EDGE-LATE": True, "EDGE-NOW": False})
        self.assertFalse(rows[due_now.shipment_number])

    def test_delivered_shipment_is_never_late(self):
        shipment = Shipment.objects.get(shipment_number="LOAD-000")
        before = self.get(text="LOAD-000")
        self.assertEqual(before.context["summary"].overdue, 1)
        self.assertContains(before, '<span class="badge status status-overdue">Overdue</span>', html=True)
        act(self.drew, shipment, rules.TRANSIT)
        act(self.drew, shipment, rules.DELIVER)
        after = self.get(text="LOAD-000")
        self.assertEqual(after.context["summary"].overdue, 0)
        self.assertEqual(after.context["summary"].by_status[3], ("Delivered", 1))
        self.assertNotContains(after, '<span class="badge status status-overdue">Overdue</span>', html=True)

    def test_page_shows_when_it_was_read_and_each_latest_update(self):
        response = self.get()
        self.assertContains(response, "As of Dec 8, 2026, 12:00:00 PM CST.")
        for shipment in response.context["page"].object_list:
            self.assertEqual(shipment.latest_update, shipment.history.last().occurred_at)

    def test_list_does_not_run_a_query_per_shipment(self):
        # Session, account, session save (3), filter choices, count, rows, drivers and totals.
        with self.assertNumQueries(10):
            self.get()
