# Research Agent — Backend

The backend service for the Research Agent. It provides the API, persistence, and operational foundation for research workflows: accepting research requests, storing research runs and their findings, and serving results to the frontend.

The research graph runs independently of FastAPI. It can stop for clarification and resume from PostgreSQL. The API currently exposes operational endpoints only.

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

### Local PostgreSQL authentication

On the development host, `pg-local` already occupied port 5432 and rejected the project's test credentials. The project's existing Compose service passed the database tests on 55432. Check `docker compose ps db` and `docker ps` before changing credentials. To use that separate loopback port, update these three values in the local ignored `.env` and run `make db` before `make check`.

```dotenv
POSTGRES_HOST_PORT=55432
DATABASE_URL=postgresql+asyncpg://app:app@127.0.0.1:55432/app
TEST_DATABASE_URL=postgresql+asyncpg://app:app@127.0.0.1:55432/app_test
```

Leave the two container URLs on port 5432. Shell exports take precedence over the file. Existing volumes keep their original credentials. No database reset or volume deletion is needed.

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

With only the extractor configured, a clear scope finishes at the `plan` boundary. A terminal problem finishes at `stop`. A pause contains a token, expiry, and one or two questions with no preselected answers. Keep the thread ID. After a restart, reopen the graph with the same database and market configuration and read the saved pause without sending the input again.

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

## Search and evidence collection

Supplying both a tool selector and a jobs provider extends the same graph beyond intake. The graph can pause and resume using the entry points above. Reopen it with the same providers, markets and limits when resuming. Omitting both dependencies keeps the intake-only path available. Credentials alone never start a search.

### Offline verification

Run `make check` with the dedicated test database. The search tests use synthetic listings, HTTPX MockTransport and scripted LangChain messages. The integration test intercepts the Gemini SDK generation method so the real LangChain binding, argument conversion, tool invocation and adapter run offline. The PostgreSQL tests commit checkpoints, reopen a saver and simulate a connection loss.

### Explicit live wiring

Check account activation, permitted use, remaining quota and market coverage before enabling this path. Supply a verified `markets` mapping and a fresh `IntakeInput` as above. Set the three private credentials in your environment. Running the following example can spend both Gemini and Adzuna quota.

```python
import httpx

from app.agent.graph import open_graph, start
from app.core.config import get_settings
from app.providers.jobs.adzuna import Adzuna
from app.providers.llm.gemini import (
    gemini_analysis,
    gemini_composer,
    gemini_extractor,
    gemini_selector,
)

settings = get_settings()
key = settings.GEMINI_API_KEY
if not key or not settings.ADZUNA_APP_ID or not settings.ADZUNA_APP_KEY:
    raise ValueError("Missing research credentials")

async with httpx.AsyncClient(trust_env=False) as client:
    jobs = Adzuna(client, settings.ADZUNA_APP_ID, settings.ADZUNA_APP_KEY)
    async with open_graph(
        settings,
        gemini_extractor(key),
        markets=markets,
        jobs=jobs,
        select=gemini_selector(key),
        analyse=gemini_analysis(key),
        compose=gemini_composer(key),
    ) as graph:
        snapshot = await start(graph, initial)
```

**Quota.** The pending account has a reported 25 test calls. The default `JOBS_MAX_REQUESTS=1` permits one HTTP attempt per run, including retries. This deliberately limits collection during activation. It cannot enforce remaining account quota across runs. `JOBS_PAGE_SIZE=20` follows a published example. Raise either setting only after checking the account and paging behaviour. The full local policy permits 24 logical pages, 600 inspected rows and 26 HTTP attempts, including at most two retries overall and one per page. Pass an explicit `SearchLimits` to either graph constructor to override the environment profile, including tighter page, row or retry bounds. The 50-row limit is a local ceiling used in tests.

### Evidence contract

