"""How the app behaves with debug off, the way a server runs it.

The page tests in shipments/tests.py pass without any of this, because the
test client never opens a new database connection, serves a static file or
sits behind a proxy.
"""

import http.client
import importlib.util
import io
import logging
import os
import socket
import tempfile
import threading
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.handlers.wsgi import WSGIRequest
from django.core.management import call_command
from django.db import OperationalError, connection
from django.db.backends.utils import CursorWrapper
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from waitress import create_server

from shipments.factories import TEST_PASSWORD, make_user


def load_settings(**environment):
    """Run config/settings.py again with these environment variables, without touching the live settings."""
    path = Path(settings.BASE_DIR) / "config" / "settings.py"
    spec = importlib.util.spec_from_file_location("settings_under_test", path)
    module = importlib.util.module_from_spec(spec)
    environment = {"DJANGO_SECRET_KEY": "only-for-this-test", **environment}
    with mock.patch.dict(os.environ, environment):
        spec.loader.exec_module(module)
    return module


def database_down():
    """Every query fails the way it does when PostgreSQL has stopped."""
    return mock.patch.object(CursorWrapper, "execute", side_effect=OperationalError("simulated outage"))


class DatabaseOutageTests(TestCase):
    def test_connecting_to_a_silent_database_gives_up_in_seconds(self):
        # This server accepts the connection and never answers. Without a limit the page would hang with it.
        outcome = []
        with socket.create_server(("127.0.0.1", 0)) as silent_server:
            database = connection.copy()
            database.settings_dict.update(HOST="127.0.0.1", PORT=silent_server.getsockname()[1])

            def connect():
                try:
                    database.ensure_connection()
                except Exception as exc:  # The test inspects whatever came back.
                    outcome.append(exc)

            attempt = threading.Thread(target=connect, daemon=True)
            attempt.start()
            attempt.join(timeout=10)
            gave_up = not attempt.is_alive()
        attempt.join(timeout=10)
        self.assertTrue(gave_up, "Still waiting for the database after 10 seconds.")
        self.assertIsInstance(outcome[0], OperationalError)

    def test_outage_page_says_what_to_do_and_needs_no_database(self):
        client = Client(raise_request_exception=False)
        client.force_login(make_user("drew_driver", "driver"))
        with database_down(), self.assertLogs("django.request", level="ERROR"):
            response = client.get(reverse("driver_shipments"))
        self.assertContains(response, "Something went wrong on our side", status_code=500)
        self.assertContains(response, "Check its status and history before you resend", status_code=500)

    def test_a_failed_page_waits_for_the_database_only_once(self):
        client = Client(raise_request_exception=False)
        client.force_login(make_user("drew_driver", "driver"))
        with database_down() as attempts, self.assertLogs("django.request", level="ERROR"):
            client.get(reverse("driver_shipments"))
        self.assertEqual(attempts.call_count, 1)

    def test_health_check_follows_the_database(self):
        response = self.client.get("/healthz")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok"}))
        with database_down(), self.assertLogs("django.request", level="ERROR"):
            response = self.client.get("/healthz")
        self.assertEqual((response.status_code, response.json()), (503, {"status": "database unavailable"}))


class CrashLogTests(TestCase):
    def test_an_unhandled_error_reaches_the_server_log(self):
        client = Client(raise_request_exception=False)
        client.force_login(make_user("drew_driver", "driver"))
        log = io.StringIO()
        handlers = [*logging.getLogger().handlers, *logging.getLogger("django").handlers]
        streams = [mock.patch.object(h, "stream", log) for h in handlers if isinstance(h, logging.StreamHandler)]
        for stream in streams:
            stream.start()
            self.addCleanup(stream.stop)
        with mock.patch("shipments.views.driver.Paginator", side_effect=RuntimeError("simulated crash")):
            self.assertEqual(client.get(reverse("driver_shipments")).status_code, 500)
        self.assertIn(reverse("driver_shipments"), log.getvalue())
        self.assertIn("RuntimeError: simulated crash", log.getvalue())


