"""Track retryable terminal checkpoint cleanup, including pre-existing runs."""

import sqlalchemy as sa

from alembic import op

revision = "04cce88f6a71"
down_revision = "38305a32d0cf"


def upgrade() -> None:
    """Add the checkpoint_pending column to research_runs."""
    op.add_column(
        "research_runs",
        sa.Column("checkpoint_pending", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    """Remove the checkpoint_pending column from research_runs."""
    op.drop_column("research_runs", "checkpoint_pending")