1. Planning freezes the resolved scope, UTC reference time, target (default 100, range 1–300), limits and up to two reviewed equivalent titles from intake. Unrecognised alternatives are dropped. No planning model call is needed.
2. Gemini receives the remaining choices, constraints and aggregate history. It must return one `search_jobs(query, country, where, days)` call. The graph validates the exact title, country, locality (empty for a country search) and current window before dispatch. One corrective attempt is allowed. No accumulated ads or raw error messages enter selection prompts.
3. Fetch works on a private copy of the candidate ledger. The adapter requests numbered pages over HTTPS. Local filters check complete title phrases, area, explicit region, seniority, positive skill and work-mode cues and UTC dates. Unknown hard requirements fail closed. Stable provider IDs, permitted canonical links and complete fingerprints identify duplicates. Conflicting pay is suppressed. The graph commits one bounded fetch result and installs it in the filter node.
4. A productive query continues until target, cap, failure or budget. A valid empty page exhausts it. A repeated fingerprint or two consecutive nonempty pages with no eligible gain stall it. Short pages alone do not end a search. Expansion rechecks older candidates at 45 and 60 days before choosing another title. Local date changes never restart an exhausted sequence. A date-limited stall may continue only at an unseen page.
5. Read `snapshot.values["route"]` after checking for a pause. At `analysis_ready`, use only the ordered `eligible_ids` to look up `candidates`. The ledger also contains rejected rows for audit and widening. `stats` reconciles raw rows with skipped, malformed, duplicate, excluded, overflow and retained counts. Exclusion reasons may overlap. `attempts` records historical gains, promotions, page fingerprints and failures. Check `stop_reason` and `warnings` before using a partial sample. `no_evidence` requires a completed valid search. At `stop`, inspect `problem`. Omitting the analyser preserves this collection-only boundary.

Use `start` and `resume` for synchronous durability and the 64-step recursion limit. A run has 480 active seconds, with the last 10 reserved for finalization. Human wait time is excluded. Saver errors propagate to the caller. A failed invocation gives no assurance that in-flight pages were saved. Inspect the latest committed thread after reconnecting. Resume only a validated pending clarification. Never replay a fetch or restart the same input to reconstruct an uncertain run. The tool does not checkpoint individual pages.

## Analysis and report generation

Inject `analyse` and optionally `compose` as shown above. Both take the prepared messages and a model ID. The workflow continues from the existing search finish node. No API or application tables are involved.

1. **Partition** freezes sorted eligible IDs in `BatchRef` records. Each references at most 20 ads. Each encoded row fits 4,000 UTF-8 bytes, with 16,000 bytes reserved for the template in a 96,000-byte envelope. The tighter 20,000 estimated input token ceiling includes the schema and correction. Until calibrated, each serialized byte reserves one token plus envelope headroom. Long descriptions use separate passages with source offsets. The Adzuna adapter retains up to 8,192 cleaned characters and flags source clipping separately.
2. **Analyse** visits the batches serially. `analyse_batch` sees only its assigned postings. Gemini returns literal spans. Python checks membership and quotes, removes unsupported skills and gives each ID one outcome. A failed correction can salvage individually valid rows. Complete failure with a positive sample produces `ANALYSIS_FAILED` or `BUDGET_EXHAUSTED`. A completed search with zero eligible ads produces `NoEvidence` without either model turn.
3. **Merge** checks exact coverage before computing the global statistics. The four counts are eligible ads (N), validated rows (A), verified disclosures (D) and comparable observations (C). Skills use A. Demand and reliable structured salary fields still use the eligible set after a partial failure. A provider amount needs an explicit non-prediction flag for disclosure. Adzuna units remain unverified. A literal salary expression may independently qualify. The English parser deliberately omits unclear units, ambiguous ranges and unsupported periods from C. Only same-currency exact amounts and closed ranges enter the annual distribution. The guidance band requires at least five observations and unequal quartiles.
4. **Report** asks Gemini to order fact IDs and break supported ties. Python supplies all values and sentences. If the composer is omitted, invalid or unavailable, the run notes flag deterministic ordering. The hiring outlook compares two seven-day slices of advertising activity. Unknown ordering at the target yields a Low-confidence neutral planning assumption. The outlook cannot establish candidate scarcity.

After `start` or `resume`, inspect the terminal snapshot. For a brief or a genuine zero, use the same canonical object for both formats.

```python
state = snapshot.values
if state.get("result"):
    document = state["result"].model_dump_json(indent=2)
    markdown = state["markdown"]
if state.get("route") == "brief":
    fact = state["facts"].index["pay"]
    for eid in fact.support_ids:
        posting = state["candidates"][eid]  # source, dates, page and retrieval time
        conversion = state["facts"].pay[eid]  # bounds, factor and annual observation
```

