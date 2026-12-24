"""Strict Pydantic v2 schemas for restaurant operations, delivery, and live tracking APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.commerce.schemas import CartView, OrderItemView, OrderView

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
TrackingStageKey = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "READY_FOR_PICKUP",
    "PARTNER_ASSIGNED",
    "PICKED_UP",
    "IN_TRANSIT",
    "DELIVERED",
    "REJECTED",
    "CANCELLED",
]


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
    location_source: Literal["simulated", "operator_reported"] = "simulated"
    location_accuracy_meters: float | None = None
    location_updated_at: datetime | None = None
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
    progress_percent: int = 0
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
    progress_percent: int = 0
    remaining_distance_km: Decimal | None = None
    eta_min_minutes: int | None = None
    eta_max_minutes: int | None = None
    eta_label: str | None = None
    estimated_delivery_time: datetime | None = None
    assigned_at: datetime | None = None
    picked_up_at: datetime | None = None
    in_transit_at: datetime | None = None
    delivered_at: datetime | None = None
    is_demo: bool = True
    note: str


class TrackingTimelineStep(BaseModel):
    key: TrackingStageKey
    label: str
    state: Literal["completed", "current", "pending", "terminal"]
    timestamp: datetime | None = None


class OrderTrackingSnapshot(BaseModel):
    """Authoritative customer-safe tracking snapshot (used by REST & SSE stream)."""

    order_id: uuid.UUID
    restaurant_id: str
    restaurant_name: str
    order_status: str
    payment_status: str | None = None
    is_paid: bool = False
    refund_id: uuid.UUID | None = None
    refund_status: Literal["PENDING", "PROCESSING", "COMPLETED", "FAILED"] | None = None
    refund_amount: Decimal | None = None
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal
    currency: str = "INR"
    created_at: datetime
    updated_at: datetime
    cancellation_reason: str | None = None
    rejection_reason: str | None = None
    items: list[OrderItemView]
    delivery_id: uuid.UUID | None = None
    delivery_status: DeliveryStatusType | None = None
    partner_name: str | None = None
    partner_vehicle: PartnerVehicleType | None = None
    pickup_latitude: float
    pickup_longitude: float
    destination_latitude: float
    destination_longitude: float
    destination_address: str | None = None
    destination_is_approximate: bool = False
    simulated_latitude: float | None = None
    simulated_longitude: float | None = None
    route_waypoints: list[list[float]] = Field(default_factory=list)
    progress_percent: int = 0
    remaining_distance_km: Decimal | None = None
    eta_min_minutes: int | None = None
    eta_max_minutes: int | None = None
    eta_label: str
    estimated_delivery_time: datetime | None = None
    timeline: list[TrackingTimelineStep]
    timeline_is_legacy: bool = False
    is_demo: bool = True
    is_live_gps: bool = False
    location_source: Literal["simulated", "operator_reported"] = "simulated"
    location_stale: bool = False
    location_accuracy_meters: float | None = None
    location_updated_at: datetime | None = None
    tracking_mode_label: str = "SIMULATED DEMO TRACKING"
    simulation_disclosure: str = "Simulated demo delivery coordinates — not live GPS tracking."


class SkippedReorderItem(BaseModel):
    dish_id: str | None = None
    dish_name: str
    reason: str


class ReorderResult(BaseModel):
    cart: CartView
    added_count: int
    skipped_items: list[SkippedReorderItem] = Field(default_factory=list)


class RejectOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=2, max_length=300)


class AssignDeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    partner_id: str | None = Field(default=None, min_length=1, max_length=20)


class DeliveryLocationUpdateRequest(BaseModel):
    """Authenticated delivery operator location update (supports real device GPS or simulator)."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    accuracy_meters: float | None = Field(default=None, ge=0.0, le=100000.0)
    source: Literal["gps", "operator_reported", "simulated"] = "operator_reported"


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
    total_partners: int = 0
    total_deliveries: int = 0
    limit: int = 50
    offset: int = 0
    has_more: bool = False
    is_demo: bool = True
