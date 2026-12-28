"""Addresses for the dispatcher's and the driver's pages, and what counts as a shipment number in one."""

from django.urls import path, register_converter

from .views import detail, dispatcher, driver


class ShipmentNumberConverter:
    """Only the characters a shipment number can have. Anything else is a 404 before it reaches the database."""

    regex = "[A-Za-z0-9-]{1,30}"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(ShipmentNumberConverter, "shipment_number")

urlpatterns = [
    path("driver/shipments/", driver.driver_shipments, name="driver_shipments"),
    path("shipments/", dispatcher.dispatcher_shipments, name="dispatcher_shipments"),
    # Not under shipments/, because NEW is a valid shipment number and has a page of its own.
    path("new-shipment/", dispatcher.new_shipment, name="new_shipment"),
    path("shipments/<shipment_number:number>/", detail.shipment_detail, name="shipment_detail"),
    path("shipments/<shipment_number:number>/update/", driver.record_update, name="record_update"),
    path("shipments/<shipment_number:number>/correct/", dispatcher.correct_shipment, name="correct_shipment"),
    path("shipments/<shipment_number:number>/assign/", dispatcher.assign_shipment, name="assign_shipment"),
    path("shipments/<shipment_number:number>/reassign/", dispatcher.reassign_shipment, name="reassign_shipment"),
]
