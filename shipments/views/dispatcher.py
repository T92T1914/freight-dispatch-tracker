"""Dispatcher pages: the dashboard, and creating, correcting and assigning shipments."""

import uuid

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from accounts.permissions import dispatcher_required

from .. import dashboard, rules, services
from ..forms import (
    AssignmentForm,
    DashboardFilterForm,
    NewShipmentForm,
    NewSubmissionForm,
    ShipmentDetailsForm,
    SubmissionForm,
)
from .detail import render_detail, visible_shipment
from .saving import INCOMPLETE_FORM, attempt

PAGE_SIZE = 25


@dispatcher_required
@require_safe
def dispatcher_shipments(request):
    """FR6, FR19 and FR20: search, filters, totals, late shipments and how fresh the page is."""
    now = timezone.now()
    form = DashboardFilterForm(request.GET)
    if not form.is_valid():
        return render(request, "shipments/dashboard.html", {"form": form, "now": now}, status=400)

    shipments = dashboard.find_shipments(**form.cleaned_data)
    rows = shipments.with_latest_update().with_current_driver().order_by("scheduled_delivery", "shipment_number")
    page = Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))
    for shipment in page.object_list:
        shipment.overdue = rules.is_overdue(shipment.status, shipment.scheduled_delivery, now)
    context = {
        "form": form,
        "now": now,
        "page": page,
        "summary": dashboard.summarize(shipments, now),
        "filtered": any(form.cleaned_data.values()),
    }
    return render(request, "shipments/dashboard.html", context)


def _render_shipment_form(request, form, *, shipment=None, refusal=None):
    """Draw the create or correct form with whatever was typed still in it."""
    if form.is_bound:
        # Still the version the person was looking at, so a stale form stays stale until they reload.
        version = form.data.get("expected_version", "")
        status = refusal.status if refusal else 400
    else:
        version = shipment.record_version if shipment else ""
        status = 200
    context = {"form": form, "shipment": shipment, "refusal": refusal, "version": version, "token": uuid.uuid4()}
    return render(request, "shipments/shipment_form.html", context, status=status)


@dispatcher_required
@require_http_methods(["GET", "POST"])
def new_shipment(request):
    """FR5: create a Planned shipment with no driver."""
    if request.method == "GET":
        return _render_shipment_form(request, NewShipmentForm())
    form, submission = NewShipmentForm(request.POST), NewSubmissionForm(request.POST)
    if not submission.is_valid():
        return _render_shipment_form(request, form, refusal=INCOMPLETE_FORM)
    if not form.is_valid():
        return _render_shipment_form(request, form)
    result, refusal = attempt(
        lambda: services.create_shipment(request.user, **submission.cleaned_data, **form.details())
    )
    if refusal and refusal.field:
        form.add_error(refusal.field, refusal.message)
        return _render_shipment_form(request, form)
    if refusal:
        return _render_shipment_form(request, form, refusal=refusal)
    number = result.shipment.shipment_number
    messages.success(request, f"{number} was already saved." if result.replayed else f"{number} created.")
    return redirect("shipment_detail", number=number)


@dispatcher_required
@require_http_methods(["GET", "POST"])
def correct_shipment(request, number):
    """FR7: correct the customer, locations or times."""
    shipment = visible_shipment(request.user, number)
    if request.method == "GET":
        initial = {name: getattr(shipment, name) for name in services.DETAIL_FIELDS}
        return _render_shipment_form(request, ShipmentDetailsForm(initial=initial), shipment=shipment)
    form, submission = ShipmentDetailsForm(request.POST), SubmissionForm(request.POST)
    if not submission.is_valid():
        return _render_shipment_form(request, form, shipment=shipment, refusal=INCOMPLETE_FORM)
    if not form.is_valid():
        return _render_shipment_form(request, form, shipment=shipment)
    result, refusal = attempt(
        lambda: services.correct_shipment(request.user, number, **submission.cleaned_data, **form.details())
    )
    if refusal:
        return _render_shipment_form(request, form, shipment=shipment, refusal=refusal)
    messages.success(request, "That correction was already saved." if result.replayed else "Correction saved.")
    return redirect("shipment_detail", number=result.shipment.shipment_number)


def _set_driver(request, number, save):
    shipment = visible_shipment(request.user, number)
    form, submission = AssignmentForm(request.POST), SubmissionForm(request.POST)
    if not submission.is_valid():
        return render_detail(request, shipment, refusal=INCOMPLETE_FORM)
    if not form.is_valid():
        return render_detail(request, shipment, assignment_form=form, status=400)
    driver = form.cleaned_data["driver"]
    result, refusal = attempt(lambda: save(request.user, number, driver, **submission.cleaned_data))
    if refusal:
        return render_detail(request, visible_shipment(request.user, number), refusal=refusal)
    text = f"{result.shipment.shipment_number} is assigned to {driver.display_name}."
    messages.success(request, f"That was already saved. {text}" if result.replayed else text)
    return redirect("shipment_detail", number=result.shipment.shipment_number)


@dispatcher_required
@require_POST
def assign_shipment(request, number):
    """FR8: the first driver for a Planned shipment."""
    return _set_driver(request, number, services.assign_shipment)


@dispatcher_required
@require_POST
def reassign_shipment(request, number):
    """FR9: move an undelivered shipment to another driver."""
    return _set_driver(request, number, services.reassign_shipment)
