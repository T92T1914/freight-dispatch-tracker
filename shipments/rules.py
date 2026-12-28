"""Shipment status rules, kept as plain Python with no Django imports.

These functions decide whether a requested action is allowed and what it would
change. They never touch the database. The save service in services.py calls
them inside its transaction, after it has locked the row.
"""

from dataclasses import dataclass

PLANNED = "planned"
PICKED_UP = "picked_up"
IN_TRANSIT = "in_transit"
DELIVERED = "delivered"

STATUS_ORDER = (PLANNED, PICKED_UP, IN_TRANSIT, DELIVERED)
STATUS_LABELS = {
    PLANNED: "Planned",
    PICKED_UP: "Picked Up",
    IN_TRANSIT: "In Transit",
    DELIVERED: "Delivered",
}

PICKUP = "pickup"
TRANSIT = "transit"
DELIVER = "deliver"
DELAY = "delay"

# Each progress action has exactly one starting status and one result.
TRANSITIONS = {
    PICKUP: (PLANNED, PICKED_UP),
    TRANSIT: (PICKED_UP, IN_TRANSIT),
    DELIVER: (IN_TRANSIT, DELIVERED),
}
ACTION_LABELS = {
    PICKUP: "Record pickup",
    TRANSIT: "Record in transit",
    DELIVER: "Record delivery",
    DELAY: "Report a delay",
}
DRIVER_ACTIONS = (PICKUP, TRANSIT, DELIVER, DELAY)

NOTE_MAX_LENGTH = 500

EVENT_STATUS_CHANGE = "status_change"
EVENT_DELAY = "delay"


class RuleViolation(ValueError):
    """The requested action is not allowed from the shipment's current state."""


@dataclass(frozen=True)
class PlannedChange:
    event_type: str
    old_status: str
    new_status: str
    note: str


def status_label(status):
    return STATUS_LABELS.get(status, status)


def normalize_note(note):
    return (note or "").strip()


def plan_driver_action(status, action, note=""):
    """Return the change a driver action would make, or raise RuleViolation.

    A delay report keeps the lifecycle status as it is. A progress action moves
    the status one step forward and accepts no note.
    """
    if status not in STATUS_ORDER:
        raise RuleViolation(f"Unknown shipment status {status!r}.")
    if action == DELAY:
        text = normalize_note(note)
        if status == DELIVERED:
            raise RuleViolation("A delivered shipment can't take a delay report.")
        if not text:
            raise RuleViolation("Enter a delay note.")
        if chr(0) in text:
            raise RuleViolation("The note has a character that can't be saved. Remove it and try again.")
        if len(text) > NOTE_MAX_LENGTH:
            raise RuleViolation(f"Keep the delay note to {NOTE_MAX_LENGTH} characters or fewer.")
        return PlannedChange(EVENT_DELAY, status, status, text)
    if action not in TRANSITIONS:
        raise RuleViolation(f"Unknown action {action!r}.")
    required, result = TRANSITIONS[action]
    if status != required:
        raise RuleViolation(
            f"{ACTION_LABELS[action]} needs the status {status_label(required)}, "
            f"but this shipment is {status_label(status)}."
        )
    return PlannedChange(EVENT_STATUS_CHANGE, status, result, "")


def next_progress_action(status):
    """The one progress action allowed from this status, or None once delivered."""
    for action, (required, _result) in TRANSITIONS.items():
        if required == status:
            return action
    return None


def can_report_delay(status):
    return status in STATUS_ORDER and status != DELIVERED


def check_assignment(status, has_driver):
    """FR8: a first assignment needs a Planned shipment that nobody has."""
    if status != PLANNED or has_driver:
        raise RuleViolation("Only an unassigned Planned shipment can take a first assignment.")


def check_reassignment(status, has_driver):
    """FR9: any shipment that has a driver can move to another one until it is delivered."""
    if status == DELIVERED:
        raise RuleViolation("A delivered shipment can't be reassigned.")
    if not has_driver:
        raise RuleViolation("This shipment has no driver yet, so assign one first.")


def is_overdue(status, scheduled_delivery, now):
    """FR20: late means the delivery time has passed and the shipment isn't delivered."""
    return status != DELIVERED and scheduled_delivery < now
