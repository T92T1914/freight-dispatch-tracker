"""The top level addresses. Each app lists its own."""

from django.urls import include, path

from accounts.views import healthz, home

urlpatterns = [
    path("", home, name="home"),
    path("healthz", healthz, name="healthz"),
    path("accounts/", include("accounts.urls")),
    path("", include("shipments.urls")),
]
