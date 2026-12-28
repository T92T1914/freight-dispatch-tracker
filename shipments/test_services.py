"""The save service: one transaction per change, retries, conflicts and access."""

import uuid
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.test import TestCase

from . import rules, services
from .factories import DEFAULT_PICKUP, act, assign, correct, make_shipment, make_user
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
        with self.assertRaises(services.DuplicateNumber):
            make_shipment(self.dispatcher, "fdt-100")

    def test_driver_cannot_create_or_assign(self):
        with self.assertRaises(services.AccessDenied):
            make_shipment(self.driver, "FDT-202")
        with self.assertRaises(services.AccessDenied):
            assign(self.driver, self.shipment, self.other_driver)

    def test_assignment_bumps_version_and_records_driver(self):
        self.assertEqual(self.shipment.record_version, 2)
        self.assertEqual(self.shipment.current_assignment().driver, self.driver)
        assigned = self.shipment.history.get(event_type=HistoryEvent.ASSIGNED)
        self.assertEqual(assigned.summary(), "Assigned to Drew Patel")

    def test_second_assignment_and_inactive_driver_are_refused(self):
        with self.assertRaises(services.RuleRejected):
            assign(self.dispatcher, self.shipment, self.other_driver)
        inactive = make_user("driver_gone", "driver", is_active=False)
        unassigned = make_shipment(self.dispatcher, "FDT-203")
        with self.assertRaises(services.RuleRejected):
            assign(self.dispatcher, unassigned, inactive)
        self.assertIsNone(unassigned.current_assignment())

    def test_repeated_create_returns_the_first_result(self):
        fields = {
            "token": uuid.uuid4(),
            "shipment_number": "FDT-204",
            "customer_label": " Cedar Hollow Foods ",
            "pickup_location": "Memphis, TN",
            "delivery_location": "Jackson, TN",
            "scheduled_pickup": DEFAULT_PICKUP,
            "scheduled_delivery": DEFAULT_PICKUP,
        }
        first = services.create_shipment(self.dispatcher, **fields)
        again = services.create_shipment(self.dispatcher, **fields)
        self.assertEqual((first.replayed, again.replayed), (False, True))
        self.assertEqual(first.event.pk, again.event.pk)
        self.assertEqual(again.shipment.customer_label, "Cedar Hollow Foods")
        self.assertEqual(HistoryEvent.objects.filter(shipment=first.shipment).count(), 1)
        with self.assertRaises(services.TokenReused):
            services.create_shipment(self.dispatcher, **{**fields, "shipment_number": "FDT-205"})
        with self.assertRaises(services.TokenReused):
            services.create_shipment(make_user("dispatch_two", "dispatcher"), **fields)
        self.assertFalse(Shipment.objects.filter(shipment_number="FDT-205").exists())

    def test_repeated_assignment_returns_the_first_result(self):
        shipment = make_shipment(self.dispatcher, "FDT-206")
        token = uuid.uuid4()
        first = assign(self.dispatcher, shipment, self.driver, token=token)
        again = assign(self.dispatcher, shipment, self.driver, token=token, expected_version=1)
        self.assertEqual((again.replayed, again.event.pk), (True, first.event.pk))
        self.assertEqual((again.shipment.record_version, shipment.assignments.count()), (2, 1))

    def test_stale_assignment_is_a_conflict(self):
        shipment = make_shipment(self.dispatcher, "FDT-207")
        correct(self.dispatcher, shipment, customer_label="New Name")
        with self.assertRaises(services.VersionConflict):
            assign(self.dispatcher, shipment, self.driver, expected_version=1)
        self.assertIsNone(shipment.current_assignment())


