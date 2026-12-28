"""Driver pages: my shipments, and the updates a driver records on one of them."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST, require_safe

from accounts.permissions import driver_required

from .. import rules, services
from ..forms import SubmissionForm
from ..models import Shipment
from .detail import render_detail, visible_shipment
from .saving import INCOMPLETE_FORM, Refusal, attempt

PAGE_SIZE = 25


@driver_required
@require_safe
def driver_shipments(request):
    """FR10: a driver sees only the shipments currently assigned to them."""
    shipments = Shipment.objects.assigned_to(request.user).with_latest_update()
    page = Paginator(shipments.order_by("scheduled_delivery", "shipment_number"), PAGE_SIZE)
    return render(request, "shipments/driver_list.html", {"page": page.get_page(request.GET.get("page"))})


@driver_required
@require_POST
def record_update(request, number):
    """FR12 to FR15 with the conflict and retry handling of FR17 and FR18."""
    action = request.POST.get("action", "")
    note = request.POST.get("note", "")
    submission = SubmissionForm(request.POST)
    if not submission.is_valid():
        return render_detail(request, visible_shipment(request.user, number), refusal=INCOMPLETE_FORM, note=note)
    if action not in rules.DRIVER_ACTIONS:
        refusal = Refusal(400, "Choose one of the listed actions.")
        return render_detail(request, visible_shipment(request.user, number), refusal=refusal, note=note)

    result, refusal = attempt(
        lambda: services.record_driver_action(
            driver=request.user, shipment_number=number, action=action, note=note, **submission.cleaned_data
        )
    )
    if refusal:
        # Keep what the driver typed so a delay note doesn't have to be written twice.
        return render_detail(request, visible_shipment(request.user, number), refusal=refusal, note=note)

    if result.replayed:
        messages.info(request, "That update was already saved. Showing the saved result.")
    elif result.event.event_type == rules.EVENT_DELAY:
        messages.success(request, "Delay report saved.")
    else:
        messages.success(request, f"Saved. Status is now {rules.status_label(result.shipment.status)}.")
    return redirect("shipment_detail", number=result.shipment.shipment_number)
