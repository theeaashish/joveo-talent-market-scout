# Research Agent — Backend

FastAPI accepts research and serves stored results. One worker runs the research graph for the lifetime of the API process. A browser can disconnect while the graph works or waits for clarification.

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
make checkpoints
```

For the HTTP service, uncomment and fill in `GEMINI_API_KEY`, `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` in the ignored `.env`. Generate a local bearer token with `openssl rand -hex 32`. Set `API_TOKENS='{"reviewer":"<paste the generated token here>"}'`. Use stable, nonempty owner IDs without periods or NUL bytes for LangGraph namespaces. Each ID needs a different secret. Set the same bearer value in the [Next.js server configuration](../frontend/README.md#local-setup). Use a separate local database for automated tests.

Generate a separate `CURSOR_SIGNING_KEY` with `openssl rand -hex 32` and keep it stable across restarts. Set positive `HISTORY_TTL_HOURS` and `PAUSE_TTL_HOURS` in the same file after verifying that the provider permits durable processing, model use and history. Configure `PROVIDER_TTL_HOURS` when a stricter source deadline applies. Leave time for processing, purge retries, outages and backup deletion. Avoid live use if those requirements cannot be met.

Run `make dev` with **one Uvicorn process**. The API is served at `http://127.0.0.1:8000` and the OpenAPI documentation at `http://127.0.0.1:8000/docs`.

For the containerized API, configure the same private credentials. Bootstrap the database before starting the service.

```sh
make db
docker compose build api
docker compose run --rm api alembic upgrade head
docker compose run --rm api python -m app.agent.checkpoints
make up
```

`make down` stops the containers while retaining database data. Both workflows use the same application code. The host workflow uses the loopback database URLs in `.env`; Compose overrides them with the corresponding `COMPOSE_*` URLs, which point to the `db` service.

### Local PostgreSQL authentication

If another server owns port 5432, choose a free host port. Set all three values in the ignored `.env` before running `make db`, migrations or tests. For example, use port 55432 as shown below.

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
| `GET /health/ready` | Checks PostgreSQL and worker health. Returns `503` if either fails. |
| `GET /docs` | Opens the OpenAPI documentation locally. |

### Research over HTTP

For offline verification use `make check` and `make migrate-check`. The integration tests use scripted providers with real PostgreSQL. **The following POST requests use live quota.** Check provider eligibility, rights and remaining allowance before submitting. The initial market profiles cover India and the US. Use public hiring criteria only.

Set `TOKEN` in your shell to the private reviewer token. Use a new key for each investigation. Reuse the same key and exact input on a timeout or ambiguous response.

```sh
base=http://127.0.0.1:8000/api/v1/runs
auth="Authorization: Bearer $TOKEN"
key=$(openssl rand -hex 16)
curl -i -H "$auth" -H "Idempotency-Key: $key" \
  --json '{"request_text":"Engineer in Texas"}' "$base"
```

For retries reuse `$key` from the first request. Copy the UUID from the response into `RUN_ID`. Poll every one or two seconds while queued or running. If the status is `awaiting_clarification`, use the actual pause ID and answer exactly the question IDs returned. For example, if asked for the discipline and city, set `PAUSE_ID` and submit both answers.

```sh
run="$base/$RUN_ID"
curl -H "$auth" "$run"
curl -i -H "$auth" --json "{
  \"kind\":\"clarification\", \"pause_id\":\"$PAUSE_ID\",
  \"answers\":{\"q1\":\"Civil engineer\",\"q2\":\"Austin, Texas, US\"}
}" "$run/resume"
```

After `completed`, fetch the stored output. Replace the example skill ID with one from the report.

```sh
curl -H "$auth" "$run/result"
curl -H "$auth" "$run/result?format=markdown"
curl -H "$auth" "$run/evidence?limit=20"
curl -H "$auth" "$run/evidence?fact_id=skill.python&set=support"
```

