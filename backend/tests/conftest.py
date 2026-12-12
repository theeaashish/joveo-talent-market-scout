from collections.abc import AsyncIterator
from importlib import import_module
from re import search

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_engine() -> AsyncIterator[AsyncEngine]:
    settings = get_settings()
    if not settings.TEST_DATABASE_URL:
        pytest.fail("Set TEST_DATABASE_URL to a dedicated PostgreSQL test database.", pytrace=False)

    try:
        test_url = make_url(settings.TEST_DATABASE_URL)
        app_url = make_url(settings.DATABASE_URL)
    except ArgumentError:
        pytest.fail("Invalid PostgreSQL database URL.", pytrace=False)

    test_name = test_url.database
    app_name = app_url.query.get("database", app_url.database)
    if (
        test_url.drivername != "postgresql+asyncpg"
        or not test_name
        or not search(r"(^|[_-])test($|[_-])", test_name.lower())
        or test_name == app_name
    ):
        pytest.fail(
            "TEST_DATABASE_URL must use postgresql+asyncpg and name a distinct test database.",
            pytrace=False,
        )

    import_module("app.db.models")
    # Schema setup and individual tests run on different event loops.
    engine = create_async_engine(test_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            if await connection.scalar(text("SELECT current_database()")) != test_name:
                pytest.fail("Connected database does not match TEST_DATABASE_URL.", pytrace=False)
            await connection.run_sync(Base.metadata.create_all)
        try:
            yield engine
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.drop_all)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with test_engine.connect() as connection:
        transaction = await connection.begin()
        try:
            async with AsyncSession(
                bind=connection,
                expire_on_commit=False,
                autoflush=False,
                join_transaction_mode="create_savepoint",
            ) as session:
                yield session
        finally:
            await transaction.rollback()


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    async def require_test_db() -> AsyncSession:
        pytest.fail("Use db_client or override get_db for database-dependent requests.")

    settings = get_settings()
    monkeypatch.setattr(settings, "APP_ENV", "prod")
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://localhost:3000"])
    monkeypatch.setattr(settings, "CORS_ALLOW_CREDENTIALS", True)
    app = create_app()
    app.dependency_overrides[get_db] = require_test_db
    return app


@pytest_asyncio.fixture
async def async_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def db_client(app: FastAPI, async_client: AsyncClient, db_session: AsyncSession) -> AsyncClient:
    async def override_get_db() -> AsyncIterator[AsyncSession]:
        try:
            yield db_session
        except BaseException:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_db] = override_get_db
    return async_client
