"""Phase 10 security remediation schema: refunds (+ recovery/lease + audit), rate_limit_events,
users.eval_expires_at (+ legacy backfill), and server-controlled delivery location provenance.

Revision ID: 0006_phase10_audit_remediation
Revises: 0005_phase7_ops_delivery
Create Date: 2026-12-24
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_phase10_audit_remediation"
down_revision: Union[str, Sequence[str], None] = "0005_phase7_ops_delivery"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def upgrade() -> None:
    # 1. H1 / Phase 10: Idempotent refund lifecycle table with DB-backed lease & retry columns
    op.create_table(
        "refunds",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("payment_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("gateway", sa.String(length=32), nullable=False),
        sa.Column("gateway_refund_id", sa.String(length=100), nullable=True),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("initiated_by", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=64), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')",
            name="ck_refunds_status",
        ),
        sa.CheckConstraint("amount > 0", name="ck_refunds_amount"),
        sa.CheckConstraint("length(currency) >= 3", name="ck_refunds_currency"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_refunds_attempt_count"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_refunds_idempotency_key"),
        sa.UniqueConstraint("payment_id", name="uq_refunds_payment_id"),
    )
    op.create_index("ix_refunds_payment_id", "refunds", ["payment_id"], unique=False)
    op.create_index("ix_refunds_order_id", "refunds", ["order_id"], unique=False)
    op.create_index("ix_refunds_user_id", "refunds", ["user_id"], unique=False)
    op.create_index("ix_refunds_idempotency_key", "refunds", ["idempotency_key"], unique=True)
    op.create_index("ix_refunds_gateway_refund_id", "refunds", ["gateway_refund_id"], unique=True)
    op.create_index("ix_refunds_status", "refunds", ["status"], unique=False)
    op.create_index(
        "ix_refunds_payment_created", "refunds", ["payment_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_refunds_order_created", "refunds", ["order_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_refunds_recovery_due",
        "refunds",
        ["status", "next_retry_at", "locked_until"],
        unique=False,
    )

    # 1b. Append-only refund audit trail
    op.create_table(
        "refund_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("refund_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["refund_id"], ["refunds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_refund_audit_logs_refund_id", "refund_audit_logs", ["refund_id"], unique=False
    )
    op.create_index(
        "ix_refund_audit_logs_refund_created",
        "refund_audit_logs",
        ["refund_id", "created_at"],
        unique=False,
    )

    # 2. H2: Evaluation account expiration timestamp
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("eval_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_users_eval_expires_at", ["eval_expires_at"], unique=False)

    # 3. M1 / Phase 10: Server-controlled delivery partner location provenance
    with op.batch_alter_table("delivery_partners") as batch_op:
        batch_op.add_column(
            sa.Column(
                "location_source",
                sa.String(length=24),
                nullable=False,
                server_default="simulated",
            )
        )
        batch_op.add_column(
            sa.Column("location_accuracy_meters", sa.Float(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("location_updated_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_check_constraint(
            "ck_delivery_partners_location_source",
            "location_source IN ('simulated', 'operator_reported')",
        )
        batch_op.create_check_constraint(
            "ck_delivery_partners_location_accuracy",
            "location_accuracy_meters IS NULL OR location_accuracy_meters >= 0",
        )

    # 4. Phase 10: Shared DB-backed rate limit events table
    op.create_table(
        "rate_limit_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("bucket", sa.String(length=32), nullable=False),
        sa.Column("client_key", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_rate_limit_events_bucket_key_created",
        "rate_limit_events",
        ["bucket", "client_key", "created_at"],
        unique=False,
    )

    # 5. Idempotent historical backfills (safe for both PostgreSQL and SQLite)
    bind = op.get_bind()
    now = _utc_now()

    # 5a. Backfill PENDING refund obligations for historical CANCELLED/REJECTED paid orders
    orphan_paid = bind.execute(
        sa.text(
            """
            SELECT p.id, p.order_id, p.user_id, p.gateway, p.amount, p.currency,
                   o.status AS order_status
            FROM payments p
            JOIN orders o ON o.id = p.order_id
            WHERE o.status IN ('CANCELLED', 'REJECTED')
              AND p.status = 'CAPTURED'
              AND p.signature_verified = :verified
              AND NOT EXISTS (SELECT 1 FROM refunds r WHERE r.payment_id = p.id)
            """
        ),
        {"verified": True},
    ).mappings().all()

    refunds_tbl = sa.table(
        "refunds",
        sa.column("id", sa.Uuid(as_uuid=True)),
        sa.column("payment_id", sa.Uuid(as_uuid=True)),
        sa.column("order_id", sa.Uuid(as_uuid=True)),
        sa.column("user_id", sa.Uuid(as_uuid=True)),
        sa.column("idempotency_key", sa.String(length=128)),
        sa.column("gateway", sa.String(length=32)),
        sa.column("amount", sa.Numeric(precision=10, scale=2)),
        sa.column("currency", sa.String(length=8)),
        sa.column("reason", sa.Text()),
        sa.column("status", sa.String(length=24)),
        sa.column("initiated_by", sa.String(length=32)),
        sa.column("attempt_count", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    audit_tbl = sa.table(
        "refund_audit_logs",
        sa.column("id", sa.Uuid(as_uuid=True)),
        sa.column("refund_id", sa.Uuid(as_uuid=True)),
        sa.column("from_status", sa.String(length=24)),
        sa.column("to_status", sa.String(length=24)),
        sa.column("actor", sa.String(length=64)),
        sa.column("reason", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    for row in orphan_paid:
        rid = uuid.uuid4()
        pid = row["id"]
        if isinstance(pid, str):
            pid_val = uuid.UUID(pid)
            oid_val = uuid.UUID(row["order_id"])
            uid_val = uuid.UUID(row["user_id"])
        else:
            pid_val = pid
            oid_val = row["order_id"]
            uid_val = row["user_id"]
        bind.execute(
            refunds_tbl.insert().values(
                id=rid,
                payment_id=pid_val,
                order_id=oid_val,
                user_id=uid_val,
                idempotency_key=f"refund_{pid_val}",
                gateway=row["gateway"],
                amount=row["amount"],
                currency=row["currency"],
                reason=f"Migration backfill for historical {row['order_status']} order",
                status="PENDING",
                initiated_by="migration_backfill",
                attempt_count=0,
                created_at=now,
                updated_at=now,
            )
        )
        bind.execute(
            audit_tbl.insert().values(
                id=uuid.uuid4(),
                refund_id=rid,
                from_status=None,
                to_status="PENDING",
                actor="migration_0006",
                reason=f"Backfilled obligation for historical {row['order_status']} captured payment",
                created_at=now,
            )
        )

    # 5b. Backfill legacy evaluation users with NULL eval_expires_at (created_at + 120 min)
    legacy_evals = bind.execute(
        sa.text(
            "SELECT id, created_at FROM users WHERE is_eval = :is_eval AND eval_expires_at IS NULL"
        ),
        {"is_eval": True},
    ).mappings().all()
    for row in legacy_evals:
        created = row["created_at"]
        if isinstance(created, str):
            created_dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
        else:
            created_dt = created
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=UTC)
        expiry = created_dt + timedelta(minutes=120)
        bind.execute(
            sa.text("UPDATE users SET eval_expires_at = :exp WHERE id = :uid"),
            {"exp": expiry, "uid": row["id"]},
        )


def downgrade() -> None:
    # Phase 10 safety guard: NEVER silently destroy financial refund obligations,
    # location provenance audit data, or evaluation expiry records on downgrade.
    bind = op.get_bind()

    refund_total = int(bind.execute(sa.text("SELECT COUNT(*) FROM refunds")).scalar_one() or 0)
    refund_unresolved = int(
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM refunds WHERE status IN ('PENDING', 'PROCESSING', 'FAILED')"
            )
        ).scalar_one()
        or 0
    )
    if refund_total > 0:
        raise RuntimeError(
            "Cannot downgrade 0006_phase10_audit_remediation: refunds financial history exists "
            f"(total={refund_total}, unresolved={refund_unresolved}). "
            "Export/archive refund records and reconcile all unresolved obligations before downgrading."
        )

    gps_count = int(
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM delivery_partners "
                "WHERE location_source != 'simulated' OR location_updated_at IS NOT NULL"
            )
        ).scalar_one()
        or 0
    )
    if gps_count > 0:
        raise RuntimeError(
            "Cannot downgrade 0006_phase10_audit_remediation: delivery partner location provenance "
            f"records exist (count={gps_count}). Archive or clear provenance metadata before downgrading."
        )

    eval_exp_count = int(
        bind.execute(
            sa.text(
                "SELECT COUNT(*) FROM users WHERE is_eval = :is_eval AND eval_expires_at IS NOT NULL"
            ),
            {"is_eval": True},
        ).scalar_one()
        or 0
    )
    if eval_exp_count > 0:
        raise RuntimeError(
            "Cannot downgrade 0006_phase10_audit_remediation: evaluation expiry records exist "
            f"(count={eval_exp_count}). Run cleanup_eval_users or archive before downgrading."
        )

    op.drop_index("ix_rate_limit_events_bucket_key_created", table_name="rate_limit_events")
    op.drop_table("rate_limit_events")

    with op.batch_alter_table("delivery_partners") as batch_op:
        batch_op.drop_constraint("ck_delivery_partners_location_accuracy", type_="check")
        batch_op.drop_constraint("ck_delivery_partners_location_source", type_="check")
        batch_op.drop_column("location_updated_at")
        batch_op.drop_column("location_accuracy_meters")
        batch_op.drop_column("location_source")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("ix_users_eval_expires_at")
        batch_op.drop_column("eval_expires_at")

    op.drop_index("ix_refund_audit_logs_refund_created", table_name="refund_audit_logs")
    op.drop_index("ix_refund_audit_logs_refund_id", table_name="refund_audit_logs")
    op.drop_table("refund_audit_logs")

    op.drop_index("ix_refunds_recovery_due", table_name="refunds")
    op.drop_index("ix_refunds_order_created", table_name="refunds")
    op.drop_index("ix_refunds_payment_created", table_name="refunds")
    op.drop_index("ix_refunds_status", table_name="refunds")
    op.drop_index("ix_refunds_gateway_refund_id", table_name="refunds")
    op.drop_index("ix_refunds_idempotency_key", table_name="refunds")
    op.drop_index("ix_refunds_user_id", table_name="refunds")
    op.drop_index("ix_refunds_order_id", table_name="refunds")
    op.drop_index("ix_refunds_payment_id", table_name="refunds")
    op.drop_table("refunds")