- Creation accepts prose or structured fields such as `{"role":"Data Analyst","location":"Austin, US"}`. The default target is 100, with a range of 1–300. Omit `review_plan` or use false. Plan review is disabled.
- Both POSTs commit before returning 202. An identical replay returns 200 with the current run. Creation also returns a relative `Location`. Field presence matters, even for explicit defaults. A changed body for a used key or pause returns 409. Invalid answers return 422 and leave the pause open.
- The bearer credential determines ownership. Missing or invalid credentials return 401. Foreign, expired or missing runs return 404. An unavailable result returns 409. New starts are limited to three queued and five open runs per owner. A 429 includes `Retry-After`. Resumes and replays remain available at capacity.
- Evidence defaults to ID order. Use `order=relevance` to rank by matched skill count, with ID order for ties. Required skills filter the sample. Preferred skills affect ranking only. Use `set=base` for a fact's denominator or omit `fact_id` for all retained postings. Pass `next_cursor` as `cursor` with the same filters. The page size is 1–100. Reads never contact providers. Failed runs expose a safe `problem` on the status resource.

### Memory, history and progress

All routes below use the same bearer header. Query parameters never carry credentials. For a browser, use a streaming fetch through an authenticated backend that keeps the local token private.

| Endpoint | Contract |
| --- | --- |
| `GET /api/v1/preferences` | 200 with `{"currency":null}` or the saved currency. |
| `PUT /api/v1/preferences` | Accepts only `{"currency":"INR"}` with a valid uppercase ISO code. Returns 200 and the saved value. |
| `DELETE /api/v1/preferences` | 204 even if already absent. |
| `GET /api/v1/runs` | Optional `status`, `limit` (default 20, 1–100), `cursor`. Returns `items` and nullable `next_cursor`. Each summary includes ID, role, location, status, result kind and timestamps. Unresolved fields can be null. |
| `GET /api/v1/runs/{id}/stream` | Read-only AG-UI events over `text/event-stream`. Connect again after a successful REST resume. |

Only explicit preference operations write to the owner’s LangGraph Store record. New starts freeze its value. Current request currency wins, followed by memory and market currency. Store failures return 503 on preference endpoints. A new run can continue with a `PREFERENCES_UNAVAILABLE` warning. Replays use the original snapshot.

History uses descending creation time and UUID. Evidence defaults to ascending evidence ID. Both cursors authenticate the position, owner, resource, filters and sort using HMAC-SHA256. Treat tokens as opaque. Changing page size is allowed. Invalid or mismatched tokens return 422. Key rotation invalidates outstanding cursors.

