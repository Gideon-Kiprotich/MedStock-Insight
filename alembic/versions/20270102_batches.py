"""Add batch movements, risk expired quantity, and trim over-allocated batches.

Revision ID: 20270102_batches
Revises: 20270101_order_receiving
"""

from collections import defaultdict
from decimal import Decimal

import sqlalchemy as sa

from alembic import op

revision = "20270102_batches"
down_revision = "20270101_order_receiving"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "batch_movements",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "transaction_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("inventory_transactions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "batch_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("batches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Numeric(14, 2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "quantity <> 0",
            name="ck_batch_movements_quantity_nonzero",
        ),
    )
    op.create_index(
        "ix_batch_movements_transaction_id",
        "batch_movements",
        ["transaction_id"],
    )
    op.create_index(
        "ix_batch_movements_batch_id",
        "batch_movements",
        ["batch_id"],
    )
    op.add_column(
        "risk_assessments",
        sa.Column(
            "expired_quantity",
            sa.Numeric(14, 2),
            nullable=False,
            server_default="0.00",
        ),
    )

    bind = op.get_bind()
    batches = sa.table(
        "batches",
        sa.column("id", sa.Uuid(as_uuid=True)),
        sa.column("facility_id", sa.Uuid(as_uuid=True)),
        sa.column("medicine_id", sa.Uuid(as_uuid=True)),
        sa.column("quantity", sa.Numeric(14, 2)),
        sa.column("expiry_date", sa.Date()),
    )
    balances = sa.table(
        "inventory_balances",
        sa.column("facility_id", sa.Uuid(as_uuid=True)),
        sa.column("medicine_id", sa.Uuid(as_uuid=True)),
        sa.column("quantity_on_hand", sa.Numeric(14, 2)),
    )
    balances_by_pair: dict[tuple[str, str], Decimal] = {}
    for row in bind.execute(
        sa.select(
            balances.c.facility_id,
            balances.c.medicine_id,
            balances.c.quantity_on_hand,
        )
    ).mappings():
        balances_by_pair[
            (str(row["facility_id"]), str(row["medicine_id"]))
        ] = Decimal(str(row["quantity_on_hand"] or 0))

    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in bind.execute(
        sa.select(
            batches.c.id,
            batches.c.facility_id,
            batches.c.medicine_id,
            batches.c.quantity,
            batches.c.expiry_date,
        ).order_by(batches.c.expiry_date, batches.c.id)
    ).mappings():
        key = (str(row["facility_id"]), str(row["medicine_id"]))
        grouped[key].append(
            {
                "id": row["id"],
                "quantity": Decimal(str(row["quantity"] or 0)),
            }
        )

    for key, rows in grouped.items():
        total = sum((row["quantity"] for row in rows), Decimal("0"))
        balance = balances_by_pair.get(key, Decimal("0"))
        excess = total - balance
        if excess <= 0:
            continue
        for row in rows:
            if excess <= 0:
                break
            quantity = row["quantity"]
            if quantity <= 0:
                continue
            reduction = min(quantity, excess)
            new_quantity = quantity - reduction
            excess -= reduction
            bind.execute(
                batches.update()
                .where(batches.c.id == row["id"])
                .values(quantity=new_quantity)
            )


def downgrade() -> None:
    op.drop_index(
        "ix_batch_movements_batch_id",
        table_name="batch_movements",
    )
    op.drop_index(
        "ix_batch_movements_transaction_id",
        table_name="batch_movements",
    )
    op.drop_table("batch_movements")
    op.drop_column("risk_assessments", "expired_quantity")
