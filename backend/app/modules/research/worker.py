"""One session lock and one consumer for the lifetime of the service."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from langgraph.checkpoint.base import BaseCheckpointSaver
from psycopg import AsyncConnection

from app.agent.checkpoints import checkpoint_dsn
from app.agent.graph import ResearchGraph
from app.modules.research.execution import Sessions, execute, recover
from app.modules.research.repository import claim
from app.modules.research.retention import cleanup

LOCK_KEY = 504012
POLL_SECONDS = 0.5
SHUTDOWN_SECONDS = 10
logger = structlog.get_logger(__name__)


async def check_lock(connection: AsyncConnection) -> None:
    """Verify this worker connection still holds the PostgreSQL advisory lock."""
    # This autocommit connection is never returned to a pool or reconnected.
    async with asyncio.timeout(3):
        cursor = await connection.execute(
            "SELECT 1 FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory' "
            "AND classid=0 AND objid=%s AND objsubid=1 AND granted",
            (LOCK_KEY,),
        )

        if not await cursor.fetchone():
            raise RuntimeError("Research worker lost the advisory lock")


async def consume(
    connection: AsyncConnection,
    sessions: Sessions,
    graph: ResearchGraph,
    hours: int,
    stop: asyncio.Event,
) -> None:
    """Poll for and execute queued research runs until stop is signaled."""
    saver = graph.checkpointer

    if not isinstance(saver, BaseCheckpointSaver):
        raise RuntimeError("A persistent saver is required")

    await cleanup(sessions, saver)

    while not stop.is_set():
        await check_lock(connection)

        if stop.is_set():
            break

        async with sessions.begin() as db:
            work = await claim(db)

        if not work:
            await asyncio.sleep(POLL_SECONDS)

            if not stop.is_set():
                await cleanup(sessions, saver)

            continue

        await check_lock(connection)
        action_kind = work.action.get("kind") if isinstance(work.action, dict) else None
        logger.info("Research run claimed from queue", run_id=str(work.id), action_kind=action_kind)
        await execute(sessions, graph, work, hours)
        await cleanup(sessions, saver)


async def supervise(
    connection: AsyncConnection,
    sessions: Sessions,
    graph: ResearchGraph,
    hours: int,
    stop: asyncio.Event,
) -> None:
    """Run the consumer loop while probing the advisory lock every second."""
    consumer = asyncio.create_task(consume(connection, sessions, graph, hours, stop))

    try:
        # Probe during long generations too. On lock loss cancel the active invocation.
        while not consumer.done():
            done, _ = await asyncio.wait([consumer], timeout=1)

            if not done:
                await check_lock(connection)

        await consumer

        if not stop.is_set():
            raise RuntimeError("Research worker exited unexpectedly")
    except asyncio.CancelledError:
        if stop.is_set():
            logger.info("Research worker supervisor cancelled for shutdown")
        else:
            logger.warning("Research worker supervisor cancelled unexpectedly")
        raise
    except Exception as exc:
        logger.error("Research worker stopped", error_type=type(exc).__name__)
    finally:
        stop.set()
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)


@asynccontextmanager
async def open_worker(
    url: str, sessions: Sessions, graph: ResearchGraph, hours: int
) -> AsyncGenerator[asyncio.Task[None]]:
    """Acquire the singleton advisory lock, recover stale runs, and supervise the worker."""
    async with await AsyncConnection.connect(checkpoint_dsn(url), autocommit=True) as connection:
        cursor = await connection.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))

        if await cursor.fetchone() != (True,):
            logger.error("Failed to acquire research worker advisory lock", lock_key=LOCK_KEY)
            raise RuntimeError("Another research worker is already running")

        async with sessions.begin() as db:
            await recover(db, hours)

        stop = asyncio.Event()
        task = asyncio.create_task(supervise(connection, sessions, graph, hours, stop))
        logger.info("Research worker started", lock_key=LOCK_KEY, success=True)

        try:
            yield task
        finally:
            stop.set()

            if not task.done():
                await asyncio.wait([task], timeout=SHUTDOWN_SECONDS)

            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            logger.info("Research worker stopped", lock_key=LOCK_KEY)
