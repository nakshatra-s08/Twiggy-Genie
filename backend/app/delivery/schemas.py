"""Strict Pydantic v2 schemas for restaurant operations and delivery APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.commerce.schemas import OrderView

PartnerStatusType = Literal["AVAILABLE", "ASSIGNED", "ON_DELIVERY", "OFFLINE"]
PartnerVehicleType = Literal["bicycle", "scooter", "ev_bike", "motorcycle"]
DeliveryStatusType = Literal[
    "PENDING_ASSIGNMENT",
    "ASSIGNED",
    "PICKED_UP",
    "IN_TRANSIT",
    "DELIVERED",
    "CANCELLED",
]
RestaurantOrderCategory = Literal["new", "preparing", "ready", "completed", "rejected"]


class DeliveryPartnerView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    phone: str
    vehicle_type: PartnerVehicleType
    city: str
    status: PartnerStatusType
    current_latitude: float
    current_longitude: float
    is_demo: bool = True
    updated_at: datetime


class DeliveryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    order_status: str | None = None
    delivery_city: str | None = None
    delivery_address: str | None = None
    delivery_partner_id: str | None = None
    partner: DeliveryPartnerView | None = None
    status: DeliveryStatusType
    pickup_latitude: float
    pickup_longitude: float
    destination_latitude: float
    destination_longitude: float
    distance_km: Decimal | None = None
    estimated_delivery_time: datetime | None = None
    assigned_at: datetime | None = None
    picked_up_at: datetime | None = None
    in_transit_at: datetime | None = None
    delivered_at: datetime | None = None
    is_demo: bool = True
    created_at: datetime
    updated_at: datetime


class DeliveryTrackingView(BaseModel):
    delivery_id: uuid.UUID
    order_id: uuid.UUID
    order_status: str
    delivery_status: DeliveryStatusType
    partner_name: str | None = None
    partner_phone: str | None = None
    partner_vehicle: PartnerVehicleType | None = None
    simulated_latitude: float | None = None
    simulated_longitude: float | None = None
    pickup_latitude: float
    pickup_longitude: float
    destination_latitude: float
    destination_longitude: float
    estimated_delivery_time: datetime | None = None
    assigned_at: datetime | None = None
    picked_up_at: datetime | None = None
    in_transit_at: datetime | None = None
    delivered_at: datetime | None = None
    is_demo: bool = True
    note: str


class RejectOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=2, max_length=300)


class AssignDeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_id: str | None = Field(default=None, min_length=1, max_length=20)


class RestaurantReadyResponse(BaseModel):
    order: OrderView
    delivery: DeliveryView
    assignment_pending: bool
    message: str


class DeliveryDashboardResponse(BaseModel):
    partners: list[DeliveryPartnerView]
    deliveries: list[DeliveryView]
    pending_assignments: list[DeliveryView]
    active_deliveries: list[DeliveryView]
    completed_deliveries: list[DeliveryView]
    is_demo: bool = True
