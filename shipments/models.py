"""Shipment records, assignments and the history that explains every change.

The tables follow the entity relationship design: SHIPMENT, ASSIGNMENT,
HISTORY_EVENT and SUBMISSION_TOKEN, with ACCOUNT in the accounts app.
"""

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from . import rules

SHIPMENT_NUMBER_VALIDATOR = RegexValidator(
    r"^[A-Z0-9-]{1,30}$",
    "Use 1 to 30 letters, digits or hyphens.",
)


class Shipment(models.Model):
    STATUS_CHOICES = [(status, rules.status_label(status)) for status in rules.STATUS_ORDER]

    shipment_number = models.CharField(max_length=30, unique=True, validators=[SHIPMENT_NUMBER_VALIDATOR])
    customer_label = models.CharField(max_length=100)
    pickup_location = models.CharField(max_length=200)
    delivery_location = models.CharField(max_length=200)
    scheduled_pickup = models.DateTimeField()
    scheduled_delivery = models.DateTimeField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=rules.PLANNED)
    record_version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_shipments")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["scheduled_delivery", "shipment_number"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(scheduled_delivery__gte=models.F("scheduled_pickup")),
                name="shipment_delivery_at_or_after_pickup",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=list(rules.STATUS_ORDER)),
                name="shipment_status_is_known",
            ),
        ]

    @staticmethod
    def normalize_number(number):
        return (number or "").strip().upper()

    def save(self, *args, **kwargs):
        self.shipment_number = self.normalize_number(self.shipment_number)
        super().save(*args, **kwargs)

    def current_assignment(self):
        return self.assignments.filter(ended_at__isnull=True).select_related("driver").first()

    def __str__(self):
        return self.shipment_number


class Assignment(models.Model):
    """Who drives a shipment. An open row (no ended_at) is the current assignment."""

    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="assignments")
    driver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assignments")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assignments_made"
    )
    assigned_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["shipment"],
                condition=models.Q(ended_at__isnull=True),
                name="one_current_assignment_per_shipment",
            ),
        ]


class HistoryEvent(models.Model):
    """One committed change. Events are written once and never edited or deleted."""

    CREATED = "created"
    ASSIGNED = "assigned"
    EVENT_TYPES = [
        (CREATED, "Created"),
        (ASSIGNED, "Assigned"),
        (rules.EVENT_STATUS_CHANGE, "Status change"),
        (rules.EVENT_DELAY, "Delay report"),
    ]

    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="history")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="history_events")
    event_type = models.CharField(max_length=20, choices=EVENT_TYPES)
    occurred_at = models.DateTimeField(default=timezone.now)
    old_values = models.JSONField(default=dict, blank=True)
    new_values = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=rules.NOTE_MAX_LENGTH, blank=True)

    class Meta:
        ordering = ["id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("History events can't be changed after they are saved.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("History events can't be deleted.")

    def summary(self):
        """A short description for the history table."""
        if self.event_type == rules.EVENT_STATUS_CHANGE:
            old = rules.status_label(self.old_values.get("status"))
            new = rules.status_label(self.new_values.get("status"))
            return f"{old} to {new}"
        if self.event_type == self.ASSIGNED:
            return f"Assigned to {self.new_values.get('driver', 'a driver')}"
        if self.event_type == self.CREATED:
            return "Shipment created"
        return "Delay reported"


class SubmissionToken(models.Model):
    """The one save action that produced an event, so a retry can be recognized."""

    token = models.UUIDField(primary_key=True)
    event = models.OneToOneField(HistoryEvent, on_delete=models.PROTECT, related_name="submission")
    payload_hash = models.CharField(max_length=64)
    committed_at = models.DateTimeField(default=timezone.now)
