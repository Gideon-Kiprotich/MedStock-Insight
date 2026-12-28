"""Record how many stockout training days were adjusted on each forecast run."""

import sqlalchemy as sa

from alembic import op

revision = "20261228_stockout_demand"
down_revision = "20261228_lead_time"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "forecast_runs",
        sa.Column("stockout_days_corrected", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("forecast_runs", "stockout_days_corrected")
