"""Load fictional demo accounts and shipments.

Everything goes through the same services the web pages use, so the demo data
has real history events, record versions and submission tokens. The companies,
people and loads are made up.
"""

import os
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from shipments import rules, services
from shipments.models import Shipment

ACCOUNTS = [
    ("dana_dispatch", "Dana Ortiz", "dispatcher"),
    ("drew_driver", "Drew Patel", "driver"),
    ("riley_driver", "Riley Chen", "driver"),
]

# The size the specification's performance check calls for. acceptance/load_test.py expects these numbers.
LOAD_TEST_SHIPMENTS, LOAD_TEST_DRIVERS, LOAD_TEST_DISPATCHERS = 500, 25, 3

DELAY_NOTE = "Lane closure near the river bridge. Running about 90 minutes behind."

# number, customer, pickup, delivery, hours from now to pickup, hours in transit, driver, driver actions
# FDT-1003 is always an hour late, so the dashboard has something overdue to show.
SHIPMENTS = [
    ("FDT-1001", "Cedar Hollow Foods", "Memphis, TN", "Nashville, TN", 2, 5, "drew_driver", []),
    ("FDT-1002", "Bluegate Hardware", "Jackson, MS", "Memphis, TN", -1, 4, "drew_driver", [rules.PICKUP]),
    (
        "FDT-1003",
        "Lakeside Paper Co.",
        "Little Rock, AR",
        "Huntsville, AL",
        -10,
        9,
        "drew_driver",
        [rules.PICKUP, rules.TRANSIT, rules.DELAY],
    ),
    (
        "FDT-1004",
        "Summit Tile",
        "Chattanooga, TN",
        "Birmingham, AL",
        -12,
        3,
        "riley_driver",
        [rules.PICKUP, rules.TRANSIT, rules.DELIVER],
    ),
    ("FDT-1005", "Redfield Feed", "Nashville, TN", "Bowling Green, KY", 20, 2, "riley_driver", []),
    ("FDT-1006", "Harbor Lane Textiles", "Tupelo, MS", "Memphis, TN", 26, 3, None, []),
]


def add_shipment(dispatcher, number, route, driver, actions):
    """Create one shipment and move it along the way the pages would, so its history is real."""
    customer, origin, destination, pickup, delivery = route
    shipment = services.create_shipment(
        dispatcher,
        token=uuid.uuid4(),
        shipment_number=number,
        customer_label=customer,
        pickup_location=origin,
        delivery_location=destination,
        scheduled_pickup=pickup,
        scheduled_delivery=delivery,
    ).shipment
    if driver is None:
        return
    shipment = services.assign_shipment(
        dispatcher, number, driver, expected_version=shipment.record_version, token=uuid.uuid4()
    ).shipment
    for action in actions:
        shipment = services.record_driver_action(
            driver=driver,
            shipment_number=number,
            action=action,
            expected_version=shipment.record_version,
            token=uuid.uuid4(),
            note=DELAY_NOTE if action == rules.DELAY else "",
        ).shipment


def add_load_test_data(accounts, password, start):
    """Add accounts and shipments to the demo until it is big enough for the load test."""
    User = get_user_model()
    dispatchers = [accounts["dana_dispatch"]]
    drivers = [accounts["drew_driver"], accounts["riley_driver"]]
    for people, role, size in (
        (dispatchers, "dispatcher", LOAD_TEST_DISPATCHERS),
        (drivers, "driver", LOAD_TEST_DRIVERS),
    ):
        for n in range(len(people) + 1, size + 1):
            name = f"Load {role.title()} {n:02d}"
            people.append(
                User.objects.create_user(f"load_{role}_{n:02d}", password=password, display_name=name, role=role)
            )
    steps = [rules.PICKUP, rules.TRANSIT, rules.DELIVER]
    for n in range(len(SHIPMENTS), LOAD_TEST_SHIPMENTS):
        _number, customer, origin, destination, *_rest = SHIPMENTS[n % len(SHIPMENTS)]
        pickup = start + timedelta(minutes=30 * (n - LOAD_TEST_SHIPMENTS // 2))
        route = (customer, origin, destination, pickup, pickup + timedelta(hours=4))
        driver = drivers[n % len(drivers)] if n % 6 else None
        add_shipment(dispatchers[n % len(dispatchers)], f"LOAD-{n:04d}", route, driver, steps[: n % 4])


class Command(BaseCommand):
    help = "Create one dispatcher, two drivers and six fictional shipments for a demo."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            default=os.environ.get("FDT_DEMO_PASSWORD"),
            help="Password for all three demo accounts. Can also come from FDT_DEMO_PASSWORD.",
        )
        parser.add_argument(
            "--load-test",
            action="store_true",
            help="Also add enough accounts and shipments for acceptance/load_test.py.",
        )

    def handle(self, *args, **options):
        password = options["password"]
        if not password:
            raise CommandError("Give a password with --password or the FDT_DEMO_PASSWORD variable.")
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc

        User = get_user_model()
        usernames = [username for username, _name, _role in ACCOUNTS]
        if User.objects.filter(username__in=usernames).exists():
            raise CommandError("Demo data is already loaded. Use a fresh database to load it again.")

        with transaction.atomic():
            accounts = {
                username: User.objects.create_user(username, password=password, display_name=name, role=role)
                for username, name, role in ACCOUNTS
            }
            start = timezone.localtime().replace(minute=0, second=0, microsecond=0)
            for number, customer, origin, destination, offset, hours, driver, actions in SHIPMENTS:
                pickup = start + timedelta(hours=offset)
                route = (customer, origin, destination, pickup, pickup + timedelta(hours=hours))
                add_shipment(accounts["dana_dispatch"], number, route, accounts.get(driver), actions)
            if options["load_test"]:
                add_load_test_data(accounts, password, start)

        shipments = Shipment.objects.count()
        self.stdout.write(self.style.SUCCESS(f"Created {User.objects.count()} accounts and {shipments} shipments."))
        self.stdout.write("Sign in as dana_dispatch, drew_driver or riley_driver with the password you chose.")
