"""Real concurrent saves against PostgreSQL row locks.

TestCase wraps each test in one transaction, which would hide the locking, so
these tests use TransactionTestCase and separate threads, each with its own
database connection. The main thread holds the row lock while the workers
start, so both workers are waiting on the same lock when it is released.
"""

import threading
import time
import uuid
from unittest import skipUnless

from django.db import connection, connections, transaction
from django.test import TransactionTestCase

from . import rules, services
from .factories import make_shipment, make_user
from .models import HistoryEvent, Shipment


@skipUnless(connection.vendor == "postgresql", "Row locking needs PostgreSQL.")
class ConcurrentSaveTests(TransactionTestCase):
    def setUp(self):
        self.dispatcher = make_user("dispatch_one", "dispatcher")
        self.driver = make_user("driver_one", "driver")
        self.first = make_shipment(self.dispatcher, "FDT-500", driver=self.driver)
        self.second = make_shipment(self.dispatcher, "FDT-501", driver=self.driver)

    def race(self, calls, lock_numbers):
        results = [None] * len(calls)

        def worker(index, kwargs):
            try:
                results[index] = services.record_driver_action(driver=self.driver, **kwargs)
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
            {"shipment_number": "FDT-500", "action": rules.DELAY, "expected_version": 2, "token": uuid.uuid4(),
             "note": "Waiting at the dock."},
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
        statuses = sorted(Shipment.objects.filter(shipment_number__in=["FDT-500", "FDT-501"]).values_list("status", flat=True))
        self.assertEqual(statuses, sorted([rules.PICKED_UP, rules.PLANNED]))
