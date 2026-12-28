"""The demo command that the README's setup steps use."""

from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse

from . import rules
from .factories import TEST_PASSWORD
from .management.commands import seed_demo
from .models import Shipment


def seed(**options):
    call_command("seed_demo", stdout=StringIO(), **options)


class SeedDemoTests(TestCase):
    def test_demo_has_real_history_and_working_accounts(self):
        seed(password=TEST_PASSWORD)
        self.assertEqual(get_user_model().objects.count(), 3)
        self.assertEqual(Shipment.objects.count(), 6)
        for shipment in Shipment.objects.all():
            self.assertEqual(shipment.history.count(), shipment.record_version)
        self.assertEqual(Shipment.objects.get(shipment_number="FDT-1004").status, rules.DELIVERED)
        self.assertTrue(self.client.login(username="dana_dispatch", password=TEST_PASSWORD))
        self.assertEqual(self.client.get(reverse("dispatcher_shipments")).context["summary"].overdue, 1)

    def test_weak_password_or_a_second_run_changes_nothing(self):
        for password in (None, "short", "password1234"):
            with self.subTest(password=password), self.assertRaises(CommandError):
                seed(password=password)
        self.assertFalse(get_user_model().objects.exists())
        seed(password=TEST_PASSWORD)
        with self.assertRaises(CommandError):
            seed(password=TEST_PASSWORD)
        self.assertEqual(Shipment.objects.count(), 6)

    def test_load_test_option_fills_up_to_the_wanted_size(self):
        sizes = {"LOAD_TEST_SHIPMENTS": 20, "LOAD_TEST_DRIVERS": 3, "LOAD_TEST_DISPATCHERS": 2}
        with mock.patch.multiple(seed_demo, **sizes):
            seed(password=TEST_PASSWORD, load_test=True)
        self.assertEqual(get_user_model().objects.count(), 5)
        self.assertEqual(Shipment.objects.count(), 20)
