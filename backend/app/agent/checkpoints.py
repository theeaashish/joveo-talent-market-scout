"""PostgreSQL checkpoint and preference storage lifecycle."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg import AsyncConnection
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from sqlalchemy.engine import make_url

from app.agent.pay import Pay
from app.agent.schemas.analysis import BatchOutcome, BatchRef, PostingExtraction
from app.agent.schemas.intake import (
    Exchange,
    HiringRequest,
    Issue,
    PreferenceSnapshot,
    Question,
    RunProblem,
    ScopeDraft,
)
from app.agent.schemas.report import (
    Fact,
    FactSet,
    Insight,
    MarketBrief,
    Metrics,
    NoEvidence,
    Notes,
    Outlook,
    Rank,
    Recommendations,
    Sentence,
)
from app.agent.schemas.search import (
    CollectionStats,
    FetchResult,
    Origin,
    PageRecord,
    Posting,
    SearchAttempt,
    SearchLimits,
    SearchPlan,
    ToolSelection,
)
from app.core.config import get_settings
from app.providers.llm.budget import Call

logger = structlog.get_logger(__name__)


def checkpoint_dsn(database_url: str) -> str:
    """Convert an asyncpg database URL into a psycopg checkpoint DSN with search_path."""
    url = make_url(database_url)
    if url.drivername != "postgresql+asyncpg" or not url.database:
        raise ValueError("Expected an explicit PostgreSQL database")

    tls = {}
    for key, value in url.query.items():
        if key == "ssl":
            key = "sslmode"

        if key not in {"sslmode", "sslrootcert", "sslcert", "sslkey"} or not isinstance(value, str):
            raise ValueError("Unsupported checkpoint connection option")

        if key in tls:
            raise ValueError("Duplicate checkpoint connection option")

        tls[key] = value

    return make_conninfo(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=url.database,
        options="-c search_path=langgraph",
        **tls,
    )


@asynccontextmanager
async def graph_connection(
    database_url: str, *, setup: bool = False
) -> AsyncGenerator[AsyncConnection[DictRow]]:
    """Verify the database and restricted search path before either package touches data."""
    logger.debug("Opening LangGraph PostgreSQL connection", setup=setup)
    async with await AsyncConnection[DictRow].connect(
        checkpoint_dsn(database_url), autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        cursor = await conn.execute("SELECT current_database() AS name")
        target = await cursor.fetchone()

        if not target or target["name"] != make_url(database_url).database:
            logger.error("LangGraph connection database mismatch")
            raise RuntimeError("Unexpected checkpoint database")

        if setup:
            await conn.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
            await conn.execute("REVOKE ALL ON SCHEMA langgraph FROM PUBLIC")

        cursor = await conn.execute("SELECT current_schema() AS name")
        row = await cursor.fetchone()

        if not row or row["name"] != "langgraph":
            logger.error("LangGraph checkpoint schema missing")
            raise RuntimeError("Missing checkpoint schema. Run make checkpoints first.")

        yield conn


@asynccontextmanager
async def open_store(
    database_url: str, *, setup: bool = False
) -> AsyncGenerator[AsyncPostgresStore]:
    """Open a PostgreSQL-backed LangGraph preference store in the langgraph schema."""
    async with graph_connection(database_url, setup=setup) as conn:
        store = AsyncPostgresStore(conn)

        if setup:
            await store.setup()

        yield store


@asynccontextmanager
async def open_checkpointer(
    database_url: str, *, setup: bool = False
) -> AsyncGenerator[AsyncPostgresSaver]:
    """Open a PostgreSQL-backed LangGraph checkpointer in the langgraph schema."""
    async with graph_connection(database_url, setup=setup) as conn:
        serde = JsonPlusSerializer(
            allowed_msgpack_modules=[
                BatchRef,
                BatchOutcome,
                PostingExtraction,
                Call,
                Pay,
                FactSet,
                Fact,
                Metrics,
                Rank,
                Outlook,
                Notes,
                MarketBrief,
                NoEvidence,
                Insight,
                Sentence,
                Recommendations,
                HiringRequest,
                PreferenceSnapshot,
                ScopeDraft,
                Issue,
                Question,
                Exchange,
                RunProblem,
                CollectionStats,
                FetchResult,
                Origin,
                PageRecord,
                Posting,
                SearchAttempt,
                SearchLimits,
                SearchPlan,
                ToolSelection,
            ]
        )
        saver = AsyncPostgresSaver(conn, serde=serde)

        if setup:
            await saver.setup()

        yield saver


async def bootstrap(database_url: str) -> None:
    """Initialize the langgraph schema and checkpoint tables for the target database."""
    async with open_checkpointer(database_url, setup=True), open_store(database_url, setup=True):
        logger.info("LangGraph checkpoint and store schemas initialized", success=True)


if __name__ == "__main__":
    asyncio.run(bootstrap(get_settings().DATABASE_URL))
