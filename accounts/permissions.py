"""Role checks for every page. The server applies them on each request (FR4)."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import User


def _role_required(role):
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.user.role != role:
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


dispatcher_required = _role_required(User.Role.DISPATCHER)
driver_required = _role_required(User.Role.DRIVER)
