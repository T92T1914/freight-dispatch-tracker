"""Every shipment change goes through this module.

A change, its history event, the version increment and its submission token
commit together in one transaction, or none of them do (FR16 to FR18).
Creating a shipment is its own function. Every other change runs through
_change_shipment, so the locking, retry and conflict checks exist once.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import rules
from .models import Assignment, HistoryEvent, Shipment, SubmissionToken

# The fields a dispatcher types in, and can correct later (FR5 and FR7).
DETAIL_FIELDS = ("customer_label", "pickup_location", "delivery_location", "scheduled_pickup", "scheduled_delivery")


class SaveError(Exception):
    """A save was refused. The message is safe to show to the user."""

    field = None  # The form field to blame, if there is one.


class AccessDenied(SaveError):
    pass


class DuplicateNumber(SaveError):
    field = "shipment_number"

    def __init__(self):
        super().__init__("That shipment number is already in use.")


class VersionConflict(SaveError):
    def __init__(self, current_version):
        super().__init__(
            "Someone saved a newer change to this shipment first. Reload to see the current details, then try again."
        )
        self.current_version = current_version


class TokenReused(SaveError):
    def __init__(self):
        super().__init__("This form was already used for a different change. Reload and try again.")


class RuleRejected(SaveError):
    pass


@dataclass(frozen=True)
class SaveResult:
    shipment: Shipment
    event: HistoryEvent
    replayed: bool


@dataclass(frozen=True)
class Change:
    """What one save did to a locked shipment, ready to be written to its history."""

    event_type: str
    old_values: dict
    new_values: dict
    note: str = ""


def payload_hash(payload):
    """A stable fingerprint of what a save asked for, used to recognize retries."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clean_details(fields):
    return {name: value.strip() if isinstance(value, str) else value for name, value in fields.items()}


def _as_json(fields):
    """Datetimes become UTC text so they can go in a history event and a fingerprint."""
    return {
        name: value.astimezone(dt_timezone.utc).isoformat() if isinstance(value, datetime) else value
        for name, value in fields.items()
    }


def _require_dispatcher(user):
    if not (user.is_active and user.is_dispatcher):
        raise AccessDenied("Only an active dispatcher can do that.")


def _earlier_save(token, digest, actor):
    """Return the event this token already saved, or None if the token is new."""
    earlier = SubmissionToken.objects.select_related("event__shipment").filter(token=token).first()
    if earlier is None:
        return None
    if earlier.payload_hash != digest or earlier.event.actor_id != actor.pk:
        raise TokenReused
    return earlier.event


def _commit_event(shipment, actor, change, token, digest):
    event = HistoryEvent.objects.create(
        shipment=shipment,
        actor=actor,
        event_type=change.event_type,
        occurred_at=timezone.now(),
        old_values=change.old_values,
        new_values=change.new_values,
        note=change.note,
    )
    SubmissionToken.objects.create(token=token, event=event, payload_hash=digest)
    return event


def create_shipment(dispatcher, *, token, shipment_number, **details):
    """Create a Planned shipment with no driver and record its creation event (FR5)."""
    _require_dispatcher(dispatcher)
    shipment = Shipment(
        shipment_number=Shipment.normalize_number(shipment_number), created_by=dispatcher, **_clean_details(details)
    )
    # The number is checked below, once a retry of this same form has been ruled out.
    shipment.full_clean(exclude=["created_by"], validate_unique=False)
    values = _as_json(
        {
            "shipment_number": shipment.shipment_number,
            **{name: getattr(shipment, name) for name in DETAIL_FIELDS},
            "status": shipment.status,
            "record_version": shipment.record_version,
        }
    )
    digest = payload_hash({"create": values})
    try:
        with transaction.atomic():
            earlier = _earlier_save(token, digest, dispatcher)
            if earlier is not None:
                return SaveResult(shipment=earlier.shipment, event=earlier, replayed=True)
            if Shipment.objects.filter(shipment_number=shipment.shipment_number).exists():
                raise DuplicateNumber
            shipment.save()
            event = _commit_event(shipment, dispatcher, Change(HistoryEvent.CREATED, {}, values), token, digest)
    except IntegrityError as exc:
        # Two creates raced. Either this same form was sent twice, or two people picked one number.
        earlier = _earlier_save(token, digest, dispatcher)
        if earlier is None:
            raise DuplicateNumber from exc
        return SaveResult(shipment=earlier.shipment, event=earlier, replayed=True)
    return SaveResult(shipment=shipment, event=event, replayed=False)


