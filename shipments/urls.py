from django.urls import path, register_converter

from . import views


class ShipmentNumberConverter:
    """Only the characters a shipment number can have. Anything else is a 404 before it reaches the database."""

    regex = "[A-Za-z0-9-]{1,30}"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(ShipmentNumberConverter, "shipment_number")

urlpatterns = [
    path("driver/shipments/", views.driver_shipments, name="driver_shipments"),
    path("shipments/", views.dispatcher_shipments, name="dispatcher_shipments"),
    path("shipments/<shipment_number:number>/", views.shipment_detail, name="shipment_detail"),
    path("shipments/<shipment_number:number>/update/", views.record_update, name="record_update"),
]
