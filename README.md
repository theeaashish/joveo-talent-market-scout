# Talent Market Scout Agent

A recruiter deciding how to advertise a role needs to know who else is hiring, which skills appear in similar adverts and whether enough employers publish pay to support a salary range. Scout turns a hiring request into a dated brief with counts, confidence labels and links from each finding to its supporting postings in the app.

## Sample runs

Both examples used Gemini and [The Adzuna API](https://www.adzuna.co.uk/) on 14 December 2026. You can read them without credentials.

| Request | Route | Final brief |
| --- | --- | --- |
| [Software engineers in Bengaluru](samples/clear/request.json) | No clarification. Analysed 115 postings over 30 days. | [Markdown](samples/clear/brief.md) · [JSON](samples/clear/brief.json) |
| [Engineering job in Pune](samples/ambiguous/request.json) | [One clarification](samples/ambiguous/clarification.json) narrowed the role to Software Engineer. The same thread resumed and analysed 104 postings over 45 days. | [Markdown](samples/ambiguous/brief.md) · [JSON](samples/ambiguous/brief.json) |

Both briefs withhold the salary band because the disclosed amounts lacked verified units. See [how the samples were checked](samples/README.md) and the [one-page architecture write-up](WRITEUP.md).

## How it works

Next.js proxies requests to FastAPI using a server-side bearer token. FastAPI queues each run in PostgreSQL. A single worker runs the graph independently of the browser. The UI follows progress over AG-UI server-sent events and can fall back to polling. History reopens retained reports. An owner can explicitly save or clear a currency preference in the LangGraph Store.

```mermaid
flowchart TD
    S([START]) --> I{intake}
    I -->|ambiguous| C[clarify]
    C -->|resume with answers| I
    I -->|resolved| P[plan]
    I -->|cannot resolve| X[stop]
    P -->|valid| Q{choose}
    P -->|invalid| X
    Q -->|validated tool call| F[fetch]
    Q -->|no valid call| D{finish}
    F --> K{filter}
    K -.->|declared by shared router| Q
    K -->|below target and can widen| B{broaden}
    B -->|widen again locally| B
    B -->|query available within budget| Q
    K -->|target or stop condition| D
    B -->|target or stop condition| D
    D -->|usable postings| T[partition]
    D -->|completed empty search| Z[empty]
    D -->|failure without evidence| E([END])
    T --> A[analyse] --> M{merge}
    T -->|invalid partition| X
    M -->|unusable analysis| X
    M -->|validated facts| R[report]
    R --> E
    Z --> E
    X --> E
```

- **Clarification.** Intake combines prose, structured fields and saved defaults. Only unresolved requests that can be clarified reach `interrupt()`. The UI posts answers to `/api/v1/runs/{id}/resume`. The worker verifies the saved checkpoint and calls `Command(resume=...)` with the original run UUID as the LangGraph thread ID.
- **Collection.** Gemini selects a LangChain `search_jobs` tool call within the plan. The tool pages through Adzuna results, deduplicates and checks eligibility locally. The dotted edge is declared by the shared router. In practice, only `broaden` can return to `choose` after a local recheck with budget remaining. Widening from 30 to 45 to 60 days preserves location and required skills.
- **Analysis.** Gemini extracts evidence in serial batches of up to 20 postings. Python counts each skill once per posting and calculates pay quartiles across comparable observations. Gemini selects the order of verified findings. One Pydantic result supplies JSON and Markdown.

## Repository

| Path | Contents |
| --- | --- |
| [backend/app/agent/](backend/app/agent/) | LangGraph [graph](backend/app/agent/graph.py), [typed state](backend/app/agent/state.py), prompts, evidence, statistics and rendering |
| [backend/app/providers/](backend/app/providers/) · [backend/app/modules/](backend/app/modules/) | Gemini and Adzuna adapters, FastAPI routes, worker, history and preferences |
| [backend/alembic/](backend/alembic/) · [backend/tests/](backend/tests/) | SQLAlchemy migrations and pytest suite |
| [frontend/src/](frontend/src/) · [frontend/tests/](frontend/tests/) | Next.js 16, React 19, TypeScript, TanStack Query, Zod and Bun tests |
| [samples/](samples/) | Original requests, clarification and completed briefs |

## Run locally

Use Python 3.12, uv, Make, Docker with Compose v2, Node.js 24, Bun 1.4.0 and OpenSSL. The first frontend compilation fetches Inter from Google Fonts. Keep both servers on loopback. **Anyone who can reach the Next.js server can use its configured account and spend provider quota.**

### 1. Install dependencies

From the repository root on a fresh checkout, run the following once. Preserve any existing local environment files.

```sh
(cd backend && cp .env.example .env && make install)
(cd frontend && cp .env.example .env.local && bun install --frozen-lockfile)
openssl rand -hex 32
openssl rand -hex 32
```

### 2. Configure the two servers

Obtain a [Gemini API key](https://aistudio.google.com/apikey) with access to `gemini-3.5-flash-lite` and an [Adzuna developer account](https://developer.adzuna.com/). Check account quotas and permissions for processing and retaining data before running research. Use public hiring criteria only.

Edit `backend/.env`, the local copy of the [backend example](backend/.env.example). Uncomment the settings you fill in.

| Setting | Value |
| --- | --- |
| `DATABASE_URL`, `TEST_DATABASE_URL` | Keep the Compose defaults for separate `app` and `app_test` databases. [Port conflict instructions](backend/README.md#local-postgresql-authentication) |
| `API_TOKENS` | Replace the empty mapping with `API_TOKENS='{"reviewer":"<first generated value>"}'`, replacing the entire placeholder. |
| `CURSOR_SIGNING_KEY` | Use the second generated value. Keep it private and stable. |
| `GEMINI_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Enter the provider credentials here only. |
| `PAUSE_TTL_HOURS`, `HISTORY_TTL_HOURS` | Explicit positive integers for pending answers and finished runs. Choose durations allowed by your providers. |

In `frontend/.env.local`, keep `BACKEND_API_URL=http://127.0.0.1:8000` and set `BACKEND_API_TOKEN` to the **first generated value alone**. See the [frontend example](frontend/.env.example). Never use a `NEXT_PUBLIC_` prefix for these settings.

The defaults allow **one Adzuna request of 20 rows** against a target of 100. Both samples used `JOBS_MAX_REQUESTS=6` and `JOBS_PAGE_SIZE=50`. Raise limits only within your allowance. Set `GEMINI_DAILY_USED` to prior project usage on startup and adjust [local limits](backend/README.md#optional-configuration) to your quota. The first Gemini call can wait up to a minute after startup.

### 3. Start the database and API

In one terminal from the repository root, run these commands in order.

```sh
cd backend
make db
make upgrade
make checkpoints
make dev
```

Compose starts PostgreSQL 17 and creates both databases on first initialization. Alembic migrates application tables. The repeatable checkpoint command sets up the separate LangGraph saver and Store schema. Run one API worker per database.

### 4. Start the UI

In a second terminal from the repository root, run the frontend.

```sh
cd frontend
bun run dev --hostname 127.0.0.1
```

Open the [dashboard](http://127.0.0.1:3000/dashboard) or [FastAPI docs](http://127.0.0.1:8000/docs). These read-only checks should return HTTP 200 without spending provider quota.

```sh
curl -fsS http://127.0.0.1:8000/health/ready
curl -fsS 'http://127.0.0.1:3000/api/v1/runs?limit=1'
```

Submit a request on the dashboard to run live research. See the [HTTP walkthrough](backend/README.md#research-over-http) for the equivalent create, resume, result and evidence calls.

## Verification

Run from the repository root with PostgreSQL up. Stop the frontend dev server before building. Tests use scripted providers and synthetic data. The backend suite creates and drops tables in the **dedicated test database**.

```sh
(cd backend && make check && make migrate-check)
(cd frontend && bun run format:check && bun run lint && bun run typecheck && bun test && bun run build)
```

`make check` runs Ruff lint and format checks, Pyright and pytest. `make migrate-check` applies pending migrations and checks for schema drift. See the [backend guide](backend/README.md) and [frontend guide](frontend/README.md) for more detail.

## Limits and trade-offs

- Live searches cover India and the US through one source. Ranking, reposts, partial descriptions and strict matching can bias counts. A posting may represent several vacancies.
- Pay disclosure and comparable pay are separate. There is no currency conversion. A recommended band requires at least five comparable observations and distinct quartiles.
- Hiring outlook estimates competition from advertising activity. It cannot establish candidate supply or time to hire. Sparse or interrupted searches carry warnings, and an inconclusive outlook is labelled as a planning assumption.
- One worker and serial analysis simplify quota accounting but limit throughput. Pauses survive restarts. Interrupted in-flight work fails explicitly to avoid replaying potentially billable calls.
