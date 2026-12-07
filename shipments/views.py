import logging
import uuid
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import Max, Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import rules, services
from .models import Assignment, Shipment

PAGE_SIZE = 25
logger = logging.getLogger(__name__)


def driver_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_driver:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper


def dispatcher_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_dispatcher:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper


def _with_latest_update(queryset):
    return queryset.annotate(latest_update=Max("history__occurred_at"))


@login_required
@driver_required
def driver_shipments(request):
    """FR10: a driver sees only the shipments currently assigned to them."""
    shipments = _with_latest_update(
        Shipment.objects.filter(assignments__driver=request.user, assignments__ended_at__isnull=True)
    ).order_by("scheduled_delivery", "shipment_number")
    page = Paginator(shipments, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "shipments/driver_list.html", {"page": page})


@login_required
@dispatcher_required
def dispatcher_shipments(request):
    """A read-only list of every shipment. Search and editing come in a later milestone."""
    open_assignments = Prefetch(
        "assignments",
        queryset=Assignment.objects.filter(ended_at__isnull=True).select_related("driver"),
        to_attr="open_assignments",
    )
    shipments = (
        _with_latest_update(Shipment.objects.all())
        .prefetch_related(open_assignments)
        .order_by("scheduled_delivery", "shipment_number")
    )
    page = Paginator(shipments, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "shipments/dispatcher_list.html", {"page": page})


def _visible_shipment(user, number):
    """Return the shipment if this user may see it. Anyone else gets a 404, which reveals nothing."""
    shipment = get_object_or_404(Shipment, shipment_number=Shipment.normalize_number(number))
    if user.is_dispatcher:
        return shipment
    current = shipment.current_assignment()
    if user.is_driver and current is not None and current.driver_id == user.pk:
        return shipment
    raise Http404


def _render_detail(request, shipment, *, status=200, error=None, conflict=False, note=""):
    current = shipment.current_assignment()
    can_update = request.user.is_driver and current is not None and current.driver_id == request.user.pk
    next_action = rules.next_progress_action(shipment.status) if can_update else None
    context = {
        "shipment": shipment,
        "status_label": rules.status_label(shipment.status),
        "current": current,
        "history": shipment.history.select_related("actor").order_by("id"),
        "can_update": can_update,
        "next_action": next_action,
        "next_action_label": rules.ACTION_LABELS.get(next_action),
        "can_report_delay": can_update and rules.can_report_delay(shipment.status),
        # Each form gets its own token, so a retry of one can't be mistaken for the other.
        "progress_token": uuid.uuid4(),
        "delay_token": uuid.uuid4(),
        "note_max": rules.NOTE_MAX_LENGTH,
        "note": note,
        "error": error,
        "conflict": conflict,
    }
    return render(request, "shipments/detail.html", context, status=status)


@login_required
def shipment_detail(request, number):
    """FR11 and FR16: shipment fields, current driver and the full history."""
    return _render_detail(request, _visible_shipment(request.user, number))


@login_required
@driver_required
@require_POST
def record_update(request, number):
    """FR12 to FR15 with the conflict and retry handling of FR17 and FR18."""
    action = request.POST.get("action", "")
    note = request.POST.get("note", "")
    try:
        expected_version = int(request.POST.get("expected_version", ""))
        token = uuid.UUID(request.POST.get("token", ""))
    except ValueError:
        shipment = _visible_shipment(request.user, number)
        return _render_detail(request, shipment, status=400, error="The form was incomplete. Reload and try again.")
    if action not in rules.DRIVER_ACTIONS:
        shipment = _visible_shipment(request.user, number)
        return _render_detail(request, shipment, status=400, error="Choose one of the listed actions.")

    try:
        result = services.record_driver_action(
            driver=request.user,
            shipment_number=number,
            action=action,
            expected_version=expected_version,
            token=token,
            note=note,
        )
    except services.AccessDenied:
        raise Http404
    except services.VersionConflict as exc:
        shipment = _visible_shipment(request.user, number)
        # Keep what the driver typed so a delay note doesn't have to be written twice.
        return _render_detail(request, shipment, status=409, error=str(exc), conflict=True, note=note)
    except (services.TokenReused, services.RuleRejected) as exc:
        shipment = _visible_shipment(request.user, number)
        return _render_detail(request, shipment, status=400, error=str(exc), note=note)
    except DatabaseError:
        # The transaction rolled back, so nothing was saved. Say so plainly (FR18).
        logger.exception("Driver update failed for shipment %s", number)
        shipment = _visible_shipment(request.user, number)
        error = "The update wasn't saved because of a database problem. Nothing changed, so it's safe to try again."
        return _render_detail(request, shipment, status=503, error=error, note=note)

    if result.replayed:
        messages.info(request, "That update was already saved. Showing the saved result.")
    elif result.event.event_type == rules.EVENT_DELAY:
        messages.success(request, "Delay report saved.")
    else:
        messages.success(request, f"Saved. Status is now {rules.status_label(result.shipment.status)}.")
    return redirect("shipment_detail", number=result.shipment.shipment_number)
