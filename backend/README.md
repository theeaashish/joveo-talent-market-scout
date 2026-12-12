# Research Agent — Backend

The backend service for the Research Agent. It provides the API, persistence, and operational foundation for research workflows: accepting research requests, storing research runs and their findings, and serving results to the frontend.

The repository is currently at the infrastructure stage. Operational endpoints and cross-cutting concerns are in place; research domain endpoints will be added under `/api/v1` using the conventions below.

## Stack

- Python 3.12, FastAPI, and Uvicorn
- PostgreSQL 17, SQLAlchemy 2.0 async, and Alembic
- `uv` and the committed `uv.lock` for reproducible environments
- Ruff, Pyright, pytest, and pre-commit for quality checks
- Docker Compose for local PostgreSQL and a containerized API

## Run locally

Install `uv` and Docker Compose, then start PostgreSQL and run the API on the host.

```sh
cp .env.example .env
make install
make db
make upgrade
make dev
```

The API is served at `http://127.0.0.1:8000` and the OpenAPI documentation at `http://127.0.0.1:8000/docs`.

To run the API in Docker, copy `.env.example` as above and use `make up`. Apply migrations to the containerized database with:

```sh
docker compose run --rm api alembic upgrade head
```

`make down` stops the containers while retaining database data. Both workflows use the same application code. The host workflow uses the loopback database URLs in `.env`; Compose overrides them with the corresponding `COMPOSE_*` URLs, which point to the `db` service.

If host port `5432` is in use, set `POSTGRES_HOST_PORT` and update the port in both host database URLs in `.env`.

## API surface

| Endpoint | Behavior |
| --- | --- |
| `GET /health/live` | Returns `200` when the API process responds. |
| `GET /health/ready` | Runs `SELECT 1` and returns `200` on success or `503` on database failure. |
| `GET /docs` | Opens the OpenAPI documentation locally. |

Research endpoints are not implemented yet. Register versioned routers in `app/api/router.py`; they are mounted under `/api/v1`.

## Research agent foundation

The infrastructure is intentionally domain-free so the research agent can be built on it without rework. The next layers are:

- Research run and report models exposed under `/api/v1`
- Background execution for long-running research so request handling stays responsive
- Provider clients for the search and language-model services the agent uses
- Authentication, rate limiting, and cost controls before the API is exposed publicly

Use `app.db.base.Base` for mapped classes and import each class in `app/db/models/__init__.py` so Alembic can discover it. Use `get_db` for an async session and commit writes explicitly where the unit of work completes.

## Configuration

Settings are loaded from `.env` or the process environment by `app/core/config.py`. `DATABASE_URL` and `TEST_DATABASE_URL` must use the `postgresql+asyncpg://` driver, and `TEST_DATABASE_URL` must name a dedicated test database. Readiness checks have a bounded database deadline controlled by `DB_HEALTHCHECK_TIMEOUT_SECONDS` (2 seconds by default).

The API accepts an incoming `X-Request-ID` of 1–128 ASCII letters, digits, periods, underscores, or hyphens and generates a UUID4 for missing or invalid values. The request ID appears in logs, response headers, and error envelopes. Configure `APP_ENV=staging` or `APP_ENV=prod` for structured JSON logs and generic responses to unhandled exceptions. Locally, raw exception messages are included only when `DEBUG=true`; unhandled exceptions are always logged. Production also disables Swagger UI, ReDoc, and the OpenAPI schema. Supply deployment database credentials through the environment and configure `CORS_ORIGINS` as a JSON list of allowed browser origins.

## Project layout

| Path | Purpose |
| --- | --- |
| `app/main.py` | Application factory, lifespan, and middleware wiring. |
| `app/api/` | Operational health routes and the versioned API router. |
| `app/core/` | Settings, logging, error envelope, and ASGI middleware. |
| `app/db/` | Async engine, session dependency, declarative base, and models. |
| `alembic/` | Migration environment and revisions. |
| `tests/` | Test application, database harness, and health tests. |

## Database migrations

```sh
make migrate msg="describe the schema change"
make upgrade
make downgrade
make migrate-check
```

The migration directory starts empty. Review generated revisions before applying them. `make migrate-check` applies pending migrations and fails if the models differ from the migration head. When the API runs in Compose, `docker compose run --rm api alembic upgrade head` applies revisions with the container's database URL.

## Quality checks

```sh
uv run --locked pre-commit install
make check
make test-cov
make clean
```

`make check` runs Ruff lint and format checks, Pyright, and pytest. `make clean` removes Python and tool caches without touching `.venv` or the database volume. Compose creates `app` and `app_test` on the volume's first boot. Set `TEST_DATABASE_URL` to a dedicated database, such as `app_test`. The test harness manages tables in that database and rolls back each test's outer transaction, including writes committed through its test session. Run `make help` to see all development commands.
