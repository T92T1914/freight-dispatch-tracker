"""Small helpers that build accounts and shipments for the tests."""

import uuid
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.contrib.auth import get_user_model

from . import services

# Only used by the test database, which is created and dropped for each run.
TEST_PASSWORD = "unit-test-password-only"
DEFAULT_PICKUP = datetime(2026, 12, 8, 14, 0, tzinfo=dt_timezone.utc)


def make_user(username, role, *, display_name=None, is_active=True):
    return get_user_model().objects.create_user(
        username,
        password=TEST_PASSWORD,
        display_name=display_name or username.replace("_", " ").title(),
        role=role,
        is_active=is_active,
    )


def make_shipment(dispatcher, number, *, driver=None, pickup=DEFAULT_PICKUP, hours=4, **overrides):
    fields = {
        "shipment_number": number,
        "customer_label": "Test Customer",
        "pickup_location": "Memphis, TN",
        "delivery_location": "Nashville, TN",
        "scheduled_pickup": pickup,
        "scheduled_delivery": pickup + timedelta(hours=hours),
    }
    fields.update(overrides)
    shipment = services.create_shipment(dispatcher, **fields)
    if driver is not None:
        shipment = services.assign_shipment(dispatcher, shipment.shipment_number, driver)
    return shipment


def act(driver, shipment, action, *, note="", token=None, expected_version=None):
    """Run one driver action against the shipment's current version unless told otherwise."""
    shipment.refresh_from_db()
    return services.record_driver_action(
        driver=driver,
        shipment_number=shipment.shipment_number,
        action=action,
        expected_version=shipment.record_version if expected_version is None else expected_version,
        token=token or uuid.uuid4(),
        note=note,
    )
