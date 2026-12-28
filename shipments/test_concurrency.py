"""Real concurrent saves against PostgreSQL row locks.

TestCase wraps each test in one transaction, which would hide the locking, so
these tests use TransactionTestCase and separate threads, each with its own
database connection. The main thread holds the row lock while the workers
start, so both workers are waiting on the same lock when it is released.
"""

import functools
import threading
import time
import uuid
from unittest import mock, skipUnless

from django.db import connection, connections, transaction
from django.test import TransactionTestCase

from . import rules, services
from .factories import DEFAULT_PICKUP, make_shipment, make_user
from .models import Assignment, HistoryEvent, Shipment


@skipUnless(connection.vendor == "postgresql", "Row locking needs PostgreSQL.")
class ConcurrentSaveTests(TransactionTestCase):
    def setUp(self):
        self.dispatcher = make_user("dispatch_one", "dispatcher")
        self.driver = make_user("driver_one", "driver")
        self.first = make_shipment(self.dispatcher, "FDT-500", driver=self.driver)
        self.second = make_shipment(self.dispatcher, "FDT-501", driver=self.driver)

    def race(self, calls, lock_numbers, save=None):
        save = save or functools.partial(services.record_driver_action, driver=self.driver)
        results = [None] * len(calls)

        def worker(index, kwargs):
            try:
                results[index] = save(**kwargs)
            except Exception as exc:  # The test inspects whatever each worker got.
                results[index] = exc
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=pair) for pair in enumerate(calls)]
        with transaction.atomic():
            list(Shipment.objects.select_for_update().filter(shipment_number__in=lock_numbers))
            for thread in threads:
                thread.start()
            time.sleep(0.5)  # Let both workers reach the lock before it is released.
        for thread in threads:
            thread.join(timeout=30)
        return results

    def test_two_different_saves_from_one_version_one_wins_one_conflicts(self):
        calls = [
            {"shipment_number": "FDT-500", "action": rules.PICKUP, "expected_version": 2, "token": uuid.uuid4()},
            {
                "shipment_number": "FDT-500",
                "action": rules.DELAY,
                "expected_version": 2,
                "token": uuid.uuid4(),
                "note": "Waiting at the dock.",
            },
        ]
        results = self.race(calls, ["FDT-500"])
        saved = [r for r in results if isinstance(r, services.SaveResult)]
        conflicts = [r for r in results if isinstance(r, services.VersionConflict)]
        self.assertEqual((len(saved), len(conflicts)), (1, 1), results)
        self.first.refresh_from_db()
        self.assertEqual(self.first.record_version, 3)
        self.assertEqual(HistoryEvent.objects.filter(shipment=self.first).count(), 3)

    def test_same_submission_twice_at_once_saves_once(self):
        token = uuid.uuid4()
        call = {"shipment_number": "FDT-500", "action": rules.PICKUP, "expected_version": 2, "token": token}
        results = self.race([dict(call), dict(call)], ["FDT-500"])
        self.assertTrue(all(isinstance(r, services.SaveResult) for r in results), results)
        self.assertEqual(sorted(r.replayed for r in results), [False, True])
        self.assertEqual(results[0].event.pk, results[1].event.pk)
        self.first.refresh_from_db()
        self.assertEqual((self.first.status, self.first.record_version), (rules.PICKED_UP, 3))

    def test_one_token_on_two_shipments_at_once_saves_only_one(self):
        token = uuid.uuid4()
        calls = [
            {"shipment_number": "FDT-500", "action": rules.PICKUP, "expected_version": 2, "token": token},
            {"shipment_number": "FDT-501", "action": rules.PICKUP, "expected_version": 2, "token": token},
        ]
        results = self.race(calls, ["FDT-500", "FDT-501"])
        saved = [r for r in results if isinstance(r, services.SaveResult)]
        reused = [r for r in results if isinstance(r, services.TokenReused)]
        self.assertEqual((len(saved), len(reused)), (1, 1), results)
        statuses = sorted(
            Shipment.objects.filter(shipment_number__in=["FDT-500", "FDT-501"]).values_list("status", flat=True)
        )
        self.assertEqual(statuses, sorted([rules.PICKED_UP, rules.PLANNED]))

    def test_two_dispatchers_assign_one_shipment_at_once(self):
        make_shipment(self.dispatcher, "FDT-502")
        drivers = [self.driver, make_user("driver_two", "driver")]
        calls = [
            {
                "dispatcher": self.dispatcher,
                "shipment_number": "FDT-502",
                "driver": driver,
                "expected_version": 1,
                "token": uuid.uuid4(),
            }
            for driver in drivers
        ]
        results = self.race(calls, ["FDT-502"], save=services.assign_shipment)
        self.assertEqual(sum(isinstance(r, services.SaveResult) for r in results), 1, results)
        self.assertEqual(sum(isinstance(r, services.VersionConflict) for r in results), 1, results)
        self.assertEqual(Assignment.objects.filter(shipment__shipment_number="FDT-502", ended_at=None).count(), 1)

    def test_driver_update_and_reassignment_at_once(self):
        # Whichever gets the lock first wins. The other sees a conflict or has lost access.
        new_driver = make_user("driver_two", "driver")
        shared = {"shipment_number": "FDT-500", "expected_version": 2}
        calls = [
            {
                "save": services.record_driver_action,
                "driver": self.driver,
                "action": rules.PICKUP,
                **shared,
                "token": uuid.uuid4(),
            },
            {
                "save": services.reassign_shipment,
                "dispatcher": self.dispatcher,
                "driver": new_driver,
                **shared,
                "token": uuid.uuid4(),
            },
        ]
        results = self.race(calls, ["FDT-500"], save=lambda save, **kwargs: save(**kwargs))
        refused = (services.VersionConflict, services.AccessDenied)
        self.assertEqual(sum(isinstance(r, services.SaveResult) for r in results), 1, results)
        self.assertEqual(sum(isinstance(r, refused) for r in results), 1, results)
        self.first.refresh_from_db()
        self.assertEqual((self.first.record_version, self.first.history.count()), (3, 3))

    def create_twice(self, tokens):
        """Send two creates for one shipment number and hold both at the insert until they are both there."""
        fields = {
            "customer_label": "Race Freight",
            "pickup_location": "Memphis, TN",
            "delivery_location": "Nashville, TN",
            "scheduled_pickup": DEFAULT_PICKUP,
            "scheduled_delivery": DEFAULT_PICKUP,
        }
        calls = [
            {"dispatcher": self.dispatcher, "shipment_number": "FDT-600", "token": token, **fields} for token in tokens
        ]
        both_ready = threading.Barrier(2, timeout=10)
        real_save = Shipment.save

        def wait_then_save(shipment, *args, **kwargs):
            both_ready.wait()
            return real_save(shipment, *args, **kwargs)

        with mock.patch.object(Shipment, "save", wait_then_save):
            results = self.race(calls, [], save=services.create_shipment)
        self.assertEqual(Shipment.objects.filter(shipment_number="FDT-600").count(), 1)
        self.assertEqual(HistoryEvent.objects.filter(shipment__shipment_number="FDT-600").count(), 1)
        return results

    def test_one_number_created_twice_at_once(self):
        results = self.create_twice([uuid.uuid4(), uuid.uuid4()])
        self.assertEqual(sum(isinstance(r, services.SaveResult) for r in results), 1, results)
        self.assertEqual(sum(isinstance(r, services.DuplicateNumber) for r in results), 1, results)

    def test_one_create_form_sent_twice_at_once(self):
        token = uuid.uuid4()
        results = self.create_twice([token, token])
        self.assertTrue(all(isinstance(r, services.SaveResult) for r in results), results)
        self.assertEqual(sorted(r.replayed for r in results), [False, True])
