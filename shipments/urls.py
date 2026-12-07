from django.urls import path

from . import views

urlpatterns = [
    path("driver/shipments/", views.driver_shipments, name="driver_shipments"),
    path("shipments/", views.dispatcher_shipments, name="dispatcher_shipments"),
    path("shipments/<str:number>/", views.shipment_detail, name="shipment_detail"),
    path("shipments/<str:number>/update/", views.record_update, name="record_update"),
]
