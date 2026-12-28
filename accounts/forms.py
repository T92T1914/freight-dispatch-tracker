"""What the driver account form accepts, and the driver picker used on the shipment pages."""

from django import forms
from django.contrib.auth.forms import BaseUserCreationForm, UsernameField

from .models import User


class LowercaseUsernameField(UsernameField):
    """Trims and lowercases before the username rules run, so Drew_Driver becomes drew_driver."""

    def to_python(self, value):
        return User.normalize_username(super().to_python(value))


class DriverAccountForm(BaseUserCreationForm):
    """FR2: a dispatcher creates an active driver. There is no public sign up."""

    class Meta:
        model = User
        fields = ("username", "display_name")
        field_classes = {"username": LowercaseUsernameField}
        help_texts = {
            "username": "3 to 30 letters, digits or underscores. Capital letters are saved as lowercase.",
            "display_name": "The name dispatchers see. Up to 80 characters.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.role = User.Role.DRIVER
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control tap"


class DriverChoiceField(forms.ModelChoiceField):
    """A list of drivers. Two people can share a display name, so the username is shown too."""

    def label_from_instance(self, driver):
        label = f"{driver.display_name} ({driver.username})"
        return label if driver.is_active else f"{label}, inactive"
