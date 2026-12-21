"""Initial Phase 1 schema: users, user_profiles, restaurants, dishes.

Revision ID: 0001_initial_phase1
Revises:
Create Date: 2026-12-21
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_phase1"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_eval", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "user_profiles",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("diet", sa.String(length=20), nullable=False),
        sa.Column("allergens", json_type, nullable=False),
        sa.Column("city", sa.String(length=64), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("default_budget", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "diet IN ('veg', 'nonveg', 'jain', 'eggetarian')",
            name="ck_user_profiles_diet",
        ),
        sa.CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_user_profiles_latitude",
        ),
        sa.CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_user_profiles_longitude",
        ),
        sa.CheckConstraint(
            "default_budget IS NULL OR default_budget > 0",
            name="ck_user_profiles_default_budget",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_profiles_user_id", "user_profiles", ["user_id"], unique=True)
    op.create_index("ix_user_profiles_city", "user_profiles", ["city"], unique=False)

    op.create_table(
        "restaurants",
        sa.Column("id", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("city", sa.String(length=64), nullable=False),
        sa.Column("cuisine", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("rating", sa.Numeric(precision=2, scale=1), nullable=False),
        sa.Column("open_hours", sa.String(length=20), nullable=False),
        sa.Column("is_open", sa.Boolean(), nullable=False),
        sa.Column("price_band", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("price_band BETWEEN 1 AND 4", name="ck_restaurants_price_band"),
        sa.CheckConstraint("rating >= 0 AND rating <= 5", name="ck_restaurants_rating"),
        sa.CheckConstraint("latitude >= -90 AND latitude <= 90", name="ck_restaurants_latitude"),
        sa.CheckConstraint("longitude >= -180 AND longitude <= 180", name="ck_restaurants_longitude"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_restaurants_city", "restaurants", ["city"], unique=False)
    op.create_index("ix_restaurants_cuisine", "restaurants", ["cuisine"], unique=False)
    op.create_index("ix_restaurants_is_open", "restaurants", ["is_open"], unique=False)
    op.create_index(
        "ix_restaurants_city_open_cuisine",
        "restaurants",
        ["city", "is_open", "cuisine"],
        unique=False,
    )

    op.create_table(
        "dishes",
        sa.Column("id", sa.String(length=10), nullable=False),
        sa.Column("restaurant_id", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("veg_type", sa.String(length=10), nullable=False),
        sa.Column("jain_friendly", sa.Boolean(), nullable=False),
        sa.Column("spice_level", sa.SmallInteger(), nullable=False),
        sa.Column("allergens", json_type, nullable=False),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("prep_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("rating", sa.Numeric(precision=2, scale=1), nullable=False),
        sa.CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="ck_dishes_veg_type"),
        sa.CheckConstraint("spice_level BETWEEN 0 AND 5", name="ck_dishes_spice_level"),
        sa.CheckConstraint("price > 0", name="ck_dishes_price"),
        sa.CheckConstraint("prep_minutes > 0", name="ck_dishes_prep_minutes"),
        sa.CheckConstraint("rating >= 0 AND rating <= 5", name="ck_dishes_rating"),
        sa.ForeignKeyConstraint(["restaurant_id"], ["restaurants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dishes_restaurant_id", "dishes", ["restaurant_id"], unique=False)
    op.create_index(
        "ix_dishes_restaurant_diet",
        "dishes",
        ["restaurant_id", "veg_type", "jain_friendly"],
        unique=False,
    )
    op.create_index("ix_dishes_price", "dishes", ["price"], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        op.create_index(
            "ix_dishes_allergens_gin",
            "dishes",
            ["allergens"],
            unique=False,
            postgresql_using="gin",
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_index("ix_dishes_allergens_gin", table_name="dishes")
    op.drop_index("ix_dishes_price", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_diet", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_id", table_name="dishes")
    op.drop_table("dishes")

    op.drop_index("ix_restaurants_city_open_cuisine", table_name="restaurants")
    op.drop_index("ix_restaurants_is_open", table_name="restaurants")
    op.drop_index("ix_restaurants_cuisine", table_name="restaurants")
    op.drop_index("ix_restaurants_city", table_name="restaurants")
    op.drop_table("restaurants")

    op.drop_index("ix_user_profiles_city", table_name="user_profiles")
    op.drop_index("ix_user_profiles_user_id", table_name="user_profiles")
    op.drop_table("user_profiles")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
