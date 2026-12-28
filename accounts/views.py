"""The driver account pages, the start page for each role, and the health check."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe

from .forms import DriverAccountForm
from .models import User
from .permissions import dispatcher_required

PAGE_SIZE = 25


@login_required
def home(request):
    """Send each role to its start page."""
    if request.user.is_dispatcher:
        return redirect("dispatcher_shipments")
    return redirect("driver_shipments")


def healthz(request):
    """For the uptime check. Answers 200 only if the app can reach its database."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "database unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


@dispatcher_required
@require_safe
def driver_accounts(request):
    drivers = User.objects.filter(role=User.Role.DRIVER).order_by("-is_active", "display_name", "username")
    page = Paginator(drivers, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "accounts/driver_accounts.html", {"page": page})


@dispatcher_required
@require_http_methods(["GET", "POST"])
def new_driver(request):
    """FR2: create an active driver account."""
    form = DriverAccountForm(request.POST or None)
    if form.is_valid():
        try:
            with transaction.atomic():
                driver = form.save()
        except IntegrityError:
            # Someone took the username after the form checked it.
            form.add_error("username", "That username is already taken.")
        else:
            messages.success(request, f"{driver.display_name} can now sign in as {driver.username}.")
            return redirect("driver_accounts")
    return render(request, "accounts/new_driver.html", {"form": form}, status=400 if form.errors else 200)


@dispatcher_required
@require_http_methods(["GET", "POST"])
def deactivate_driver(request, pk):
    """FR3: ask first, then deactivate. Shipments, assignments and history stay as they are.

    Nothing else is needed to end the driver's session. Django loads the account
    on every request and treats an inactive one as signed out.
    """
    driver = get_object_or_404(User, pk=pk, role=User.Role.DRIVER)
    if request.method == "POST":
        driver.is_active = False
        driver.save(update_fields=["is_active"])
        messages.success(request, f"{driver.display_name} is deactivated and can't sign in.")
        return redirect("driver_accounts")
    return render(request, "accounts/deactivate_driver.html", {"driver": driver})
