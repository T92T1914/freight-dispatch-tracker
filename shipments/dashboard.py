"""What the dispatcher dashboard shows: matching shipments and totals across every page of them."""

from dataclasses import dataclass

from django.db.models import Count, Q

from . import rules
from .models import Shipment


@dataclass(frozen=True)
class Summary:
    total: int
    overdue: int
    by_status: list  # (label, count) in lifecycle order


def find_shipments(*, text="", driver=None, status="", first_day=None, last_day=None):
    """FR6 and FR19: every filter that is filled in has to match. Days are Central Time and inclusive."""
    shipments = Shipment.objects.all()
    if text:
        shipments = shipments.filter(Q(shipment_number__icontains=text) | Q(customer_label__icontains=text))
    if driver is not None:
        shipments = shipments.assigned_to(driver)
    if status:
        shipments = shipments.filter(status=status)
    if first_day is not None:
        shipments = shipments.filter(scheduled_delivery__date__gte=first_day)
    if last_day is not None:
        shipments = shipments.filter(scheduled_delivery__date__lte=last_day)
    return shipments


def summarize(shipments, now):
    """FR19 and FR20: totals for the whole filtered set, not only the page on screen."""
    late = Q(scheduled_delivery__lt=now) & ~Q(status=rules.DELIVERED)
    counts = shipments.aggregate(
        total=Count("pk"),
        overdue=Count("pk", filter=late),
        **{status: Count("pk", filter=Q(status=status)) for status in rules.STATUS_ORDER},
    )
    return Summary(
        total=counts["total"],
        overdue=counts["overdue"],
        by_status=[(rules.status_label(status), counts[status]) for status in rules.STATUS_ORDER],
    )