The private index also records denominator IDs, method, confidence and reasons. For a skill, follow its fact ID to matching IDs, then find their literal spans under `state["outcomes"][batch_id].rows[eid]`. Keep the evidence private. The analysis loop commits its outcomes together at the node boundary. On a saver exception, abort and inspect the latest committed thread. A partial write cannot authorize replay of a generation or fetch.

### Gemini limits

The default limiter is shared in one process across all four operations and both models. Use one process per project or budget separately for external traffic. Before live use, verify project capacity and rights and lower the `GEMINI_*` limits in `.env.example` as needed. Set `GEMINI_DAILY_USED` to the project count already spent on the current Pacific day at every startup. Zero assumes a fresh allowance. The process cannot discover other clients' use or recover project usage after restart. With unknown recent traffic, the first minute starts empty of dispatches.

The local ceiling is 12 requests and 200,000 input tokens per rolling minute and 400 requests per provider day. A run allows 40 attempts and 800,000 reserved input tokens including corrections. The adapter configures one SDK attempt. Timeout and transient failures get at most one retry within the same budget. Malformed output gets at most one correction on the primary, or on the fallback only with explicit `fallback_verified=True`. Both paths respect provider backoff. Quota waits use active time. Attempts are clipped to 35 seconds and the last 10 active seconds are reserved for finalization.

Run `uv run --locked pytest tests/test_market.py tests/test_statistics.py tests/test_budget.py` for offline Feature 04 cases including FIVE, LARGE, the mocked Gemini SDK, virtual quota clocks, PostgreSQL restoration and disconnects. `make check` includes the earlier feature tests too.

### Provider verification and limitations

Reviewed the [Adzuna overview](https://developer.adzuna.com/overview), [listings examples](https://developer.adzuna.com/docs/search), [interactive reference](https://developer.adzuna.com/activedocs) and [terms](https://developer.adzuna.com/docs/terms_of_service). The examples document query credentials, `what`, `where`, `results_per_page`, a numbered endpoint, a results array and description snippets. The adapter requests JSON, ignores provider totals, disables redirects, caps the response at 2 MiB and uses local dates. It never follows advert links.

No live account calls were made for this feature. India and US support, actual maximum page size, continuity and ranking, server date filters, creation versus indexing dates, link availability, salary units and prediction semantics remain unverified. The local window uses the reported creation timestamp as a proxy. Conservative aliases, short snippets, missing or ambiguous area fields and reposts can reduce recall or leave duplicates. Jobs quota remains per-run. The Gemini limiter is process-local. Gemini access, capacity and live tool selection still need a controlled check.

Before storing real observations, processing snippets with a model or publishing samples, verify the applicable rights, retention rules and attribution requirements separately. Where applicable, credit [The Adzuna API](https://www.adzuna.co.uk/). Individual advert display has additional requirements. Keep private checkpoints and credentials out of public examples.

## Application database

Use `app.db.base.Base` for mapped classes and import each class in `app/db/models/__init__.py` so Alembic can discover it. Use `get_db` for an async session and commit writes explicitly where the unit of work completes.

## Configuration

Settings are loaded from `.env` or the process environment by `app/core/config.py`. `DATABASE_URL` and `TEST_DATABASE_URL` must use the `postgresql+asyncpg://` driver, and `TEST_DATABASE_URL` must name a dedicated test database. Readiness checks have a bounded database deadline controlled by `DB_HEALTHCHECK_TIMEOUT_SECONDS` (2 seconds by default).

The API accepts an incoming `X-Request-ID` of 1–128 ASCII letters, digits, periods, underscores, or hyphens and generates a UUID4 for missing or invalid values. The request ID appears in logs, response headers, and error envelopes. Configure `APP_ENV=staging` or `APP_ENV=prod` for structured JSON logs and generic responses to unhandled exceptions. Locally, raw exception messages are included only when `DEBUG=true`; unhandled exceptions are always logged. Production also disables Swagger UI, ReDoc, and the OpenAPI schema. Supply deployment database credentials through the environment and configure `CORS_ORIGINS` as a JSON list of allowed browser origins.

## Project layout

| Path | Purpose |
| --- | --- |
| `app/main.py` | Application factory, lifespan, and middleware wiring. |
| `app/agent/` | Intake, clarification, search, evidence, analysis, reports and checkpoints. |
| `app/providers/` | Gemini and Adzuna integrations. |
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
