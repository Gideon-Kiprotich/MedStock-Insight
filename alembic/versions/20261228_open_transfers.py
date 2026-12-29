"""Record open transfer quantities on stockout risk assessments."""

import sqlalchemy as sa

from alembic import op

revision = "20261228_open_transfers"
down_revision = "20261228_stockout_demand"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "risk_assessments",
        sa.Column("transfer_in_quantity", sa.Numeric(14, 2), nullable=True),
    )
    op.add_column(
        "risk_assessments",
        sa.Column("transfer_out_quantity", sa.Numeric(14, 2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("risk_assessments", "transfer_out_quantity")
    op.drop_column("risk_assessments", "transfer_in_quantity")
