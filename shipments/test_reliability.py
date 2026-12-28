"""NFR2: 100 updates, half of them broken partway through, never leave half a change behind."""

import itertools
import random
from unittest import mock

from django.db import DatabaseError
from django.test import TestCase

from . import rules, services
from .factories import act, assign, correct, make_shipment, make_user
from .models import Assignment, HistoryEvent, Shipment, SubmissionToken

# Every write a change makes, in the order the save service makes them.
BREAKING_POINTS = [
    (Assignment.objects, "create"),
    (Shipment, "save"),
    (HistoryEvent.objects, "create"),
    (SubmissionToken.objects, "create"),
]


class HundredUpdatesTest(TestCase):
    def snapshot(self):
        """Every row that a change could touch."""
        models = (Shipment, Assignment, HistoryEvent, SubmissionToken)
        return [list(model.objects.order_by("pk").values()) for model in models]

    def test_a_change_and_its_history_are_saved_together_or_not_at_all(self):
        dispatcher = make_user("dana_dispatch", "dispatcher")
        drivers = [make_user(f"driver_{i}", "driver") for i in range(3)]
        shipments = [make_shipment(dispatcher, f"REL-{i}", driver=drivers[i % 3]) for i in range(10)]
        choices = random.Random(20261227)  # A fixed seed, so a failure can be repeated.
        points = itertools.cycle(BREAKING_POINTS)
        saved = broken = 0

        for case in range(100):
            shipment = choices.choice(shipments)
            driver = shipment.current_assignment().driver
            shipment.refresh_from_db()
            next_action = rules.next_progress_action(shipment.status)
            changes = [lambda: correct(dispatcher, shipment, customer_label=f"Customer {case}")]
            if next_action:
                other = next(d for d in drivers if d != driver)
                changes += [
                    lambda: act(driver, shipment, next_action),
                    lambda: act(driver, shipment, rules.DELAY, note=f"Case {case}"),
                    lambda: assign(dispatcher, shipment, other, reassign=True),
                ]
            change = choices.choice(changes)
            before = self.snapshot()

            if case % 2:
                target, method = next(points)
                if target is Assignment.objects:
                    # Only a reassignment writes an assignment, so this case needs one.
                    shipment = make_shipment(dispatcher, f"REL-A{case}", driver=drivers[0])
                    before = self.snapshot()
                    change = lambda: assign(dispatcher, shipment, drivers[1], reassign=True)
                with self.subTest(case=case, broken_at=f"{target}.{method}"):
                    with mock.patch.object(target, method, side_effect=DatabaseError("simulated failure")):
                        with self.assertRaises(DatabaseError):
                            change()
                    self.assertEqual(self.snapshot(), before)
                broken += 1
            else:
                with self.subTest(case=case):
                    result = change()
                    self.assertIsInstance(result, services.SaveResult)
                    self.assertNotEqual(self.snapshot(), before)
                saved += 1

        self.assertEqual((saved, broken), (50, 50))
        for shipment in Shipment.objects.all():
            events = list(shipment.history.order_by("pk"))
            self.assertEqual(
                [e.new_values["record_version"] for e in events], list(range(1, shipment.record_version + 1))
            )
            self.assertEqual([e.new_values["status"] for e in events if "status" in e.new_values][-1], shipment.status)
            self.assertEqual(SubmissionToken.objects.filter(event__shipment=shipment).count(), len(events))
            self.assertEqual(shipment.assignments.filter(ended_at=None).count(), 1)
