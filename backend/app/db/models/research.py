from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class ResearchRun(TimestampMixin, Base):
    """Persistent state machine record for an asynchronous market research run."""

    __tablename__ = "research_runs"
    __mapper_args__ = {"eager_defaults": True}
    __table_args__ = (
        UniqueConstraint("owner_id", "create_key"),
        CheckConstraint(
            "jsonb_array_length(activities) <= 128 AND octet_length(activities::text) <= 65536",
            name="bounded_activities",
        ),
        Index(None, "owner_id", "created_at", "id"),
        Index(None, "status", "queued_at", "id"),
        CheckConstraint(
            "status IN ('queued','running','awaiting_clarification','completed','failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "(status IN ('queued','running')) = (action IS NOT NULL) AND "
            "(status = 'awaiting_clarification') = (pause IS NOT NULL) AND "
            "(status = 'completed') = (result_kind IS NOT NULL) AND "
            "(status = 'failed') = (problem IS NOT NULL)",
            name="status_payload",
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[str]
    create_key: Mapped[str]
    request_digest: Mapped[str]
    request: Mapped[dict] = mapped_column(JSONB)
    defaults: Mapped[dict] = mapped_column(JSONB)
    schema_version: Mapped[int] = mapped_column(default=1)
    policy_version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default="queued")
    stage: Mapped[str] = mapped_column(default="intake")
    action: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    pause: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    receipts: Mapped[dict] = mapped_column(JSONB, default=dict)
    resolved_scope: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    problem: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    result_kind: Mapped[str | None]
    activities: Mapped[list[dict]] = mapped_column(JSONB, server_default="[]")
    usage: Mapped[list] = mapped_column(JSONB, default=list)
    warnings: Mapped[list] = mapped_column(JSONB, default=list)
    checkpoint_pending: Mapped[bool] = mapped_column(server_default="true")
    purge_pending: Mapped[bool] = mapped_column(default=False)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResearchReport(Base):
    """Immutable stored output (JSON brief, Markdown, and evidence index) for a completed run."""

    __tablename__ = "research_reports"

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str]
    result: Mapped[dict] = mapped_column(JSONB)
    markdown: Mapped[str]
    evidence: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
