"""One shipment's page. Both roles open it, and each gets the forms they may use."""

import uuid

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_safe

from .. import rules
from ..forms import AssignmentForm
from ..models import Shipment


def visible_shipment(user, number):
    """Return the shipment if this user may see it. Anyone else gets a 404, which reveals nothing."""
    shipment = get_object_or_404(Shipment, shipment_number=Shipment.normalize_number(number))
    if user.is_dispatcher:
        return shipment
    current = shipment.current_assignment()
    if user.is_driver and current is not None and current.driver_id == user.pk:
        return shipment
    raise Http404


def _driver_forms(shipment, note):
    next_action = rules.next_progress_action(shipment.status)
    return {
        "can_update": True,
        "next_action": next_action,
        "next_action_label": rules.ACTION_LABELS.get(next_action),
        "can_report_delay": rules.can_report_delay(shipment.status),
        # Each form gets its own token, so a retry of one can't be mistaken for the other.
        "progress_token": uuid.uuid4(),
        "delay_token": uuid.uuid4(),
        "note_max": rules.NOTE_MAX_LENGTH,
        "note": note,
    }


def _dispatcher_forms(shipment, current, assignment_form):
    if current is None and shipment.status == rules.PLANNED:
        assign_url = "assign_shipment"
    elif current is not None and shipment.status != rules.DELIVERED:
        assign_url = "reassign_shipment"
    else:
        assign_url = None
    current_driver = current.driver if current else None
    return {
        "assign_url": assign_url,
        "assignment_form": assignment_form or AssignmentForm(current_driver=current_driver),
        "assign_token": uuid.uuid4(),
    }


def render_detail(request, shipment, *, refusal=None, note="", assignment_form=None, status=200):
    """Draw the page. After a refused save it also says why, using the refusal's own HTTP status."""
    current = shipment.current_assignment()
    context = {
        "shipment": shipment,
        "status_label": rules.status_label(shipment.status),
        "overdue": rules.is_overdue(shipment.status, shipment.scheduled_delivery, timezone.now()),
        "current": current,
        "history": shipment.history.select_related("actor").order_by("id"),
        "refusal": refusal,
    }
    if request.user.is_dispatcher:
        context.update(_dispatcher_forms(shipment, current, assignment_form))
    else:
        context.update(_driver_forms(shipment, note))
    return render(request, "shipments/detail.html", context, status=refusal.status if refusal else status)


@login_required
@require_safe
def shipment_detail(request, number):
    """FR11 and FR16: shipment fields, current driver and the full history."""
    return render_detail(request, visible_shipment(request.user, number))