class StaticFileTests(SimpleTestCase):
    def test_collected_css_is_served_with_debug_off(self):
        self.assertTrue(settings.STATIC_ROOT, "collectstatic has nowhere to put the files.")
        with tempfile.TemporaryDirectory() as folder, override_settings(DEBUG=False, STATIC_ROOT=folder):
            call_command("collectstatic", interactive=False, verbosity=0)
            response = Client().get("/static/css/app.css")
            self.assertEqual(response.status_code, 200)
            body = b"".join(response.streaming_content)
            response.close()
        self.assertEqual(body, (Path(settings.BASE_DIR) / "static" / "css" / "app.css").read_bytes())


class HttpsProxyTests(TestCase):
    """The proxy takes HTTPS from the browser and passes plain HTTP to the app."""

    SITE = "https://dispatch.example.com"

    @classmethod
    def setUpTestData(cls):
        make_user("drew_driver", "driver")

    def sign_in(self, loaded, *, host, origin=SITE):
        """Post the sign in form with the headers a proxy sends, under the settings that were loaded."""
        proxy_settings = {
            name: getattr(loaded, name)
            for name in ("ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "SECURE_PROXY_SSL_HEADER")
            if hasattr(loaded, name)
        }
        headers = {"host": host, "x-forwarded-proto": "https", "origin": origin}
        with override_settings(**proxy_settings):
            client = Client(enforce_csrf_checks=True, headers=headers)
            client.get(reverse("login"))
            form = {
                "username": "drew_driver",
                "password": TEST_PASSWORD,
                "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
            }
            return client.post(reverse("login"), form).status_code

    def test_sign_in_works_when_the_proxy_keeps_the_host_name(self):
        loaded = load_settings(DJANGO_ALLOWED_HOSTS="dispatch.example.com", DJANGO_BEHIND_HTTPS_PROXY="1")
        self.assertEqual(self.sign_in(loaded, host="dispatch.example.com"), 302)

    def test_sign_in_works_when_the_proxy_changes_the_host_name(self):
        loaded = load_settings(DJANGO_CSRF_TRUSTED_ORIGINS=self.SITE)
        self.assertEqual(self.sign_in(loaded, host="127.0.0.1"), 302)

    def test_other_sites_are_still_refused(self):
        loaded = load_settings(
            DJANGO_ALLOWED_HOSTS="dispatch.example.com",
            DJANGO_BEHIND_HTTPS_PROXY="1",
            DJANGO_CSRF_TRUSTED_ORIGINS=self.SITE,
        )
        with self.assertLogs("django.security.csrf", level="WARNING"):
            status = self.sign_in(loaded, host="dispatch.example.com", origin="https://elsewhere.example.net")
        self.assertEqual(status, 403)

    def test_waitress_passes_the_header_on_only_from_a_trusted_proxy(self):
        # Waitress removes X-Forwarded-Proto by default, so Django never sees it without the README's two options.
        def app(environ, start_response):
            start_response("200 OK", [])
            return [b"https" if WSGIRequest(environ).is_secure() else b"http"]

        def answer(**options):
            server = create_server(app, host="127.0.0.1", port=0, **options)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                site = http.client.HTTPConnection("127.0.0.1", server.effective_port, timeout=10)
                site.request("GET", "/", headers={"X-Forwarded-Proto": "https"})
                return site.getresponse().read()
            finally:
                site.close()
                server.close()

        trusted = {"trusted_proxy": "127.0.0.1", "trusted_proxy_headers": "x-forwarded-proto"}
        with override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https")):
            self.assertEqual(answer(), b"http")
            self.assertEqual(answer(**trusted), b"https")

    def test_the_proxy_header_is_ignored_unless_it_is_turned_on(self):
        self.assertFalse(hasattr(load_settings(), "SECURE_PROXY_SSL_HEADER"))
