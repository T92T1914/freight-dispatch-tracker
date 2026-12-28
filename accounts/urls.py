"""Addresses under /accounts/. Sign in and sign out are Django's own views."""

from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("drivers/", views.driver_accounts, name="driver_accounts"),
    path("drivers/new/", views.new_driver, name="new_driver"),
    path("drivers/<int:pk>/deactivate/", views.deactivate_driver, name="deactivate_driver"),
]
