import asyncio
from typing import Annotated, cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_db
from app.main import create_app


def assert_security_headers(response: Response) -> None:
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"


def assert_error(response: Response, status_code: int, code: str) -> dict[str, object]:
    assert response.status_code == status_code
    envelope = response.json()
    assert set(envelope) == {"error"}
    error: dict[str, object] = envelope["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["code"] == code
    assert isinstance(error["message"], str) and error["message"]
    assert error["request_id"] == response.headers["X-Request-ID"]
    return error


async def test_health_live(async_client: AsyncClient) -> None:
    response = await async_client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert UUID(response.headers["X-Request-ID"]).version == 4
    assert_security_headers(response)


async def test_echoes_request_id(async_client: AsyncClient) -> None:
    response = await async_client.get("/health/live", headers={"X-Request-ID": "client-request-id"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "client-request-id"


@pytest.mark.parametrize("request_id", ["invalid id", "a" * 129])
async def test_replaces_invalid_request_id(async_client: AsyncClient, request_id: str) -> None:
    response = await async_client.get("/health/live", headers={"X-Request-ID": request_id})

    assert response.status_code == 200
    assert UUID(response.headers["X-Request-ID"]).version == 4


async def test_health_ready(db_client: AsyncClient) -> None:
    response = await db_client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}


async def test_db_client_recovers_after_db_error(app: FastAPI, db_client: AsyncClient) -> None:
    @app.get("/_test/database-error")
    async def fail(session: Annotated[AsyncSession, Depends(get_db)]) -> None:
        await session.execute(text("SELECT 1 / 0"))

    failed = await db_client.get("/_test/database-error")
    assert_error(failed, 500, "INTERNAL_SERVER_ERROR")

    ready = await db_client.get("/health/ready")
    assert ready.status_code == 200


async def test_health_ready_when_database_fails(app: FastAPI, async_client: AsyncClient) -> None:
    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = SQLAlchemyError("private database failure details")

    async def failing_session() -> AsyncSession:
        return cast(AsyncSession, session)

    app.dependency_overrides[get_db] = failing_session
    response = await async_client.get("/health/ready")

    error = assert_error(response, 503, "DATABASE_UNAVAILABLE")
    assert error["message"] == "Database is unavailable"
    assert error["details"] is None
    session.execute.assert_awaited_once()


async def test_health_ready_times_out(
    app: FastAPI, async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow_execute(*args: object, **kwargs: object) -> None:
        await asyncio.sleep(1)

    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = slow_execute

    async def slow_session() -> AsyncSession:
        return cast(AsyncSession, session)

    monkeypatch.setattr(get_settings(), "DB_HEALTHCHECK_TIMEOUT_SECONDS", 0.01)
    app.dependency_overrides[get_db] = slow_session
    response = await async_client.get("/health/ready")

    error = assert_error(response, 503, "DATABASE_UNAVAILABLE")
    assert error["message"] == "Database is unavailable"
    session.execute.assert_awaited_once()


async def test_not_found(async_client: AsyncClient) -> None:
    response = await async_client.get("/missing")

    error = assert_error(response, 404, "NOT_FOUND")
    assert error["message"] == "Not Found"
    assert error["details"] is None


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_docs_disabled_in_prod(async_client: AsyncClient, path: str) -> None:
    response = await async_client.get(path)

    assert_error(response, 404, "NOT_FOUND")


async def test_rejected_cors_preflight(async_client: AsyncClient) -> None:
    response = await async_client.options(
        "/health/live",
        headers={
            "Origin": "https://disallowed.example",
            "Access-Control-Request-Method": "GET",
            "X-Request-ID": "preflight-request-id",
        },
    )

    error = assert_error(response, 400, "CORS_PREFLIGHT_REJECTED")
    assert error["request_id"] == "preflight-request-id"
    assert "Origin" in {value.strip() for value in response.headers["Vary"].split(",")}
    assert "Access-Control-Allow-Origin" not in response.headers
    assert_security_headers(response)


async def test_validation_error(app: FastAPI, async_client: AsyncClient) -> None:
    @app.get("/_test/validate/{quantity}")
    async def validate(quantity: int) -> dict[str, int]:
        return {"quantity": quantity}

    response = await async_client.get("/_test/validate/private-invalid-value")

    error = assert_error(response, 422, "VALIDATION_ERROR")
    details = error["details"]
    assert isinstance(details, list) and len(details) == 1
    field_error = details[0]
    assert set(field_error) == {"field", "message", "type"}
    assert field_error["field"] == "path.quantity"
    assert field_error["type"] == "int_parsing"
    assert field_error["message"]
    assert "private-invalid-value" not in response.text


async def test_unhandled_error_is_masked_in_prod(app: FastAPI, async_client: AsyncClient) -> None:
    @app.get("/_test/error")
    async def fail() -> None:
        raise RuntimeError("private error details")

    response = await async_client.get(
        "/_test/error",
        headers={"X-Request-ID": "error-request-id", "Origin": "http://localhost:3000"},
    )

    error = assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert error["message"] == "Internal server error"
    assert error["details"] is None
    assert error["request_id"] == "error-request-id"
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert_security_headers(response)
    assert "private error details" not in response.text


async def test_unhandled_error_is_masked_locally_without_debug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "APP_ENV", "local")
    monkeypatch.setattr(settings, "DEBUG", False)
    app = create_app()

    @app.get("/_test/error")
    async def fail() -> None:
        raise RuntimeError("private error details")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/_test/error")

    error = assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert error["message"] == "Internal server error"
    assert "private error details" not in response.text
