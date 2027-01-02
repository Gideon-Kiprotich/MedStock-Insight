"""Add operational alerts with unresolved-subject uniqueness.

Revision ID: 20270103_alerts
Revises: 20270102_batches
"""

import sqlalchemy as sa

from alembic import op

revision = "20270103_alerts"
down_revision = "20270102_batches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "alert_type",
            sa.Enum(
                "STOCKOUT_RISK",
                "EXPIRY",
                "ORDER_OVERDUE",
                name="alert_type",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "severity",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="alert_severity",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "OPEN",
                "ACKNOWLEDGED",
                "RESOLVED",
                name="alert_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
            server_default="OPEN",
        ),
        sa.Column(
            "facility_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("facilities.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "medicine_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("medicines.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "batch_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "purchase_order_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("purchase_orders.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("subject_key", sa.String(length=255), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column(
            "acknowledged_by",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_alerts_alert_type", "alerts", ["alert_type"])
    op.create_index("ix_alerts_severity", "alerts", ["severity"])
    op.create_index("ix_alerts_status", "alerts", ["status"])
    op.create_index("ix_alerts_facility_id", "alerts", ["facility_id"])
    op.create_index("ix_alerts_medicine_id", "alerts", ["medicine_id"])
    op.create_index("ix_alerts_batch_id", "alerts", ["batch_id"])
    op.create_index("ix_alerts_purchase_order_id", "alerts", ["purchase_order_id"])
    op.create_index("ix_alerts_acknowledged_by", "alerts", ["acknowledged_by"])
    op.create_index("ix_alerts_created_at", "alerts", ["created_at"])
    op.create_index("ix_alerts_facility_status", "alerts", ["facility_id", "status"])
    op.create_index("ix_alerts_type_status", "alerts", ["alert_type", "status"])
    op.create_index(
        "uq_alerts_unresolved_subject",
        "alerts",
        ["alert_type", "subject_key"],
        unique=True,
        postgresql_where=sa.text("status <> 'RESOLVED'"),
        sqlite_where=sa.text("status <> 'RESOLVED'"),
    )


def downgrade() -> None:
    op.drop_index("uq_alerts_unresolved_subject", table_name="alerts")
    op.drop_table("alerts")
