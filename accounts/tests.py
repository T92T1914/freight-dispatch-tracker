from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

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
        dispatcher = User.objects.create_user("dana_dispatch", password="x" * 12, display_name="Dana", role="dispatcher")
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
