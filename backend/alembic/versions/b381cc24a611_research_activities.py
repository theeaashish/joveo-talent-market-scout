"""Retain bounded public observations with their investigation."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "b381cc24a611"
down_revision = "04cce88f6a71"


def upgrade() -> None:
    """Add bounded activities JSONB column and size constraint to research_runs."""
    op.add_column(
        "research_runs", sa.Column("activities", JSONB(), nullable=False, server_default="[]")
    )

    op.create_check_constraint(
        "bounded_activities",
        "research_runs",
        "jsonb_array_length(activities) <= 128 AND octet_length(activities::text) <= 65536",
    )


def downgrade() -> None:
    """Drop bounded activities constraint and column from research_runs."""
    op.drop_constraint("bounded_activities", "research_runs", type_="check")

    op.drop_column("research_runs", "activities")
