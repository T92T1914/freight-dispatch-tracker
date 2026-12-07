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

ACCOUNTS = [
    ("dana_dispatch", "Dana Ortiz", "dispatcher"),
    ("drew_driver", "Drew Patel", "driver"),
    ("riley_driver", "Riley Chen", "driver"),
]

DELAY_NOTE = "Lane closure near the river bridge. Running about 90 minutes behind."

# number, customer, pickup, delivery, hours from 8 AM today to pickup, hours in transit, driver, driver actions
SHIPMENTS = [
    ("FDT-1001", "Cedar Hollow Foods", "Memphis, TN", "Nashville, TN", 2, 5, "drew_driver", []),
    ("FDT-1002", "Bluegate Hardware", "Jackson, MS", "Memphis, TN", 1, 4, "drew_driver", [rules.PICKUP]),
    (
        "FDT-1003",
        "Lakeside Paper Co.",
        "Little Rock, AR",
        "Huntsville, AL",
        -3,
        9,
        "drew_driver",
        [rules.PICKUP, rules.TRANSIT, rules.DELAY],
    ),
    (
        "FDT-1004",
        "Summit Tile",
        "Chattanooga, TN",
        "Birmingham, AL",
        -8,
        3,
        "riley_driver",
        [rules.PICKUP, rules.TRANSIT, rules.DELIVER],
    ),
    ("FDT-1005", "Redfield Feed", "Nashville, TN", "Bowling Green, KY", 20, 2, "riley_driver", []),
    ("FDT-1006", "Harbor Lane Textiles", "Tupelo, MS", "Memphis, TN", 26, 3, None, []),
]


class Command(BaseCommand):
    help = "Create one dispatcher, two drivers and six fictional shipments for a demo."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            default=os.environ.get("FDT_DEMO_PASSWORD"),
            help="Password for all three demo accounts. Can also come from FDT_DEMO_PASSWORD.",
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
            dispatcher = accounts["dana_dispatch"]
            start = timezone.localtime().replace(hour=8, minute=0, second=0, microsecond=0)

            for number, customer, origin, destination, offset, hours, driver, actions in SHIPMENTS:
                pickup_at = start + timedelta(hours=offset)
                shipment = services.create_shipment(
                    dispatcher,
                    shipment_number=number,
                    customer_label=customer,
                    pickup_location=origin,
                    delivery_location=destination,
                    scheduled_pickup=pickup_at,
                    scheduled_delivery=pickup_at + timedelta(hours=hours),
                )
                if driver is None:
                    continue
                shipment = services.assign_shipment(dispatcher, number, accounts[driver])
                for action in actions:
                    result = services.record_driver_action(
                        driver=accounts[driver],
                        shipment_number=number,
                        action=action,
                        expected_version=shipment.record_version,
                        token=uuid.uuid4(),
                        note=DELAY_NOTE if action == rules.DELAY else "",
                    )
                    shipment = result.shipment

        self.stdout.write(self.style.SUCCESS(f"Created {len(ACCOUNTS)} accounts and {len(SHIPMENTS)} shipments."))
        self.stdout.write("Sign in as dana_dispatch, drew_driver or riley_driver with the password you chose.")
