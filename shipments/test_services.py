"""The save service: one transaction per change, retries, conflicts and access."""

import uuid
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.test import TestCase

from . import rules, services
from .factories import act, make_shipment, make_user
from .models import HistoryEvent, Shipment, SubmissionToken


class ServiceTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dispatcher = make_user("dispatch_one", "dispatcher")
        cls.driver = make_user("driver_one", "driver", display_name="Drew Patel")
        cls.other_driver = make_user("driver_two", "driver")

    def setUp(self):
        self.shipment = make_shipment(self.dispatcher, "FDT-100", driver=self.driver)

    def event_count(self):
        return HistoryEvent.objects.filter(shipment=self.shipment).count()

    def reload(self):
        self.shipment.refresh_from_db()
        return self.shipment


class CreateAndAssignTests(ServiceTestCase):
    def test_create_normalizes_number_and_records_event(self):
        shipment = make_shipment(self.dispatcher, "  fdt-200 ")
        self.assertEqual(shipment.shipment_number, "FDT-200")
        self.assertEqual(shipment.status, rules.PLANNED)
        self.assertEqual(shipment.record_version, 1)
        self.assertEqual(list(shipment.history.values_list("event_type", flat=True)), [HistoryEvent.CREATED])

    def test_delivery_before_pickup_is_refused(self):
        with self.assertRaises(ValidationError):
            make_shipment(self.dispatcher, "FDT-201", hours=-1)
        self.assertFalse(Shipment.objects.filter(shipment_number="FDT-201").exists())

    def test_duplicate_number_is_refused(self):
        with self.assertRaises(ValidationError):
            make_shipment(self.dispatcher, "fdt-100")

    def test_driver_cannot_create_or_assign(self):
        with self.assertRaises(services.AccessDenied):
            make_shipment(self.driver, "FDT-202")
        with self.assertRaises(services.AccessDenied):
            services.assign_shipment(self.driver, "FDT-100", self.other_driver)

    def test_assignment_bumps_version_and_records_driver(self):
        self.assertEqual(self.shipment.record_version, 2)
        self.assertEqual(self.shipment.current_assignment().driver, self.driver)
        assigned = self.shipment.history.get(event_type=HistoryEvent.ASSIGNED)
        self.assertEqual(assigned.summary(), "Assigned to Drew Patel")

    def test_second_assignment_and_inactive_driver_are_refused(self):
        with self.assertRaises(services.RuleRejected):
            services.assign_shipment(self.dispatcher, "FDT-100", self.other_driver)
        inactive = make_user("driver_gone", "driver", is_active=False)
        make_shipment(self.dispatcher, "FDT-203")
        with self.assertRaises(services.AccessDenied):
            services.assign_shipment(self.dispatcher, "FDT-203", inactive)


