from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


@login_required
def home(request):
    """Send each role to its start page."""
    if request.user.is_dispatcher:
        return redirect("dispatcher_shipments")
    return redirect("driver_shipments")
