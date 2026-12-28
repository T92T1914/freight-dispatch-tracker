"""What each shipment form accepts, with one message for each field that is wrong."""

from datetime import datetime

from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import DriverChoiceField
from accounts.models import User

from . import central_time
from .models import Shipment

DRIVERS = User.objects.filter(role=User.Role.DRIVER).order_by("display_name", "username")


class NewSubmissionForm(forms.Form):
    """The hidden token every save form carries, so a retry can be recognized (FR18)."""

    token = forms.UUIDField()


class SubmissionForm(NewSubmissionForm):
    """Adds the version the page was showing, so a stale form can be caught (FR17)."""

    expected_version = forms.IntegerField(min_value=1)


class WallClockField(forms.DateTimeField):
    """A typed date and time with no offset. ShipmentDetailsForm turns it into an instant."""

    FORMAT = "%Y-%m-%dT%H:%M"
    widget = forms.DateTimeInput(format=FORMAT, attrs={"type": "datetime-local", "class": "form-control tap"})

    def to_python(self, value):
        if value in self.empty_values:
            return None
        try:
            return datetime.strptime(value.strip(), self.FORMAT)
        except ValueError:
            raise ValidationError(self.error_messages["invalid"], code="invalid") from None


class ShipmentDetailsForm(forms.ModelForm):
    """The five fields a dispatcher can correct (FR7). The limits come from the model."""

    TIMES = ("scheduled_pickup", "scheduled_delivery")
    ZONES = [("", "Choose one"), ("CDT", "CDT (UTC-5), the first time"), ("CST", "CST (UTC-6), the second time")]

    scheduled_pickup = WallClockField(label="Pickup time", help_text="Central Time.")
    scheduled_delivery = WallClockField(label="Delivery time", help_text="Central Time. At or after pickup.")

    class Meta:
        model = Shipment
        fields = ("customer_label", "pickup_location", "delivery_location", "scheduled_pickup", "scheduled_delivery")
        labels = {"customer_label": "Customer"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.repeated_times = set()
        for name in self.TIMES:
            instant = self.initial.get(name)
            zone_name = central_time.zone_name_if_ambiguous(instant) if instant else ""
            self.fields[f"{name}_zone"] = forms.ChoiceField(
                label=f"Which {self.fields[name].label.lower()}?",
                choices=self.ZONES,
                required=False,
                initial=zone_name,
                help_text="The clocks go back that night, so this time happens twice.",
                widget=forms.Select(attrs={"class": "form-select tap"}),
            )
            if zone_name:
                self.repeated_times.add(name)
        for name in ("shipment_number", "customer_label", "pickup_location", "delivery_location"):
            if name in self.fields:
                self.fields[name].widget.attrs["class"] = "form-control tap"

    def clean(self):
        cleaned = super().clean()
        for name in self.TIMES:
            wall_clock = cleaned.get(name)
            if wall_clock is None:
                continue
            try:
                cleaned[name] = central_time.to_utc(wall_clock, cleaned.get(f"{name}_zone", ""))
            except central_time.NonexistentTime:
                self.add_error(name, "That time doesn't exist. The clocks skip from 2:00 to 3:00 AM that night.")
            except central_time.AmbiguousTime:
                self.repeated_times.add(name)
                self.add_error(name, "That time happens twice that night. Choose which one you mean below.")
            except OverflowError:
                self.add_error(name, "Enter a valid date and time.")
        return cleaned

    def rows(self):
        """The fields to draw. The CDT or CST choice only appears for a time that happens twice."""
        for name in self._meta.fields:
            yield self[name]
            if name in self.repeated_times:
                yield self[f"{name}_zone"]

    def details(self):
        """The cleaned values under the names the save service expects."""
        return {name: self.cleaned_data[name] for name in self._meta.fields}


class ShipmentNumberField(forms.CharField):
    """Trims and uppercases before the shipment number rules run, so load-001 becomes LOAD-001."""

    def to_python(self, value):
        return Shipment.normalize_number(super().to_python(value))


class NewShipmentForm(ShipmentDetailsForm):
    """FR5: the details plus the shipment number, which never changes afterward."""

    class Meta(ShipmentDetailsForm.Meta):
        fields = ("shipment_number", *ShipmentDetailsForm.Meta.fields)
        field_classes = {"shipment_number": ShipmentNumberField}
        help_texts = {"shipment_number": "Up to 30 letters, digits or hyphens. It can't be changed later."}

    def validate_unique(self):
        """Left to the save service, which first has to rule out a retry of this same form."""


class AssignmentForm(forms.Form):
    """FR8 and FR9: pick an active driver. Pass current_driver to leave them off the list."""

    driver = DriverChoiceField(
        queryset=DRIVERS.filter(is_active=True),
        empty_label="Choose a driver",
        error_messages={"invalid_choice": "Choose an active driver from the list."},
        widget=forms.Select(attrs={"class": "form-select tap"}),
    )

    def __init__(self, *args, current_driver=None, **kwargs):
        super().__init__(*args, **kwargs)
        if current_driver is not None:
            self.fields["driver"].queryset = self.fields["driver"].queryset.exclude(pk=current_driver.pk)


class DashboardFilterForm(forms.Form):
    """FR6 and FR19. Every filter is optional, and they combine."""

    text = forms.CharField(
        label="Number or customer",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control tap", "type": "search"}),
    )
    driver = DriverChoiceField(
        queryset=DRIVERS,
        required=False,
        empty_label="Any driver",
        widget=forms.Select(attrs={"class": "form-select tap"}),
    )
    status = forms.ChoiceField(
        choices=[("", "Any status"), *Shipment.STATUS_CHOICES],
        required=False,
        widget=forms.Select(attrs={"class": "form-select tap"}),
    )
    first_day = forms.DateField(
        label="Deliver from",
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-control tap"}),
    )
    last_day = forms.DateField(
        label="Deliver through",
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-control tap"}),
    )

    def clean(self):
        cleaned = super().clean()
        first_day, last_day = cleaned.get("first_day"), cleaned.get("last_day")
        if first_day and last_day and first_day > last_day:
            self.add_error("last_day", "The last day can't be before the first day.")
        return cleaned
