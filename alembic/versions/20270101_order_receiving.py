"""Add ordering dates and purchase order receipts.

Revision ID: 20270101_order_receiving
Revises: 20261231_refresh_jobs
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20270101_order_receiving"
down_revision = "20261231_refresh_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("purchase_orders", sa.Column("order_date", sa.Date(), nullable=True))
    op.add_column(
        "purchase_orders",
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "purchase_order_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "purchase_order_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "purchase_order_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("purchase_order_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Numeric(14, 2), nullable=False),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column(
            "received_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "inventory_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("inventory_transactions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("client_request_key", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "client_request_key",
            name="uq_purchase_order_receipts_client_request_key",
        ),
        sa.CheckConstraint(
            "quantity > 0",
            name="ck_purchase_order_receipts_quantity_positive",
        ),
    )
    op.create_index(
        "ix_purchase_order_receipts_purchase_order_id",
        "purchase_order_receipts",
        ["purchase_order_id"],
    )
    op.create_index(
        "ix_purchase_order_receipts_purchase_order_item_id",
        "purchase_order_receipts",
        ["purchase_order_item_id"],
    )
    op.create_index(
        "ix_purchase_order_receipts_inventory_transaction_id",
        "purchase_order_receipts",
        ["inventory_transaction_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_purchase_order_receipts_inventory_transaction_id",
        table_name="purchase_order_receipts",
    )
    op.drop_index(
        "ix_purchase_order_receipts_purchase_order_item_id",
        table_name="purchase_order_receipts",
    )
    op.drop_index(
        "ix_purchase_order_receipts_purchase_order_id",
        table_name="purchase_order_receipts",
    )
    op.drop_table("purchase_order_receipts")
    op.drop_column("purchase_orders", "closed_at")
    op.drop_column("purchase_orders", "order_date")
