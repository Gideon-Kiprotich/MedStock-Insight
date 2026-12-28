"""Snapshot lead time on stockout risk assessments."""

import sqlalchemy as sa

from alembic import op

revision = "20261228_lead_time"
down_revision = "20261102_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "risk_assessments",
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("risk_assessments", "lead_time_days")
