"""SQLAlchemy ORM models for delivery partners and order deliveries (Phase 7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Numeric,
    String,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base
from app.database.models import utc_now

PARTNER_STATUSES: tuple[str, ...] = (
    "AVAILABLE",
    "ASSIGNED",
    "ON_DELIVERY",
    "OFFLINE",
)

PARTNER_VEHICLES: tuple[str, ...] = (
    "bicycle",
    "scooter",
    "ev_bike",
    "motorcycle",
)

DELIVERY_STATUSES: tuple[str, ...] = (
    "PENDING_ASSIGNMENT",
    "ASSIGNED",
    "PICKED_UP",
    "IN_TRANSIT",
    "DELIVERED",
    "CANCELLED",
)

ACTIVE_DELIVERY_STATUSES: tuple[str, ...] = ("ASSIGNED", "PICKED_UP", "IN_TRANSIT")


class DeliveryPartner(Base):
    """Simulated demo delivery partner pool across the six supported cities."""

    __tablename__ = "delivery_partners"
    __table_args__ = (
        CheckConstraint(
            "status IN ('AVAILABLE', 'ASSIGNED', 'ON_DELIVERY', 'OFFLINE')",
            name="ck_delivery_partners_status",
        ),
        CheckConstraint(
            "vehicle_type IN ('bicycle', 'scooter', 'ev_bike', 'motorcycle')",
            name="ck_delivery_partners_vehicle_type",
        ),
        CheckConstraint(
            "current_latitude >= -90 AND current_latitude <= 90",
            name="ck_delivery_partners_latitude",
        ),
        CheckConstraint(
            "current_longitude >= -180 AND current_longitude <= 180",
            name="ck_delivery_partners_longitude",
        ),
        CheckConstraint(
            "location_source IN ('simulated', 'operator_reported')",
            name="ck_delivery_partners_location_source",
        ),
        CheckConstraint(
            "location_accuracy_meters IS NULL OR location_accuracy_meters >= 0",
            name="ck_delivery_partners_location_accuracy",
        ),
        Index("ix_delivery_partners_city_status", "city", "status"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str] = mapped_column(String(32), nullable=False)
    vehicle_type: Mapped[str] = mapped_column(String(24), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="AVAILABLE", index=True
    )
    current_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    current_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    location_source: Mapped[str] = mapped_column(String(16), nullable=False, default="simulated")
    location_accuracy_meters: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class Delivery(Base):
    """Per-order delivery record with unique order constraint and active-partner exclusivity."""

    __tablename__ = "deliveries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_ASSIGNMENT', 'ASSIGNED', 'PICKED_UP', "
            "'IN_TRANSIT', 'DELIVERED', 'CANCELLED')",
            name="ck_deliveries_status",
        ),
        CheckConstraint(
            "status = 'PENDING_ASSIGNMENT' OR status = 'CANCELLED' OR delivery_partner_id IS NOT NULL",
            name="ck_deliveries_assigned_has_partner",
        ),
        # DB-level concurrency guarantee: one active delivery per partner.
        Index(
            "uq_deliveries_one_active_per_partner",
            "delivery_partner_id",
            unique=True,
            postgresql_where=text(
                "delivery_partner_id IS NOT NULL AND status IN ('ASSIGNED', 'PICKED_UP', 'IN_TRANSIT')"
            ),
            sqlite_where=text(
                "delivery_partner_id IS NOT NULL AND status IN ('ASSIGNED', 'PICKED_UP', 'IN_TRANSIT')"
            ),
        ),
        Index("ix_deliveries_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        unique=True,
        index=True,
        nullable=False,
    )
    delivery_partner_id: Mapped[str | None] = mapped_column(
        String(20),
        ForeignKey("delivery_partners.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING_ASSIGNMENT", index=True
    )
    pickup_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    pickup_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    destination_latitude: Mapped[float] = mapped_column(Float, nullable=False)
    destination_longitude: Mapped[float] = mapped_column(Float, nullable=False)
    distance_km: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    estimated_delivery_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    in_transit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    partner: Mapped[DeliveryPartner | None] = relationship("DeliveryPartner")
