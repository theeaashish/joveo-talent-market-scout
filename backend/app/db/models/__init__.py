"""Import every SQLAlchemy model here so Alembic autogenerate discovers it."""

from app.db.models.research import ResearchReport, ResearchRun

__all__ = ["ResearchReport", "ResearchRun"]
