from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.shortcuts import redirect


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
