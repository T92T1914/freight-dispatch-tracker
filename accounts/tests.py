"""Tests for users, the first dispatcher and the driver account pages."""

from io import StringIO
from unittest import mock

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.management.commands import createsuperuser
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from shipments import rules
from shipments.factories import TEST_PASSWORD, act, make_shipment, make_user

User = get_user_model()


class AccountTests(TestCase):
    def test_username_is_stored_lowercase_and_display_name_trimmed(self):
        user = User.objects.create_user("Drew_Driver", password="x" * 12, display_name="  Drew Patel ", role="driver")
        self.assertEqual(user.username, "drew_driver")
        self.assertEqual(user.display_name, "Drew Patel")
        self.assertIsNotNone(authenticate(username="DREW_DRIVER", password="x" * 12))

    def test_username_rules(self):
        for bad in ("ab", "has space", "dash-name", "x" * 31):
            with self.subTest(username=bad):
                user = User(username=bad, display_name="Someone", role="driver")
                user.set_password("x" * 12)
                with self.assertRaises(ValidationError):
                    user.full_clean()

    def test_database_refuses_an_unknown_role(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user("odd_role", password="x" * 12, display_name="Odd", role="admin")

    def test_home_sends_each_role_to_its_own_list(self):
        dispatcher = User.objects.create_user(
            "dana_dispatch", password="x" * 12, display_name="Dana", role="dispatcher"
        )
        driver = User.objects.create_user("drew_driver", password="x" * 12, display_name="Drew", role="driver")
        self.client.force_login(dispatcher)
        self.assertRedirects(self.client.get(reverse("home")), reverse("dispatcher_shipments"))
        self.client.force_login(driver)
        self.assertRedirects(self.client.get(reverse("home")), reverse("driver_shipments"))

    def test_password_policy(self):
        # NFR3: at least 12 characters, not a common password, stored only as a hash.
        for bad in ("abcdefghij1", "password1234"):
            with self.subTest(password=bad):
                with self.assertRaises(ValidationError):
                    validate_password(bad)
        validate_password("river-tile-58")
        user = User.objects.create_user("hash_check", password="river-tile-58", display_name="Hash", role="driver")
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))
        self.assertNotIn("river-tile-58", user.password)


class FirstDispatcherTests(TestCase):
    def test_readme_command_creates_a_dispatcher_who_can_sign_in(self):
        terminal = mock.Mock()
        terminal.isatty.return_value = True
        passwords = iter(["too-short", "too-short", TEST_PASSWORD, TEST_PASSWORD])
        with (
            mock.patch.object(createsuperuser.getpass, "getpass", side_effect=lambda *prompt: next(passwords)),
            mock.patch("builtins.input", return_value="n"),  # The answer to "Bypass password validation?"
        ):
            call_command(
                "createsuperuser",
                username="first_dispatch",
                display_name="First Dispatcher",
                role="dispatcher",
                stdin=terminal,
                stdout=StringIO(),
                stderr=StringIO(),
            )
        self.client.post(reverse("login"), {"username": "first_dispatch", "password": TEST_PASSWORD})
        self.assertEqual(self.client.get(reverse("new_driver")).status_code, 200)