class DriverActionTests(ServiceTestCase):
    def test_pickup_changes_status_and_writes_history_and_token(self):
        token = uuid.uuid4()
        result = act(self.driver, self.shipment, rules.PICKUP, token=token)
        shipment = self.reload()
        self.assertFalse(result.replayed)
        self.assertEqual(shipment.status, rules.PICKED_UP)
        self.assertEqual(shipment.record_version, 3)
        self.assertEqual(result.event.old_values, {"status": rules.PLANNED, "record_version": 2})
        self.assertEqual(result.event.new_values, {"status": rules.PICKED_UP, "record_version": 3})
        self.assertEqual(result.event.actor, self.driver)
        self.assertEqual(SubmissionToken.objects.get(token=token).event, result.event)

    def test_full_lifecycle(self):
        for action in (rules.PICKUP, rules.TRANSIT, rules.DELIVER):
            act(self.driver, self.shipment, action)
        shipment = self.reload()
        self.assertEqual(shipment.status, rules.DELIVERED)
        self.assertEqual(shipment.record_version, 5)
        summaries = [event.summary() for event in shipment.history.all()]
        self.assertEqual(
            summaries,
            [
                "Shipment created",
                "Assigned to Drew Patel",
                "Planned to Picked Up",
                "Picked Up to In Transit",
                "In Transit to Delivered",
            ],
        )

    def test_refused_step_writes_nothing(self):
        before = self.event_count()
        with self.assertRaises(services.RuleRejected):
            act(self.driver, self.shipment, rules.DELIVER)
        shipment = self.reload()
        self.assertEqual((shipment.status, shipment.record_version), (rules.PLANNED, 2))
        self.assertEqual(self.event_count(), before)

    def test_delay_keeps_status_and_saves_trimmed_note(self):
        result = act(self.driver, self.shipment, rules.DELAY, note="  Flat tire on the trailer.  ")
        shipment = self.reload()
        self.assertEqual(shipment.status, rules.PLANNED)
        self.assertEqual(shipment.record_version, 3)
        self.assertEqual(result.event.event_type, rules.EVENT_DELAY)
        self.assertEqual(result.event.note, "Flat tire on the trailer.")

    def test_stale_version_is_a_conflict_and_writes_nothing(self):
        act(self.driver, self.shipment, rules.PICKUP)
        before = self.event_count()
        with self.assertRaises(services.VersionConflict) as caught:
            act(self.driver, self.shipment, rules.TRANSIT, expected_version=2)
        self.assertEqual(caught.exception.current_version, 3)
        self.assertEqual(self.reload().status, rules.PICKED_UP)
        self.assertEqual(self.event_count(), before)

    def test_retry_with_same_token_returns_the_saved_result(self):
        token = uuid.uuid4()
        first = act(self.driver, self.shipment, rules.PICKUP, token=token)
        before = self.event_count()
        retry = act(self.driver, self.shipment, rules.PICKUP, token=token, expected_version=2)
        self.assertTrue(retry.replayed)
        self.assertEqual(retry.event.pk, first.event.pk)
        self.assertEqual(self.reload().record_version, 3)
        self.assertEqual(self.event_count(), before)

    def test_retry_is_recognized_before_the_version_check(self):
        # The retry carries version 2, which is stale by now. It should still be
        # recognized as the pickup that already saved, not reported as a conflict.
        token = uuid.uuid4()
        act(self.driver, self.shipment, rules.PICKUP, token=token)
        act(self.driver, self.shipment, rules.TRANSIT)
        retry = act(self.driver, self.shipment, rules.PICKUP, token=token, expected_version=2)
        self.assertTrue(retry.replayed)
        self.assertEqual(self.reload().status, rules.IN_TRANSIT)

    def test_token_reused_for_a_different_change_is_refused(self):
        token = uuid.uuid4()
        act(self.driver, self.shipment, rules.PICKUP, token=token)
        with self.assertRaises(services.TokenReused):
            act(self.driver, self.shipment, rules.DELAY, note="Late", token=token, expected_version=2)

    def test_access_is_checked_before_a_retry_is_answered(self):
        token = uuid.uuid4()
        act(self.driver, self.shipment, rules.PICKUP, token=token)
        with self.assertRaises(services.AccessDenied):
            act(self.other_driver, self.shipment, rules.PICKUP, token=token, expected_version=2)

    def test_unknown_shipment_and_inactive_driver_are_refused(self):
        with self.assertRaises(services.AccessDenied):
            services.record_driver_action(
                driver=self.driver,
                shipment_number="NOPE-1",
                action=rules.PICKUP,
                expected_version=1,
                token=uuid.uuid4(),
            )
        self.driver.is_active = False
        self.driver.save()
        with self.assertRaises(services.AccessDenied):
            act(self.driver, self.shipment, rules.PICKUP)

    def test_failure_after_history_insert_rolls_back_the_whole_change(self):
        # The history event inserts first, then the token insert fails. The
        # status change, version increment and history event must all roll back.
        before = self.event_count()
        with mock.patch.object(SubmissionToken.objects, "create", side_effect=DatabaseError("simulated failure")):
            with self.assertRaises(DatabaseError):
                act(self.driver, self.shipment, rules.PICKUP)
        shipment = self.reload()
        self.assertEqual((shipment.status, shipment.record_version), (rules.PLANNED, 2))
        self.assertEqual(self.event_count(), before)


class AppendOnlyHistoryTests(ServiceTestCase):
    def test_model_refuses_edit_and_delete(self):
        event = self.shipment.history.first()
        event.note = "edited"
        with self.assertRaises(ValueError):
            event.save()
        with self.assertRaises(ValueError):
            event.delete()

    def test_database_refuses_bulk_update(self):
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                HistoryEvent.objects.filter(shipment=self.shipment).update(note="edited")
        self.assertFalse(HistoryEvent.objects.filter(note="edited").exists())

    def test_database_refuses_raw_delete(self):
        event = self.shipment.history.first()
        with self.assertRaises(DatabaseError):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("DELETE FROM shipments_historyevent WHERE id = %s", [event.pk])
        self.assertTrue(HistoryEvent.objects.filter(pk=event.pk).exists())

    def test_database_refuses_token_update(self):
        submission = SubmissionToken.objects.filter(event__shipment=self.shipment).first()
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                SubmissionToken.objects.filter(pk=submission.pk).update(payload_hash="0" * 64)
