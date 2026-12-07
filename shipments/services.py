"""Every shipment change goes through this module.

A change, its history event, the version increment and its submission token
commit together in one transaction, or none of them do (FR16 to FR18).
"""

import hashlib
import json
import uuid
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import rules
from .models import Assignment, HistoryEvent, Shipment, SubmissionToken


class SaveError(Exception):
    """A save was refused. The message is safe to show to the user."""


class AccessDenied(SaveError):
    pass


class VersionConflict(SaveError):
    def __init__(self, current_version):
        super().__init__(
            "Someone saved a newer change to this shipment first. "
            "Reload to see the current details, then try again."
        )
        self.current_version = current_version


class TokenReused(SaveError):
    pass


class RuleRejected(SaveError):
    pass


@dataclass(frozen=True)
class SaveResult:
    shipment: Shipment
    event: HistoryEvent
    replayed: bool


def payload_hash(payload):
    """A stable fingerprint of what a save asked for, used to recognize retries."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _commit_event(shipment, actor, event_type, old_values, new_values, note, token, digest):
    event = HistoryEvent.objects.create(
        shipment=shipment,
        actor=actor,
        event_type=event_type,
        occurred_at=timezone.now(),
        old_values=old_values,
        new_values=new_values,
        note=note,
    )
    SubmissionToken.objects.create(token=token, event=event, payload_hash=digest)
    return event


def _require_dispatcher(user):
    if not (user.is_active and user.is_dispatcher):
        raise AccessDenied("Only an active dispatcher can do that.")


def create_shipment(dispatcher, *, token=None, **fields):
    """Create a Planned shipment with no driver and record its creation event."""
    _require_dispatcher(dispatcher)
    shipment = Shipment(created_by=dispatcher, status=rules.PLANNED, record_version=1, **fields)
    shipment.shipment_number = Shipment.normalize_number(shipment.shipment_number)
    shipment.full_clean(exclude=["created_by"])
    token = token or uuid.uuid4()
    with transaction.atomic():
        shipment.save()
        values = {
            "shipment_number": shipment.shipment_number,
            "customer_label": shipment.customer_label,
            "pickup_location": shipment.pickup_location,
            "delivery_location": shipment.delivery_location,
            "scheduled_pickup": shipment.scheduled_pickup.isoformat(),
            "scheduled_delivery": shipment.scheduled_delivery.isoformat(),
            "status": shipment.status,
            "record_version": shipment.record_version,
        }
        digest = payload_hash({"create": values})
        _commit_event(shipment, dispatcher, HistoryEvent.CREATED, {}, values, "", token, digest)
    return shipment


def assign_shipment(dispatcher, shipment_number, driver, *, token=None):
    """Give an unassigned Planned shipment to one active driver (FR8)."""
    _require_dispatcher(dispatcher)
    if not (driver.is_active and driver.is_driver):
        raise AccessDenied("Shipments can only go to an active driver.")
    token = token or uuid.uuid4()
    number = Shipment.normalize_number(shipment_number)
    with transaction.atomic():
        shipment = Shipment.objects.select_for_update().get(shipment_number=number)
        if shipment.status != rules.PLANNED or shipment.assignments.filter(ended_at__isnull=True).exists():
            raise RuleRejected("Only an unassigned Planned shipment can take a first assignment.")
        Assignment.objects.create(shipment=shipment, driver=driver, assigned_by=dispatcher)
        old_version = shipment.record_version
        shipment.record_version += 1
        shipment.save(update_fields=["record_version"])
        digest = payload_hash({"assign": number, "driver": driver.pk})
        _commit_event(
            shipment,
            dispatcher,
            HistoryEvent.ASSIGNED,
            {"record_version": old_version},
            {"driver": driver.display_name, "driver_id": driver.pk, "record_version": shipment.record_version},
            "",
            token,
            digest,
        )
    return shipment


def record_driver_action(*, driver, shipment_number, action, expected_version, token, note=""):
    """Save a driver's pickup, transit, delivery or delay report.

    The order of checks matters. The row lock comes first so concurrent saves
    take turns. Access is checked before anything else is revealed. A retry
    with a known token returns the earlier result before the version check,
    because a retry carries the version that was current when it was first sent.
    """
    number = Shipment.normalize_number(shipment_number)
    note_text = rules.normalize_note(note) if action == rules.DELAY else ""
    digest = payload_hash(
        {"shipment": number, "action": action, "expected_version": int(expected_version), "note": note_text}
    )
    try:
        with transaction.atomic():
            # 1. Lock the row so concurrent saves on this shipment take turns.
            shipment = Shipment.objects.select_for_update().filter(shipment_number=number).first()
            # 2. Only the active, currently assigned driver gets any further.
            is_assignee = (
                shipment is not None
                and driver.is_active
                and driver.is_driver
                and shipment.assignments.filter(driver=driver, ended_at__isnull=True).exists()
            )
            if not is_assignee:
                raise AccessDenied("That shipment isn't assigned to you.")

            # 3. A known token is a retry. Return its saved result instead of saving again.
            earlier = SubmissionToken.objects.select_related("event").filter(token=token).first()
            if earlier is not None:
                if earlier.payload_hash != digest or earlier.event.actor_id != driver.pk:
                    raise TokenReused("This form was already used for a different change. Reload and try again.")
                return SaveResult(shipment=shipment, event=earlier.event, replayed=True)

            # 4. Someone else saved first if the version moved on.
            if shipment.record_version != int(expected_version):
                raise VersionConflict(shipment.record_version)

            # 5. The status rules decide what this action is allowed to change.
            try:
                change = rules.plan_driver_action(shipment.status, action, note)
            except rules.RuleViolation as exc:
                raise RuleRejected(str(exc)) from exc

            # 6. Status, version, history event and token commit together or not at all.
            old_version = shipment.record_version
            shipment.status = change.new_status
            shipment.record_version = old_version + 1
            shipment.save(update_fields=["status", "record_version"])
            event = _commit_event(
                shipment,
                driver,
                change.event_type,
                {"status": change.old_status, "record_version": old_version},
                {"status": change.new_status, "record_version": shipment.record_version},
                change.note,
                token,
                digest,
            )
    except IntegrityError as exc:
        # Two saves raced with one token on different shipments. The second
        # insert hit the token's primary key and its transaction rolled back.
        raise TokenReused("This form was already used for a different change. Reload and try again.") from exc
    return SaveResult(shipment=shipment, event=event, replayed=False)