The [AG-UI lifecycle](https://docs.ag-ui.com/concepts/events) starts with `RUN_STARTED`. The research ID is the thread ID. Each accepted resume gets a new execution ID. Each connection receives a current `STATE_SNAPSHOT` and a `CUSTOM` event named `research.<status>`, repeated on observed changes. Stages are `intake`, `plan`, `search`, `analysis`, `report` and `finished`. The observer checks committed rows every 500 ms. Short transitions may coalesce. Idle connections receive SSE comment heartbeats every 15 seconds. Activity changes trigger a separate `ACTIVITY_SNAPSHOT` independently of stage changes.

- On clarification, the snapshot includes the public questions. `RUN_FINISHED` carries an interrupt outcome with the pause ID. Submit answers to the REST resume endpoint.
- On completion, `RUN_FINISHED` carries a success outcome. Read the report from the result endpoint.
- On failure, `RUN_ERROR` closes the stream. Check REST status to distinguish research failure from a lost observation. Disconnects leave execution alone.

### Persistent activity timeline

Read `activities` from `GET /api/v1/runs/{id}` to reopen an investigation. Create and resume return the same run view. History summaries omit this field. The owner and expiry checks apply to both the status and stream endpoints. Cleanup removes activities with the run. Rows predating migration `b381cc24a611` start with an empty array. The server never reconstructs activity from private checkpoints.

On every connection the server sends a full [AG-UI activity snapshot](https://docs.ag-ui.com/sdk/python/core/events) after `RUN_STARTED`, including when the list is empty. Replace the content for the stable message ID on each snapshot. For example, an intake in progress could produce this SSE frame.

```text
data: {"type":"ACTIVITY_SNAPSHOT","messageId":"research-activity-59acba18-b209-43e1-bb95-7517dca68c2c","activityType":"research.timeline","replace":true,"content":{"activities":[{"sequence":1,"timestamp":"2026-12-13T07:00:00Z","kind":"intake_started","payload":{"turn":1}}]}}

```

Order by positive `sequence` across all executions of a thread. The UTC timestamp records when the observation was appended. Payloads are closed objects. Counts are nonnegative integers. Turns, pages, model calls and batches start at one. Days are the local 30, 45 or 60 day eligibility window.

| Kind | Payload fields and meaning |
| --- | --- |
| `intake_started` | `turn` for the current assessment |
| `clarification_requested`, `answers_accepted` | `turn`, `questions` count. The state snapshot carries the questions. |
| `scope_resolved` | Public `role`, `location`, two-letter `country`, `target` |
| `planning_started`, `statistics_started`, `report_started`, `report_fallback` | Empty object. Statistics covers compensation, demand and skills. Fallback selects deterministic report ordering. |
| `query_selected` | Validated tool arguments `query`, `country`, `where` (empty for national scope), `days` |
| `search_broadened` | New `days`, `reason=below_target`, previous `eligible` count and locally `promoted` count. A new query is only reported if selected. |
| `fetch_started`, `fetch_retry`, `fetch_failed` | `days`, `page`. A failed page may still leave usable earlier results. |
| `fetch_wait` | `days`, `page`, planned `seconds`, `reason` of `rate_limit` or `transient` |
| `page_filtered` | `days`, `page`, page `raw` and `duplicates`, cumulative unique relevant `eligible` |
| `search_finished` | Cumulative `raw`, `duplicates`, `eligible` with a stop `reason` and potentially overlapping `exclusions` counts |
| `analysis_started` | `postings` and `batches` from the actual partition |
| `batch_finished` | `batch`, validated `analysed`, `failed` and `skipped` counts for that batch |
| `quota_wait` | Model `call` and first planned wait in `seconds` for that call |
| `model_attempt_failed` | `call` and `reason` of `transient`, `unavailable` or `invalid_output` |
| `model_retry` | New `call` after quota reservation |
| `completed` | `result_kind` of `brief` or `no_evidence` |
| `failed` | Public problem `code` |

**Example journeys.** Each activity snapshot below contains the full retained prefix. Polls can combine several new entries. State changes also send the existing custom status event.

```text
Clear request
RUN_STARTED → ACTIVITY_SNAPSHOT [] → STATE_SNAPSHOT → CUSTOM research.queued
ACTIVITY_SNAPSHOT through query_selected → STATE_SNAPSHOT → CUSTOM research.running
ACTIVITY_SNAPSHOT through page_filtered
ACTIVITY_SNAPSHOT through batch_finished → STATE_SNAPSHOT → CUSTOM research.running
ACTIVITY_SNAPSHOT through completed → STATE_SNAPSHOT → CUSTOM research.completed
RUN_FINISHED (success)

Ambiguous request
RUN_STARTED → ACTIVITY_SNAPSHOT through intake_started → STATE_SNAPSHOT → CUSTOM research.running
ACTIVITY_SNAPSHOT through clarification_requested → STATE_SNAPSHOT → CUSTOM research.awaiting_clarification
RUN_FINISHED (interrupt)
POST resume, then reconnect with the same research ID
RUN_STARTED (new runId) → ACTIVITY_SNAPSHOT through answers_accepted → STATE_SNAPSHOT → CUSTOM research.queued
ACTIVITY_SNAPSHOT through intake_started (turn 2) → STATE_SNAPSHOT → CUSTOM research.running
… → ACTIVITY_SNAPSHOT through completed → STATE_SNAPSHOT → CUSTOM research.completed
RUN_FINISHED (success)
```

**Storage and delivery.** The worker locks the matching running action for each short append. Pause, accepted reply, failure and completion entries share their respective state transactions. Completion also shares the report insert. A failed report transaction leaves no success entry. The replayable clarification node has no observer side effects. Duplicate kinds are suppressed by turn, window/page, batch or model call within the retained history. Serial batch numbers also suppress replay of evicted batches.

PostgreSQL bounds `research_runs.activities` to 128 entries and 64 KiB of JSONB text. Public text fields are bounded to 120 characters. At capacity the oldest page, fetch start/retry/wait, batch or model detail is evicted first. Sequence gaps indicate truncation. Summary, clarification and lifecycle entries survive. The byte constraint guards against oversized writes. Changing payload bounds requires reviewing this limit.

The [LangGraph streaming modes](https://docs.langchain.com/oss/python/langgraph/streaming) expose live updates. The awaited observer lets the worker commit inside long nodes before continuing with another provider call. It uses invocation-local context outside the saver and keeps synchronous checkpoint durability. No extra model calls are made. The cost is an additional short transaction per observation and full snapshot bandwidth. The read-only poller uses AG-UI 1.0.0 `ActivitySnapshotEvent` and `EventEncoder`. Polling can miss phase boundaries and the graph retains no public tool-call IDs or argument stream, so the adapter does not synthesize step pairs or tool calls. Reconnect for the latest snapshot. There is no SSE cursor or patch stream.

### Execution and recovery

Alembic owns `research_runs` and `research_reports`. The first stores the request, pending action, progress, pause and answer receipts. The second stores one validated result, its Markdown and a private evidence index. Report insertion and the guarded completion update commit together. LangGraph owns checkpoints in the separate `langgraph` schema. The server UUID is also the thread ID.

A dedicated PostgreSQL session holds an advisory lock. A second worker fails startup. The consumer claims the oldest queued action in a short transaction, releases it before provider work, and saves a pause, a result or a safe failure. An accepted resume must match the original saved interrupt. A missing or incompatible checkpoint yields `RECOVERY_REQUIRED`.

New starts and resumes return 503 when the worker has stopped. Idempotent replays and reads remain available. After a terminal commit the worker removes redundant checkpoints. Startup, idle polls and post-execution passes retry outstanding cleanup in batches of 50. Expired rows become unreadable immediately. Cleanup locks and marks them, deletes thread data and then deletes the run with its report. Unexpired pauses retain their checkpoints. Preferences have an independent lifetime. Physical removal requires a running service and a working database. Arrange separate offline and backup enforcement for strict deadlines.

Shutdown allows ten seconds for active work. On lock loss, a worker fault or an uncertain projection commit, readiness fails. Restart the process to acquire a fresh lock. Queued work continues, pauses retain their tokens, and committed results stay readable. Stranded running work becomes `EXECUTION_INTERRUPTED` because external calls may already have happened. Inspect the failure before submitting a new key. There is no automatic mid-call replay.


## Persistent intake and clarification

Run `make upgrade` followed by `make checkpoints` before opening a persistent graph. The second command creates the restricted `langgraph` schema and applies both saver and Store package migrations. It is safe to repeat after upgrades. Alembic owns the application schema separately. The HTTP service requires explicit retention settings. Direct `build_graph` calls have no pause deadline unless one is supplied.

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

Serialize calls for each thread. Idle time counts only toward the saved pause expiry. Expired pauses are rejected on inspection and resume. The HTTP service serializes conflicting answers. Physical cleanup is deferred. Run `uv run --locked pytest tests/test_clarification.py` to exercise the graph offline with scripted model turns and a fresh-process PostgreSQL restart test.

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

**Quota.** Defaults allow one HTTP attempt per run (`JOBS_MAX_REQUESTS=1`) with up to 20 results (`JOBS_PAGE_SIZE=20`). Retries count against this limit. The adapter cannot discover your remaining allowance across runs. The [saved examples](../samples/README.md) used a cap of six attempts and a page size of 50. Check your account before raising either limit. The full local policy permits 24 logical pages, 600 inspected rows and 26 HTTP attempts, including at most two retries overall and one per page. Pass an explicit `SearchLimits` to either graph constructor to override the environment profile, including tighter page, row or retry bounds. The local page size ceiling is 50.

When Adzuna returns a server error without a retry delay, the agent waits 2–4 seconds before the permitted retry. Provider-specified delays take precedence. The `Query pagination completed` log records request counts and exclusion counts per attempt. Missing skill counts are grouped under `skill` so logs omit the skill names. A posting can fail multiple checks.

### Evidence contract

1. Intake checks the extracted text against the request before normalizing occupational phrases. For example, “software engineering jobs” becomes “software engineer”. Silicon Valley (including “Sillicon Valley”) prompts for a city. Planning freezes the resolved scope, UTC reference time, target (default 100, range 1–300), limits and up to two equivalent titles. A reviewed alias such as “software developer” can supplement validated model suggestions. Both titles match locally even with a single request. Additional provider queries and retries require remaining quota.
2. Gemini receives the remaining choices, constraints and aggregate history. It must return one `search_jobs(query, country, where, days)` call. The graph validates the exact title, country, locality (empty for a country search) and current window before dispatch. One corrective attempt is allowed. No accumulated ads or raw error messages enter selection prompts.
3. Fetch works on a private copy of the candidate ledger. The adapter requests numbered pages over HTTPS. Local filters check complete title phrases, area, explicit region, seniority, positive skill and work-mode cues and UTC dates. Unknown hard requirements fail closed. Stable provider IDs, permitted canonical links and complete fingerprints identify duplicates. Conflicting pay is suppressed. The graph commits one bounded fetch result and installs it in the filter node.
4. A productive query continues until target, cap, failure or budget. A valid empty page exhausts it. A repeated fingerprint or two consecutive nonempty pages with no eligible gain stall it. Short pages alone do not end a search. Expansion rechecks older candidates at 45 and 60 days before choosing another title. Local date changes never restart an exhausted sequence. A date-limited stall may continue only at an unseen page.
5. Read `snapshot.values["route"]` after checking for a pause. At `analysis_ready`, use only the ordered `eligible_ids` to look up `candidates`. The ledger also contains rejected rows for audit and widening. `stats` reconciles raw rows with skipped, malformed, duplicate, excluded, overflow and retained counts. Exclusion reasons may overlap. `attempts` records historical gains, promotions, page fingerprints and failures. Check `stop_reason` and `warnings` before using a partial sample. `no_evidence` requires a completed valid search. At `stop`, inspect `problem`. Omitting the analyser preserves this collection-only boundary.

Use `start` and `resume` for synchronous durability and the 64-step recursion limit. A run has 480 active seconds, with the last 10 reserved for finalization. Human wait time is excluded. Saver errors propagate to the caller. A failed invocation gives no assurance that in-flight pages were saved. Inspect the latest committed thread after reconnecting. Resume only a validated pending clarification. Never replay a fetch or restart the same input to reconstruct an uncertain run. The tool does not checkpoint individual pages.

## Analysis and report generation

Inject `analyse` and optionally `compose` as shown above. Both take the prepared messages and a model ID. The graph can continue from the search finish node independently of the HTTP layer. The API worker stores terminal results in the application tables.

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

### Confidence and hiring outlook

The [scoring policy](app/agent/metrics.py) checks both support and coverage. A frequent skill in five analysed snippets provides less evidence than the same skill in a well-covered sample. These are decision rules for a descriptive brief, without a statistical confidence interval. Each row lists the minimum requirements before warning adjustments. Below Medium, confidence is Low.

| Finding | High | Medium |
| --- | --- | --- |
| Volume or analysis coverage | 80 supporting postings | 25 supporting postings |
| Recency | 60 dated and 90% dated | 20 dated and 60% dated |
| Employer | 10 mentions and 90% with known employers | 3 mentions and 60% with known employers |
| Pay disclosure | 80 assessable and 90% assessable | 25 assessable and 60% assessable |
| Pay quartiles | 30 comparable and 40% comparable | 10 comparable and 15% comparable |
| Skill | 15 mentions, 60 analysed and 90% analysed | 5 mentions, 20 analysed and 60% analysed |

Coverage percentages use all eligible postings. A disclosure is assessable when pay is disclosed or its absence is verified. The disclosure rate is verified disclosures divided by all eligible postings. Missing snippets make this a lower bound. Skill frequencies use analysed postings as their denominator.

Applicable warnings cap High at Medium. A conflict, a required skill used as a filter or missing analysis forces affected findings to Low. The first reason code records the initial threshold, so a finding can show `SKILL_HIGH` alongside a final Medium label.

The outlook compares adverts aged up to seven days with those aged over seven through fourteen days. It considers how many recent employers are distinct and how concentrated their ads are. Sparse counts, weak date or employer coverage, unknown ordering at the target and interrupted searches trigger a Low-confidence Competitive planning assumption. With sufficient coverage, a large recent share and dispersed employers suggest Hard to fill. A small share and concentrated demand suggest Favourable. Other cases remain Competitive. Pay quality affects confidence only.

### Gemini limits

The HTTP worker uses `gemini-3.5-flash-lite` for intake, selection, analysis and composition. These operations share one process-local limiter. The alternate model path is disabled in the HTTP runtime. Use one process per project or budget separately for external traffic. Before live use, verify project capacity and rights and lower the `GEMINI_*` limits in your private `.env` as needed. Set `GEMINI_DAILY_USED` to the project count already spent on the current Pacific day at every startup. Zero assumes a fresh allowance. The process cannot discover other clients' use or recover project usage after restart. With unknown recent traffic, the first minute starts empty of dispatches.

The local ceiling is 12 requests and 200,000 input tokens per rolling minute and 400 requests per provider day. A run allows 40 attempts and 800,000 reserved input tokens including corrections. The adapter configures one SDK attempt. Timeout and transient failures get at most one retry within the same budget. Malformed output gets at most one correction on the primary, or on the fallback only with explicit `fallback_verified=True`. Both paths respect provider backoff. Quota waits use active time. Attempts are clipped to 35 seconds and the last 10 active seconds are reserved for finalization.

Run `uv run --locked pytest tests/test_market.py tests/test_statistics.py tests/test_budget.py` for offline coverage of small and large samples, the mocked Gemini SDK, virtual quota clocks, PostgreSQL restoration and disconnects. `make check` includes the full backend suite.

### Provider verification and limitations

The [Adzuna adapter](app/providers/jobs/adzuna.py) requests numbered pages of listings, ignores provider totals, disables redirects and caps each response at 2 MiB. It never follows advert links. Age is checked locally using the reported creation timestamp as a proxy. Missing, future and out-of-window dates are excluded. Short snippets, ambiguous areas and conservative aliases can reduce recall. Reposts can survive deduplication.

The HTTP runtime enables India and the US. The [two saved runs](../samples/README.md) demonstrate live Gemini tool selection and Adzuna collection in India. They do not establish completeness, provider ranking, page continuity, salary units or current account capacity.

Before storing real observations, processing snippets with a model or publishing samples, verify the applicable rights, retention rules and attribution requirements separately. Review the [Adzuna terms](https://developer.adzuna.com/docs/terms_of_service) and [Gemini terms](https://aistudio.google.com/docs/terms). Where applicable, credit [The Adzuna API](https://www.adzuna.co.uk/). Individual advert display has additional requirements. Keep private checkpoints and credentials out of public examples.

## Application database

Use `app.db.base.Base` for mapped classes and import each class in `app/db/models/__init__.py` so Alembic can discover it. Use `get_db` for an async session and commit writes explicitly where the unit of work completes.

## Optional configuration

The example file includes selected overrides as comments. These are local defaults. Check the applicable terms before retaining real data.

| Settings | Defaults |
| --- | --- |
| `JOBS_MAX_REQUESTS`, `JOBS_PAGE_SIZE` | 1 attempt and 20 rows. The conservative default cap can produce a partial result. Increase only after checking account headroom. |
| `GEMINI_RPM`, `GEMINI_TPM`, `GEMINI_RPD` | 12, 200000 and 400 across models |
| `GEMINI_DAILY_USED`, `GEMINI_RECENT_UNKNOWN` | 0 and true. Allow up to a minute before the first call. |
| `GEMINI_GENERATIONS`, `GEMINI_INPUT_LIMIT`, `GEMINI_RUN_TOKENS` | 40 attempts, 20000 reserved tokens per call and 800000 per run |
| `GEMINI_TIMEOUT_SECONDS`, `GEMINI_ACTIVE_SECONDS` | 35 per generation and 480 per run, excluding idle clarification time |
| `PAUSE_TTL_HOURS`, `HISTORY_TTL_HOURS` | Explicit positive values for live use. Pause time begins at interruption and history time at terminal projection. |
| `PROVIDER_TTL_HOURS` | Optional cap starting before the first search. Repeated rounds and recovery cannot extend it. |
| `CURSOR_SIGNING_KEY` | Required private random secret of at least 32 characters. |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_HEALTHCHECK_TIMEOUT_SECONDS` | 10, 20 and 2 |
| `LOG_LEVEL`, `LOG_FILE`, `LOG_TIMEZONE` | `INFO`, unset (stdout only) and `Asia/Kolkata` (`DD MMM YYYY, HH:mm:ss.SSS TZ` for readable logs; JSON stdout remains UTC) |
| `CORS_ORIGINS`, `CORS_ALLOW_CREDENTIALS` | `["http://localhost:3000"]` and true |

A daily Gemini refusal blocks the shared limiter until the provider day resets. Repeated transient rate limits stop subsequent batches and drafting for that run. The limiter is process-local. Recheck daily usage on restart.


Settings are loaded from `.env` or the process environment by `app/core/config.py`. `DATABASE_URL` and `TEST_DATABASE_URL` must use the `postgresql+asyncpg://` driver, and `TEST_DATABASE_URL` must name a dedicated test database. Readiness checks have a bounded database deadline controlled by `DB_HEALTHCHECK_TIMEOUT_SECONDS` (2 seconds by default).

The API accepts an incoming `X-Request-ID` of 1–128 ASCII letters, digits, periods, underscores, or hyphens and generates a UUID4 for missing or invalid values. The request ID appears in logs, response headers, and error envelopes. Configure `APP_ENV=staging` or `APP_ENV=prod` for structured JSON logs and generic responses to unhandled exceptions. Locally, raw exception messages are included only when `DEBUG=true`; unhandled exceptions are always logged. Production also disables Swagger UI, ReDoc, and the OpenAPI schema. Supply deployment database credentials through the environment and configure `CORS_ORIGINS` as a JSON list of allowed browser origins.

### Logging and EC2 live-log viewing

Human-readable logs (local stdout and persistent `LOG_FILE` files) use the consistent format:

`REQUEST_ID | TIMESTAMP | LEVEL | FILE:FUNCTION:LINE | MESSAGE | CONTEXT`

HTTP requests use `req:<request_id>`, background research runs use `run:<run_id>`, and startup/infrastructure logs use `SYSTEM`. Readable timestamps default to `Asia/Kolkata` (`DD MMM YYYY, HH:mm:ss.SSS IST`) and can be changed via `LOG_TIMEZONE`, while structured JSON stdout timestamps always remain UTC. Persistent log files rotate at 10 MiB (3 backups) and contain no ANSI escape sequences.

To stream colorized live logs from the persistent log file on EC2 (inside the Compose `api` service):

```sh
docker compose exec api python -m app.core.log_viewer /app/logs/app.log --follow
```

For local development, run `make logs` (or pipe any plain-text log file into `uv run python -m app.core.log_viewer -`).

## Project layout

Business features live under `app/modules/`. Each module owns its routes, HTTP schemas, services and repository. Register its router in `app/api/router.py`, which applies the shared `/api/v1` prefix. Health probes stay at the root.

The research module reuses the graph’s request, clarification and report contracts from `app/agent/schemas/`. The graph remains independently executable. SQLAlchemy models stay in `app/db/models/` so Alembic and the test harness use the same registry.

| Path | Purpose |
| --- | --- |
| `app/main.py` | Application factory, lifespan, and middleware wiring. |
| `app/modules/preferences/` | Explicit currency API and owner-scoped Store access. |
| `app/modules/research/history.py`, `cursors.py` | Lightweight history and signed keyset pagination. |
| `app/agent/activity.py` | Public discriminated payloads and asynchronous observer. |
| `app/modules/research/activity.py` | Ordered append, replay suppression and truncation. |
| `app/modules/research/stream.py`, `retention.py` | Read-only SSE projection and retryable cleanup. |
| `app/modules/research/router.py` | Research HTTP endpoints and response mapping. |
| `app/modules/research/schemas.py` | Public run views, problems, result and evidence queries, and evidence pages. |
| `app/modules/research/service.py` | Run creation, admission, idempotency and clarification replies. |
| `app/modules/research/repository.py` | Owner-scoped reads, queue claims and action guards. |
| `app/modules/research/runtime.py` | Production graph and provider wiring. |
| `app/modules/research/worker.py` | Singleton lock, queue polling, supervision and shutdown. |
| `app/modules/research/execution.py` | Graph invocation, restart recovery and atomic result persistence. |
| `app/modules/research/evidence.py` | Stored evidence index and pagination. |
| `app/agent/` | Intake, clarification, search, evidence, analysis, reports and checkpoints. |
| `app/providers/` | Gemini and Adzuna integrations. |
| `app/api/` | Shared bearer authentication, root health routes and versioned module registration. |
| `app/core/` | Settings, logging, error envelope, and ASGI middleware. |
| `app/db/` | Async engine, session dependency, declarative base, and models. |
| `alembic/` | Migration environment and revisions. |
| `tests/` | Database harness, graph and provider tests, HTTP journeys and worker recovery tests. |

## Database migrations

```sh
make migrate msg="describe the schema change"
make upgrade
make downgrade
make migrate-check
```

Review generated revisions before applying them. `make migrate-check` applies pending migrations and fails if the models differ from the migration head. When the API runs in Compose, `docker compose run --rm api alembic upgrade head` applies revisions with the container's database URL.

## Quality checks

```sh
make check
make test-cov
```

`make check` runs Ruff lint and format checks, Pyright, and pytest. Compose creates `app` and `app_test` on the volume's first boot. Set `TEST_DATABASE_URL` to a dedicated database, such as `app_test`. The test harness manages tables in that database and rolls back each test's outer transaction, including writes committed through its test session. Run `make help` to see all development commands.
