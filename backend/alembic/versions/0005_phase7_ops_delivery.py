"""Phase 7 schema: user roles, order rejection/ready states, delivery_partners, and deliveries.

Revision ID: 0005_phase7_ops_delivery
Revises: 0004_phase6_payments
Create Date: 2026-12-24
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_phase7_ops_delivery"
down_revision: Union[str, Sequence[str], None] = "0004_phase6_payments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Users: role & optional restaurant_id for seeded demo operators
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("role", sa.String(length=24), nullable=False, server_default="customer")
        )
        batch_op.add_column(sa.Column("restaurant_id", sa.String(length=10), nullable=True))
        batch_op.create_foreign_key(
            "fk_users_restaurant_id",
            "restaurants",
            ["restaurant_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_check_constraint(
            "ck_users_role",
            "role IN ('customer', 'restaurant_operator', 'delivery_operator')",
        )
        batch_op.create_check_constraint(
            "ck_users_operator_restaurant",
            "role != 'restaurant_operator' OR restaurant_id IS NOT NULL",
        )
        batch_op.create_index("ix_users_restaurant_id", ["restaurant_id"], unique=False)

    # 2. Orders: expand allowed statuses & add rejection metadata
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("ck_orders_status", type_="check")
        batch_op.create_check_constraint(
            "ck_orders_status",
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'READY_FOR_PICKUP', "
            "'OUT_FOR_DELIVERY', 'DELIVERED', 'REJECTED', 'CANCELLED')",
        )
        batch_op.add_column(sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("rejection_reason", sa.Text(), nullable=True))

    # 3. Simulated demo delivery partners
    op.create_table(
        "delivery_partners",
        sa.Column("id", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("phone", sa.String(length=32), nullable=False),
        sa.Column("vehicle_type", sa.String(length=24), nullable=False),
        sa.Column("city", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("current_latitude", sa.Float(), nullable=False),
        sa.Column("current_longitude", sa.Float(), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('AVAILABLE', 'ASSIGNED', 'ON_DELIVERY', 'OFFLINE')",
            name="ck_delivery_partners_status",
        ),
        sa.CheckConstraint(
            "vehicle_type IN ('bicycle', 'scooter', 'ev_bike', 'motorcycle')",
            name="ck_delivery_partners_vehicle_type",
        ),
        sa.CheckConstraint(
            "current_latitude >= -90 AND current_latitude <= 90",
            name="ck_delivery_partners_latitude",
        ),
        sa.CheckConstraint(
            "current_longitude >= -180 AND current_longitude <= 180",
            name="ck_delivery_partners_longitude",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_delivery_partners_city", "delivery_partners", ["city"], unique=False)
    op.create_index("ix_delivery_partners_status", "delivery_partners", ["status"], unique=False)
    op.create_index(
        "ix_delivery_partners_city_status",
        "delivery_partners",
        ["city", "status"],
        unique=False,
    )

    # 4. Deliveries
    op.create_table(
        "deliveries",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("delivery_partner_id", sa.String(length=20), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("pickup_latitude", sa.Float(), nullable=False),
        sa.Column("pickup_longitude", sa.Float(), nullable=False),
        sa.Column("destination_latitude", sa.Float(), nullable=False),
        sa.Column("destination_longitude", sa.Float(), nullable=False),
        sa.Column("distance_km", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("estimated_delivery_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("picked_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("in_transit_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING_ASSIGNMENT', 'ASSIGNED', 'PICKED_UP', "
            "'IN_TRANSIT', 'DELIVERED', 'CANCELLED')",
            name="ck_deliveries_status",
        ),
        sa.CheckConstraint(
            "status = 'PENDING_ASSIGNMENT' OR status = 'CANCELLED' OR delivery_partner_id IS NOT NULL",
            name="ck_deliveries_assigned_has_partner",
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["delivery_partner_id"], ["delivery_partners.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_deliveries_order_id", "deliveries", ["order_id"], unique=True)
    op.create_index(
        "ix_deliveries_delivery_partner_id", "deliveries", ["delivery_partner_id"], unique=False
    )
    op.create_index("ix_deliveries_status", "deliveries", ["status"], unique=False)
    op.create_index(
        "ix_deliveries_status_created", "deliveries", ["status", "created_at"], unique=False
    )
    op.create_index(
        "uq_deliveries_one_active_per_partner",
        "deliveries",
        ["delivery_partner_id"],
        unique=True,
        postgresql_where=sa.text(
            "delivery_partner_id IS NOT NULL AND status IN ('ASSIGNED', 'PICKED_UP', 'IN_TRANSIT')"
        ),
        sqlite_where=sa.text(
            "delivery_partner_id IS NOT NULL AND status IN ('ASSIGNED', 'PICKED_UP', 'IN_TRANSIT')"
        ),
    )


def downgrade() -> None:
    # M2 safety guard: never silently corrupt or fail cryptically when Phase 7 order
    # statuses exist that are disallowed by the Phase 6 ck_orders_status constraint.
    bind = op.get_bind()
    ready_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM orders WHERE status = 'READY_FOR_PICKUP'")
    ).scalar_one()
    rejected_count = bind.execute(
        sa.text("SELECT COUNT(*) FROM orders WHERE status = 'REJECTED'")
    ).scalar_one()
    if ready_count or rejected_count:
        raise RuntimeError(
            "Cannot downgrade 0005_phase7_ops_delivery: incompatible orders exist "
            f"(READY_FOR_PICKUP={ready_count}, REJECTED={rejected_count}). "
            "Restore a backup or explicitly transition/archive those rows before downgrading "
            "(for example, map READY_FOR_PICKUP to PREPARING and archive REJECTED orders)."
        )

    op.drop_index("uq_deliveries_one_active_per_partner", table_name="deliveries")
    op.drop_index("ix_deliveries_status_created", table_name="deliveries")
    op.drop_index("ix_deliveries_status", table_name="deliveries")
    op.drop_index("ix_deliveries_delivery_partner_id", table_name="deliveries")
    op.drop_index("ix_deliveries_order_id", table_name="deliveries")
    op.drop_table("deliveries")

    op.drop_index("ix_delivery_partners_city_status", table_name="delivery_partners")
    op.drop_index("ix_delivery_partners_status", table_name="delivery_partners")
    op.drop_index("ix_delivery_partners_city", table_name="delivery_partners")
    op.drop_table("delivery_partners")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_column("rejection_reason")
        batch_op.drop_column("rejected_at")
        batch_op.drop_constraint("ck_orders_status", type_="check")
        batch_op.create_check_constraint(
            "ck_orders_status",
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', "
            "'DELIVERED', 'CANCELLED')",
        )

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("ix_users_restaurant_id")
        batch_op.drop_constraint("ck_users_operator_restaurant", type_="check")
        batch_op.drop_constraint("ck_users_role", type_="check")
        batch_op.drop_constraint("fk_users_restaurant_id", type_="foreignkey")
        batch_op.drop_column("restaurant_id")
        batch_op.drop_column("role")
