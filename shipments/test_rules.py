"""The driver update rules on their own, with no database."""

from django.test import SimpleTestCase

from . import rules


class ProgressTransitionTests(SimpleTestCase):
    def test_each_step_moves_forward_once(self):
        cases = [
            (rules.PLANNED, rules.PICKUP, rules.PICKED_UP),
            (rules.PICKED_UP, rules.TRANSIT, rules.IN_TRANSIT),
            (rules.IN_TRANSIT, rules.DELIVER, rules.DELIVERED),
        ]
        for status, action, expected in cases:
            with self.subTest(status=status, action=action):
                change = rules.plan_driver_action(status, action)
                self.assertEqual(change.event_type, rules.EVENT_STATUS_CHANGE)
                self.assertEqual(change.old_status, status)
                self.assertEqual(change.new_status, expected)
                self.assertEqual(change.note, "")

    def test_skipping_or_going_back_is_refused(self):
        cases = [
            (rules.PLANNED, rules.DELIVER),
            (rules.PLANNED, rules.TRANSIT),
            (rules.PICKED_UP, rules.PICKUP),
            (rules.IN_TRANSIT, rules.PICKUP),
            (rules.DELIVERED, rules.DELIVER),
            (rules.DELIVERED, rules.PICKUP),
        ]
        for status, action in cases:
            with self.subTest(status=status, action=action):
                with self.assertRaises(rules.RuleViolation):
                    rules.plan_driver_action(status, action)

    def test_refusal_message_names_both_statuses(self):
        with self.assertRaisesMessage(rules.RuleViolation, "needs the status In Transit, but this shipment is Planned"):
            rules.plan_driver_action(rules.PLANNED, rules.DELIVER)

    def test_progress_action_ignores_a_note(self):
        change = rules.plan_driver_action(rules.PLANNED, rules.PICKUP, note="should not be kept")
        self.assertEqual(change.note, "")

    def test_unknown_status_or_action_is_refused(self):
        with self.assertRaises(rules.RuleViolation):
            rules.plan_driver_action("lost", rules.PICKUP)
        with self.assertRaises(rules.RuleViolation):
            rules.plan_driver_action(rules.PLANNED, "teleport")

    def test_next_progress_action(self):
        self.assertEqual(rules.next_progress_action(rules.PLANNED), rules.PICKUP)
        self.assertEqual(rules.next_progress_action(rules.PICKED_UP), rules.TRANSIT)
        self.assertEqual(rules.next_progress_action(rules.IN_TRANSIT), rules.DELIVER)
        self.assertIsNone(rules.next_progress_action(rules.DELIVERED))


class DelayReportTests(SimpleTestCase):
    def test_delay_keeps_status_and_trims_note(self):
        for status in (rules.PLANNED, rules.PICKED_UP, rules.IN_TRANSIT):
            with self.subTest(status=status):
                change = rules.plan_driver_action(status, rules.DELAY, "  Weather hold at the yard.  ")
                self.assertEqual(change.event_type, rules.EVENT_DELAY)
                self.assertEqual(change.old_status, status)
                self.assertEqual(change.new_status, status)
                self.assertEqual(change.note, "Weather hold at the yard.")

    def test_empty_or_blank_note_is_refused(self):
        for note in ("", "   ", "\n\t"):
            with self.subTest(note=note):
                with self.assertRaisesMessage(rules.RuleViolation, "Enter a delay note."):
                    rules.plan_driver_action(rules.PICKED_UP, rules.DELAY, note)

    def test_note_with_a_null_character_is_refused(self):
        # PostgreSQL can't store one in text, so trying again would never work.
        with self.assertRaisesMessage(rules.RuleViolation, "a character that can't be saved"):
            rules.plan_driver_action(rules.PICKED_UP, rules.DELAY, "Flat\x00 tire")

    def test_note_length_limit_applies_after_trimming(self):
        at_limit = "x" * rules.NOTE_MAX_LENGTH
        self.assertEqual(rules.plan_driver_action(rules.PLANNED, rules.DELAY, f"  {at_limit}  ").note, at_limit)
        with self.assertRaises(rules.RuleViolation):
            rules.plan_driver_action(rules.PLANNED, rules.DELAY, at_limit + "x")

    def test_delivered_shipment_takes_no_delay_report(self):
        self.assertFalse(rules.can_report_delay(rules.DELIVERED))
        with self.assertRaisesMessage(rules.RuleViolation, "delivered shipment"):
            rules.plan_driver_action(rules.DELIVERED, rules.DELAY, "Late")