def _change_shipment(*, actor, shipment_number, expected_version, token, request, may_change, apply):
    """Save one change to an existing shipment.

    `request` is what the form asked for, `may_change(shipment)` says whether
    this person may touch the shipment, and `apply(shipment)` checks the rules,
    changes the shipment and returns a Change.

    The order of checks matters. The row lock comes first so concurrent saves
    take turns. Access is checked before anything else is revealed. A retry
    with a known token returns the earlier result before the version check,
    because a retry carries the version that was current when it was first sent.
    """
    number = Shipment.normalize_number(shipment_number)
    expected_version = int(expected_version)
    digest = payload_hash({"shipment": number, "expected_version": expected_version, **request})
    try:
        with transaction.atomic():
            # 1. Lock the row so concurrent saves on this shipment take turns.
            shipment = Shipment.objects.select_for_update().filter(shipment_number=number).first()
            # 2. Only someone allowed to change this shipment gets any further.
            if shipment is None or not may_change(shipment):
                raise AccessDenied("That shipment isn't available to you.")

            # 3. A known token is a retry. Return its saved result instead of saving again.
            earlier = _earlier_save(token, digest, actor)
            if earlier is not None:
                return SaveResult(shipment=shipment, event=earlier, replayed=True)

            # 4. Someone else saved first if the version moved on.
            if shipment.record_version != expected_version:
                raise VersionConflict(shipment.record_version)

            # 5. The rules decide what this request is allowed to change.
            try:
                change = apply(shipment)
            except rules.RuleViolation as exc:
                raise RuleRejected(str(exc)) from exc

            # 6. The change, version, history event and token commit together or not at all.
            change.old_values["record_version"] = expected_version
            shipment.record_version = change.new_values["record_version"] = expected_version + 1
            shipment.save()
            event = _commit_event(shipment, actor, change, token, digest)
    except IntegrityError as exc:
        # Two saves raced with one token on different shipments. The second
        # insert hit the token's primary key and its transaction rolled back.
        raise TokenReused from exc
    return SaveResult(shipment=shipment, event=event, replayed=False)


def correct_shipment(dispatcher, shipment_number, *, expected_version, token, **details):
    """Correct the customer, locations or times. The number, status and driver stay the same (FR7)."""
    _require_dispatcher(dispatcher)
    if not_correctable := set(details) - set(DETAIL_FIELDS):
        raise TypeError(f"These fields can't be corrected: {sorted(not_correctable)}")
    details = _clean_details(details)

    def apply(shipment):
        old = {name: getattr(shipment, name) for name in details}
        changed = [name for name in details if details[name] != old[name]]
        if not changed:
            raise rules.RuleViolation("Nothing was different, so there was nothing to save.")
        for name in changed:
            setattr(shipment, name, details[name])
        shipment.full_clean(exclude=["created_by"])
        return Change(
            HistoryEvent.CORRECTED,
            _as_json({name: old[name] for name in changed}),
            _as_json({name: details[name] for name in changed}),
        )

    return _change_shipment(
        actor=dispatcher,
        shipment_number=shipment_number,
        expected_version=expected_version,
        token=token,
        request={"action": "correct", **_as_json(details)},
        may_change=lambda shipment: True,
        apply=apply,
    )


def assign_shipment(dispatcher, shipment_number, driver, *, expected_version, token):
    """Give an unassigned Planned shipment to one active driver (FR8)."""
    return _set_driver(dispatcher, shipment_number, driver, expected_version, token, reassign=False)


def reassign_shipment(dispatcher, shipment_number, driver, *, expected_version, token):
    """Move an undelivered shipment to another active driver. Its status and history stay (FR9)."""
    return _set_driver(dispatcher, shipment_number, driver, expected_version, token, reassign=True)


def _set_driver(dispatcher, shipment_number, driver, expected_version, token, *, reassign):
    _require_dispatcher(dispatcher)

    def apply(shipment):
        current = shipment.current_assignment()
        if reassign:
            rules.check_reassignment(shipment.status, has_driver=current is not None)
            if current.driver_id == driver.pk:
                raise rules.RuleViolation(f"{driver.display_name} already has this shipment.")
        else:
            rules.check_assignment(shipment.status, has_driver=current is not None)

        # Lock the account too, so it can't be deactivated between this check and the commit.
        accounts = get_user_model().objects.select_for_update()
        new_driver = accounts.filter(pk=driver.pk, role="driver", is_active=True).first()
        if new_driver is None:
            raise rules.RuleViolation("Shipments can only go to an active driver.")

        old_values = {}
        if current is not None:
            old_values = {"driver": current.driver.display_name, "driver_id": current.driver_id}
            current.ended_at = timezone.now()
            current.save(update_fields=["ended_at"])
        Assignment.objects.create(shipment=shipment, driver=new_driver, assigned_by=dispatcher)
        return Change(
            HistoryEvent.REASSIGNED if reassign else HistoryEvent.ASSIGNED,
            old_values,
            {"driver": new_driver.display_name, "driver_id": new_driver.pk},
        )

    return _change_shipment(
        actor=dispatcher,
        shipment_number=shipment_number,
        expected_version=expected_version,
        token=token,
        request={"action": "reassign" if reassign else "assign", "driver": driver.pk},
        may_change=lambda shipment: True,
        apply=apply,
    )


def record_driver_action(*, driver, shipment_number, action, expected_version, token, note=""):
    """Save a driver's pickup, transit, delivery or delay report (FR12 to FR15)."""

    def is_assigned_to_driver(shipment):
        return (
            driver.is_active
            and driver.is_driver
            and shipment.assignments.filter(driver=driver, ended_at__isnull=True).exists()
        )

    def apply(shipment):
        change = rules.plan_driver_action(shipment.status, action, note)
        shipment.status = change.new_status
        return Change(change.event_type, {"status": change.old_status}, {"status": change.new_status}, change.note)

    return _change_shipment(
        actor=driver,
        shipment_number=shipment_number,
        expected_version=expected_version,
        token=token,
        request={"action": action, "note": rules.normalize_note(note) if action == rules.DELAY else ""},
        may_change=is_assigned_to_driver,
        apply=apply,
    )
