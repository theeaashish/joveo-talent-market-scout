# Research Agent — Backend

The backend service for the Research Agent. It provides the API, persistence, and operational foundation for research workflows: accepting research requests, storing research runs and their findings, and serving results to the frontend.

The intake graph runs independently of FastAPI. It can stop for clarification and resume from PostgreSQL. The API currently exposes operational endpoints only.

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

## Persistent intake and clarification

Run `make upgrade` followed by `make checkpoints` before opening a persistent graph. The second command creates the restricted `langgraph` schema and applies the saver package migrations. It is safe to repeat after upgrades. Alembic owns the application schema separately. Set a positive `PAUSE_TTL_HOURS` in your environment. The example file uses 24 hours for local testing.

Use the async entry points in `app.agent.graph` with a validated `IntakeInput`, an injected extractor, and a mapping from supported country codes to verified native currencies. The initial run ID becomes the thread ID.

```python
from app.agent.graph import open_graph, pending_clarification, resume, start
from app.core.config import get_settings

async with open_graph(get_settings(), extract, markets=markets) as graph:
    snapshot = await start(graph, initial)
    pause = pending_clarification(snapshot)
```

A clear scope finishes at the `plan` boundary. A terminal problem finishes at `stop`. A pause contains a token, expiry, and one or two questions with no preselected answers. Keep the thread ID. After a restart, reopen the graph with the same database and market configuration and read the saved pause without sending the input again.

```python
async with open_graph(get_settings(), extract, markets=markets) as graph:
    snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    pause = pending_clarification(snapshot)
    if pause:
        result = await resume(
            graph,
            thread_id,
            {
                "kind": "clarification",
                "pause_id": pause.pause_id,
                "answers": answers,
            },
        )
        follow_up = pending_clarification(result)
```

Supply exactly the displayed question IDs. For example, if the first question offers Civil engineer and the second asks for a location, a user might submit the following answers.

```json
{
  "q1": {"option": "Civil engineer"},
  "q2": {"option": "Other", "text": "Austin, Texas, US"}
}
```

Plain answer strings are also accepted. Each answer must contain 1–240 characters after trimming. Use `resume` so validation happens before LangGraph writes a command. Invalid submissions leave the same pause available. Each accepted round triggers one new assessment, subject to the existing bounded retry policy. At most two rounds and three total questions are allowed. If the remaining questions cannot cover the unresolved fields, the graph stops with `NEEDS_REVISION`.

Serialize calls for each thread. Idle time counts only toward the saved pause expiry. Expired pauses are rejected on inspection and resume. Physical cleanup and concurrent request coordination belong to the later application lifecycle. Run `uv run --locked pytest tests/test_clarification.py` to exercise the graph offline with scripted model turns and a fresh-process PostgreSQL restart test.

## Application database

Use `app.db.base.Base` for mapped classes and import each class in `app/db/models/__init__.py` so Alembic can discover it. Use `get_db` for an async session and commit writes explicitly where the unit of work completes.

## Configuration

Settings are loaded from `.env` or the process environment by `app/core/config.py`. `DATABASE_URL` and `TEST_DATABASE_URL` must use the `postgresql+asyncpg://` driver, and `TEST_DATABASE_URL` must name a dedicated test database. Readiness checks have a bounded database deadline controlled by `DB_HEALTHCHECK_TIMEOUT_SECONDS` (2 seconds by default).

The API accepts an incoming `X-Request-ID` of 1–128 ASCII letters, digits, periods, underscores, or hyphens and generates a UUID4 for missing or invalid values. The request ID appears in logs, response headers, and error envelopes. Configure `APP_ENV=staging` or `APP_ENV=prod` for structured JSON logs and generic responses to unhandled exceptions. Locally, raw exception messages are included only when `DEBUG=true`; unhandled exceptions are always logged. Production also disables Swagger UI, ReDoc, and the OpenAPI schema. Supply deployment database credentials through the environment and configure `CORS_ORIGINS` as a JSON list of allowed browser origins.

## Project layout

| Path | Purpose |
| --- | --- |
| `app/main.py` | Application factory, lifespan, and middleware wiring. |
| `app/agent/` | Intake, scope resolution, clarification, graph and checkpoint lifecycle. |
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