class ReassignTests(ServiceTestCase):
    """FR9 and the access rule in FR4."""

    def test_new_driver_takes_over_and_the_old_one_loses_access(self):
        act(self.driver, self.shipment, rules.PICKUP)
        event = assign(self.dispatcher, self.shipment, self.other_driver, reassign=True).event
        self.assertEqual(self.reload().status, rules.PICKED_UP)
        self.assertEqual(self.shipment.record_version, 4)
        self.assertEqual(self.shipment.current_assignment().driver, self.other_driver)
        self.assertEqual(self.event_count(), 4)
        self.assertEqual(
            (event.old_values["driver_id"], event.new_values["driver_id"]), (self.driver.pk, self.other_driver.pk)
        )
        self.assertEqual((event.actor, event.summary()), (self.dispatcher, "Reassigned from Drew Patel to Driver Two"))
        ended = self.shipment.assignments.get(driver=self.driver)
        self.assertIsNotNone(ended.ended_at)
        with self.assertRaises(services.AccessDenied):
            act(self.driver, self.shipment, rules.TRANSIT)
        act(self.other_driver, self.shipment, rules.TRANSIT)
        self.assertEqual(self.reload().status, rules.IN_TRANSIT)

    def test_shipment_can_leave_a_deactivated_driver(self):
        self.driver.is_active = False
        self.driver.save()
        assign(self.dispatcher, self.shipment, self.other_driver, reassign=True)
        self.assertEqual(self.shipment.current_assignment().driver, self.other_driver)

    def test_refused_reassignments_write_nothing(self):
        inactive = make_user("driver_gone", "driver", is_active=False)
        for driver in (inactive, self.dispatcher, self.driver):
            with self.subTest(driver=driver), self.assertRaises(services.RuleRejected):
                assign(self.dispatcher, self.shipment, driver, reassign=True)
        with self.assertRaises(services.AccessDenied):
            assign(self.driver, self.shipment, self.other_driver, reassign=True)
        unassigned = make_shipment(self.dispatcher, "FDT-208")
        with self.assertRaises(services.RuleRejected):
            assign(self.dispatcher, unassigned, self.other_driver, reassign=True)
        for action in (rules.PICKUP, rules.TRANSIT, rules.DELIVER):
            act(self.driver, self.shipment, action)
        with self.assertRaises(services.RuleRejected):
            assign(self.dispatcher, self.shipment, self.other_driver, reassign=True)
        self.assertEqual(self.shipment.current_assignment().driver, self.driver)
        self.assertEqual((self.reload().record_version, self.event_count()), (5, 5))

    def test_failure_between_the_two_assignments_keeps_the_old_driver(self):
        with mock.patch("shipments.services.Assignment.objects.create", side_effect=DatabaseError("simulated")):
            with self.assertRaises(DatabaseError):
                assign(self.dispatcher, self.shipment, self.other_driver, reassign=True)
        self.assertEqual(self.shipment.current_assignment().driver, self.driver)
        self.assertEqual((self.reload().record_version, self.event_count()), (2, 2))


class CorrectionTests(ServiceTestCase):
    """FR7, and the correction events in FR16."""

    def test_correction_changes_only_what_was_different(self):
        act(self.driver, self.shipment, rules.PICKUP)
        later = DEFAULT_PICKUP + timedelta(hours=6)
        event = correct(
            self.dispatcher,
            self.shipment,
            customer_label="  Test Customer ",
            delivery_location="Knoxville, TN",
            scheduled_delivery=later,
        ).event
        shipment = self.reload()
        self.assertEqual((shipment.delivery_location, shipment.scheduled_delivery), ("Knoxville, TN", later))
        self.assertEqual((shipment.shipment_number, shipment.status), ("FDT-100", rules.PICKED_UP))
        self.assertEqual((shipment.current_assignment().driver, shipment.record_version), (self.driver, 4))
        self.assertEqual((event.actor, event.summary(), self.event_count()), (self.dispatcher, "Details corrected", 4))
        self.assertEqual(
            event.corrections(),
            [
                ("Delivery location", "Nashville, TN", "Knoxville, TN"),
                ("Delivery time", "Dec 8, 2026, 12:00 PM CST", "Dec 8, 2026, 2:00 PM CST"),
            ],
        )

    def test_delivered_shipment_can_still_be_corrected(self):
        for action in (rules.PICKUP, rules.TRANSIT, rules.DELIVER):
            act(self.driver, self.shipment, action)
        correct(self.dispatcher, self.shipment, customer_label="Corrected Name")
        self.assertEqual((self.reload().customer_label, self.shipment.status), ("Corrected Name", rules.DELIVERED))

    def test_bad_values_and_no_change_write_nothing(self):
        early = DEFAULT_PICKUP - timedelta(minutes=1)
        for details in ({"scheduled_delivery": early}, {"customer_label": "  "}, {"pickup_location": "x" * 201}):
            with self.subTest(details=details), self.assertRaises(ValidationError):
                correct(self.dispatcher, self.shipment, **details)
        with self.assertRaises(services.RuleRejected):
            correct(self.dispatcher, self.shipment, customer_label="Test Customer")
        self.assertEqual((self.reload().record_version, self.event_count()), (2, 2))

    def test_driver_cannot_correct_and_fixed_fields_stay_fixed(self):
        with self.assertRaises(services.AccessDenied):
            correct(self.driver, self.shipment, customer_label="Changed by a driver")
        for name in ("shipment_number", "status", "record_version", "created_by"):
            with self.subTest(name=name), self.assertRaises(TypeError):
                correct(self.dispatcher, self.shipment, **{name: "x"})
        self.assertEqual(self.reload().customer_label, "Test Customer")

    def test_stale_and_repeated_corrections(self):
        token = uuid.uuid4()
        first = correct(self.dispatcher, self.shipment, token=token, customer_label="First")
        again = correct(self.dispatcher, self.shipment, token=token, expected_version=2, customer_label="First")
        self.assertEqual((again.replayed, again.event.pk), (True, first.event.pk))
        with self.assertRaises(services.VersionConflict):
            correct(self.dispatcher, self.shipment, expected_version=2, customer_label="Second")
        with self.assertRaises(services.TokenReused):
            correct(self.dispatcher, self.shipment, token=token, expected_version=2, customer_label="Second")
        self.assertEqual((self.reload().customer_label, self.shipment.record_version), ("First", 3))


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