class DriverAccountPageTests(TestCase):
    """FR2 and FR3 through the dispatcher's pages."""

    @classmethod
    def setUpTestData(cls):
        cls.dispatcher = make_user("dana_dispatch", "dispatcher", display_name="Dana Ortiz")
        cls.driver = make_user("drew_driver", "driver", display_name="Drew Patel")

    def setUp(self):
        self.client.force_login(self.dispatcher)

    def create(self, **changes):
        data = {
            "username": "new_driver",
            "display_name": "New Driver",
            "password1": TEST_PASSWORD,
            "password2": TEST_PASSWORD,
        }
        return self.client.post(reverse("new_driver"), {**data, **changes})

    def sign_in(self, username, password=TEST_PASSWORD):
        return self.client.post(reverse("login"), {"username": username, "password": password})

    def test_new_driver_can_sign_in(self):
        response = self.create(username=" New_Driver ", display_name="  New Driver ")
        self.assertRedirects(response, reverse("driver_accounts"))
        driver = User.objects.get(username="new_driver")
        self.assertEqual((driver.display_name, driver.role, driver.is_active), ("New Driver", "driver", True))
        self.assertFalse(driver.is_staff or driver.is_superuser)
        self.client.logout()
        self.assertRedirects(self.sign_in("new_driver"), reverse("home"), target_status_code=302)

    def test_bad_fields_are_named_and_create_nothing(self):
        cases = [
            ({"username": "DREW_Driver"}, "username", "That username is already taken."),
            ({"username": "ab"}, "username", "Use 3 to 30 letters, digits or underscores."),
            ({"username": "dash-name"}, "username", "Use 3 to 30 letters, digits or underscores."),
            ({"display_name": "   "}, "display_name", "This field is required."),
            ({"display_name": "x" * 81}, "display_name", "Ensure this value has at most 80 characters (it has 81)."),
            ({"password2": "something-else-entirely"}, "password2", "The two password fields didn\u2019t match."),
        ]
        for changes, field, message in cases:
            with self.subTest(changes=changes):
                response = self.create(**changes)
                self.assertEqual(response.status_code, 400)
                self.assertFormError(response.context["form"], field, message)
        for password in ("only11chars", "password1234", "918273645546"):
            with self.subTest(password=password):
                response = self.create(password1=password, password2=password)
                self.assertIn("password2", response.context["form"].errors)
        self.assertEqual(User.objects.count(), 2)

    def test_username_taken_after_the_form_was_checked(self):
        # Another dispatcher saves the same username between the check and the insert.
        with mock.patch("accounts.forms.DriverAccountForm.validate_unique"):
            response = self.create(username="drew_driver")
        self.assertFormError(response.context["form"], "username", "That username is already taken.")
        self.assertEqual(User.objects.count(), 2)

    def test_only_a_dispatcher_can_manage_accounts(self):
        pages = [reverse("driver_accounts"), reverse("new_driver"), reverse("deactivate_driver", args=[self.driver.pk])]
        self.client.force_login(self.driver)
        for page in pages:
            with self.subTest(page=page):
                self.assertEqual(self.client.get(page).status_code, 403)
        self.assertEqual(self.create().status_code, 403)
        self.assertEqual(self.client.post(pages[2]).status_code, 403)
        self.client.logout()
        for page in pages:
            with self.subTest(page=page, signed_in=False):
                self.assertRedirects(self.client.get(page), f"{reverse('login')}?next={page}")
        self.assertEqual(self.create().status_code, 302)
        self.assertEqual(User.objects.filter(is_active=True).count(), 2)

    def test_deactivated_driver_is_locked_out_and_the_records_stay(self):
        shipment = make_shipment(self.dispatcher, "FDT-1", driver=self.driver)
        act(self.driver, shipment, rules.DELAY, note="Fog on the bridge.")
        driver_browser = self.client_class()
        driver_browser.post(reverse("login"), {"username": "drew_driver", "password": TEST_PASSWORD})
        self.assertEqual(driver_browser.get(reverse("driver_shipments")).status_code, 200)

        page = reverse("deactivate_driver", args=[self.driver.pk])
        self.assertContains(self.client.get(page), "Deactivate Drew Patel?")
        self.assertRedirects(self.client.post(page), reverse("driver_accounts"))

        self.assertEqual(driver_browser.get(reverse("driver_shipments")).status_code, 302)
        again = driver_browser.post(reverse("login"), {"username": "drew_driver", "password": TEST_PASSWORD})
        self.assertContains(again, "match an active account")
        detail = self.client.get(reverse("shipment_detail", args=["FDT-1"]))
        self.assertContains(detail, "Drew Patel (deactivated)")
        self.assertContains(detail, "by Drew Patel")
        self.assertContains(detail, "Fog on the bridge.")
        self.assertContains(self.client.get(reverse("driver_accounts")), "Deactivated")

    def test_asking_does_not_deactivate_and_dispatchers_are_not_listed(self):
        self.client.get(reverse("deactivate_driver", args=[self.driver.pk]))
        self.driver.refresh_from_db()
        self.assertTrue(self.driver.is_active)
        for pk in (self.dispatcher.pk, 999999, 10**30):
            with self.subTest(pk=pk):
                self.assertEqual(self.client.post(reverse("deactivate_driver", args=[pk])).status_code, 404)
        self.dispatcher.refresh_from_db()
        self.assertTrue(self.dispatcher.is_active)
