# Talent Market Scout frontend

Start research at `/dashboard`. The app opens `/research/<run UUID>` for progress, clarification and the final brief. Select a finding to inspect its supporting postings. Use `/history` to reopen retained runs and `/preferences` to manage the default currency.

## Local setup

Use Bun 1.4.0 and Node.js 24. Follow the [backend setup](../backend/README.md) to configure PostgreSQL, migrations, the worker and a reviewer in FastAPI's `API_TOKENS` mapping.

From `frontend/`, run

```sh
bun install --frozen-lockfile
cp .env.example .env.local
```

Edit the ignored `.env.local` before starting Next.js.

| Server setting      | Value                                                                                                               |
| ------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `BACKEND_API_URL`   | FastAPI origin, e.g. `http://127.0.0.1:8000`. Omit the API path, credentials, query and fragment.                   |
| `BACKEND_API_TOKEN` | Secret **value** for one existing owner in `API_TOKENS`. Use at least 16 printable ASCII characters without spaces. |

Keep both settings on the server. Never prefix them with `NEXT_PUBLIC_`. Restart the server after changes. Configuration is checked on API requests, so the page can build without a token.

```sh
bun run dev --hostname 127.0.0.1
```

Open [the dashboard](http://127.0.0.1:3000/dashboard). With FastAPI running, check history without starting research or calling providers.

```sh
curl -i 'http://127.0.0.1:3000/api/v1/runs?limit=1'
```

Expect HTTP 200. A `BACKEND_CONFIG` error identifies a missing or invalid setting. Check connectivity for 502 and the token mapping for 401.

## Trust boundary

This demo is for one reviewer on a controlled machine. **Anyone who can reach Next.js can act as that reviewer**, including starting billable runs and changing preferences. Keep both services on loopback. Public deployment requires access controls, per-user ownership, TLS, request limits and spending safeguards.

The catch-all handler accepts only the FastAPI routes below under `/api/v1`. Run IDs use canonical hyphenated UUIDs.

| Path                                                            | Methods          |
| --------------------------------------------------------------- | ---------------- |
| `/runs`                                                         | GET, POST        |
| `/runs/{id}`                                                    | GET              |
| `/runs/{id}/resume`                                             | POST             |
| `/runs/{id}/result`, `/runs/{id}/evidence`, `/runs/{id}/stream` | GET              |
| `/preferences`                                                  | GET, PUT, DELETE |

The handler sets bearer authorization, forwards only selected headers and never follows upstream redirects. It passes response streams through with private, no-store caching. FastAPI owns authentication, authorization, validation and persistence.

## REST integration

Use `apiRequest` with paths relative to `/api/v1` and a Zod response schema. It returns data, status and headers. Use `format: "text"` with `z.string()` for Markdown and `z.void()` for 204. HTTP failures retain the FastAPI error envelope when present. Network and malformed-response errors have distinct kinds. Abort signals propagate through the client. The stream reader uses the same proxy directly to consume the response incrementally.

Use `runQueryOptions(id)` for status reads. The provider creates a separate server client and reuses one browser client. Queries stay fresh for 30 seconds and inactive data expires after five minutes. Network errors and HTTP 408, 502, 503 and 504 get up to two retries. Mutations have automatic retries disabled.

Keep the schemas aligned with FastAPI OpenAPI and the Pydantic models in `app/modules/research/schemas.py`, `app/agent/schemas/` and `app/agent/activity.py`. Preserve omitted hiring fields for replay. FastAPI checks ISO currency membership, while the frontend checks the three-letter uppercase format.

## Research hooks

Import each hook directly from `src/modules/research/hooks/` in a Client Component under the existing QueryProvider.

| Hook                    | Interface                                                                                                                                                                                    |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `useCreateResearch()`   | `submit(request: HiringRequest)` validates the supplied fields, sends one keyed POST and navigates to the returned run ID. Omit `review_plan` or set it to false.                            |
| `useResearch(id)`       | Returns the TanStack Query result for a valid UUID. Read the complete `RunView` from `data`, including `pause`, `problem`, `resolved_scope` and persisted `activities`.                      |
| `useResumeResearch(id)` | Call alongside `useResearch(id)`. Pass `submit({ kind: "clarification", pause_id: pause.pause_id, answers })` using the pause for which the answers were collected. The URL stays unchanged. |

Use `clarificationResponseSchema(pause).safeParse(reply)` for headless form validation. Zod issue paths identify answers by question ID. Every pending ID needs one answer. Free text is valid even when options exist. A structured selection must match a listed option. Only `{ option: "Other", text: "…" }` accepts custom text. Answers are trimmed after public-text checks and limited to 240 Unicode code points.

Both mutation hooks expose `status`, `isIdle`, `isPending`, `isSuccess`, `isError`, `data`, `error`, `canRetry`, `retry()` and `reset()`. Local validation returns a ZodError. For ApiError, inspect `kind`, `status`, `error?.code` and `headers?.get("Retry-After")`. Capacity limits, configuration failures and authentication errors require waiting or fixing the underlying issue before retrying.

### Submission recovery

- Mount one mutation hook per workflow. Pending calls ignore duplicate submits. There are no automatic mutation retries or offline write queues.
- When `canRetry` is true, only `retry()` repeats the original snapshot. Creation reuses its UUID idempotency key and field presence. Resume reuses the original pause ID and answers. Both accept HTTP 202 or a 200 replay. Edited input cannot replace the snapshot.
- `reset()` explicitly discards a settled attempt. Creation sets `requiresReset` after success, KEY_CONFLICT or KEY_EXPIRED. **A new submission after reset can start another billable run.** First check whether the earlier request succeeded.
- Retry information is in memory for the mounted hook only. Reloading, unmounting or changing investigations can lose it. There is no cross-tab deduplication. FastAPI retains idempotency receipts only while it retains the run.
- STALE_PAUSE and REPLY_CONFLICT invalidate the exact status query. Check the refreshed pause before collecting a new reply. VALIDATION_ERROR allows correction. No answers are automatically sent to a later pause.

### Status and cache behavior

Run queries override the normal stale time to revalidate on mount. While connecting or recovering, they poll queued and running investigations every 1.5 seconds in the foreground. A validated stream state disables interval polling. Polling stops during clarification, on completion or failure, and after read retries are exhausted. A 404 covers missing, expired and inaccessible runs. Use the query's `refetch()` to retry manually.

Successful mutations cancel older reads, seed the exact run key and invalidate it for reconciliation. A newer cached snapshot takes precedence over an older replay. An accepted resume restarts observation when the run is active. Use the query as the current run state. Mutation data records the individual response.

## Read-only observation

Mount `useResearch(id: string)` as before. It returns the existing TanStack Query result for `RunView`. Read `data.activities` in sequence order and use `data.status` and `data.pause` for clarification. Only an explicit submission through `useResumeResearch(id)` sends answers. Opening, retrying and closing observation never send a POST.

| File under `src/modules/research/` | Responsibility                                                                                                    |
| ---------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `hooks/use-research.ts`            | Subscribe to connection health with React and configure the existing run query.                                   |
| `stream/observe.ts`                | Share one connection per QueryClient and investigation, replace activities, invalidate status, retry and dispose. |
| `stream/transport.ts`              | GET `/api/v1/runs/{id}/stream`, validate HTTP and SSE, decode UTF-8 incrementally and cancel idle reads.          |
| `stream/protocol.ts`               | Validate native AG-UI envelopes, research payloads, thread, execution and interrupt identity.                     |
| `schemas.ts`, `api.ts`             | Share activity validation and guard cache commits from late REST responses and mutation replays.                  |

### Why Fetch and AG-UI

[TanStack AI's SSE adapter](https://tanstack.com/ai/latest/docs/transports/sse) supports GET through `joinRun` with run and offset parameters. Its automatic replay uses SSE IDs and the original POST. Our endpoint sends current snapshots, has no cursor, and assigns an execution ID inside `RUN_STARTED`. Creation and clarification already have separate REST contracts. A custom adapter could translate events, but [ChatClient](https://tanstack.com/ai/latest/docs/api/ai-client) would also maintain messages and run state.

Fetch with [eventsource-parser](https://github.com/rexxars/eventsource-parser) 4.1.3 handles streaming and exposes heartbeat comments. The parser requires Node 22.12 or newer for Node use. [AG-UI](https://docs.ag-ui.com/concepts/events) 1.0 envelopes are checked with `EventSchema` from `@ag-ui/core/schemas` 1.0.5, compatible with the existing Zod 4 dependency. [TanStack Query cancellation](https://tanstack.com/query/latest/docs/framework/react/guides/query-cancellation) and exact-key invalidation keep the run cache authoritative.

### Ordering and recovery

- Seed from REST. `ACTIVITY_SNAPSHOT` replaces the retained list when its last sequence advances. The server retains at most 128 entries and may evict intermediate details. Gaps are valid. Never append duplicates or fill gaps. The cache compares the latest sequence before REST timestamps, including sub-millisecond precision.
- `STATE_SNAPSHOT` carries no revision. A changed active status or stage triggers a full status read. `CUSTOM` confirms the state. REST-only fields and timestamps remain unchanged until REST responds. This costs a read on transitions and can briefly show newer activities alongside the previous stage.
- `RUN_FINISHED` with an interrupt must match the clarification pause. Success must follow completion. Both outcomes and `RUN_ERROR` trigger REST reconciliation. Only REST can establish a failed investigation. Accepted answers advance the retained `answers_accepted` sequence, so observation can switch executions even if React skips rendering the pause.
- The backend sends idle heartbeats every 15 seconds. After 35 seconds without a valid event or heartbeat, abort the reader. Retry dropped, invalid or idle streams after 1, 2 and 4 seconds while the query remains active. After that, use foreground polling for the rest of the mounted execution. Remounting or resuming permits a new connection. Tabs do not share streams.
- Unmounting the last subscriber cancels the request and retry timer. Paused and terminal runs need no open connection. A resume from another tab becomes visible on REST revalidation. See the [backend timeline contract](../backend/README.md#persistent-activity-timeline).

## Reports, evidence, history and preferences

The dashboard, research, history and preference pages share a `QueryProvider`. The following modules handle data access and validation.

```text
src/
  lib/api/schemas.ts                  Shared currency, page size and cursor contracts
  modules/
    research/
      report-schema.ts                Brief and no-evidence contracts
      evidence-schema.ts              Evidence filters, rows, pay and calculations
      outputs.ts, query-keys.ts       Query options, completion checks and cache keys
      hooks/use-outputs.ts            Report, Markdown and evidence hooks
      cache.ts                        Run transitions and retention deadlines
    history/
      api.ts, use-history.ts          Summary pages and history synchronization
    preferences/
      api.ts, hooks.ts                Saved currency reads and explicit writes
  providers/query-provider.tsx        Installs one research cache observer per client
```

### Public hooks

| Import from `src/modules/`   | Call                                                 | Result                                                                                                      |
| ---------------------------- | ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `research/hooks/use-outputs` | `useReport(id: string)`                              | JSON query. Narrow `data.kind` to `brief` or `no_evidence`.                                                 |
| `research/hooks/use-outputs` | `useMarkdownReport(id: string, requested = false)`   | Raw Markdown query. Set `requested` for an on-demand read or call `refetch()` after completion.             |
| `research/hooks/use-outputs` | `useEvidence(id: string, filters?: EvidenceFilters)` | Infinite query. Optional fields are `fact_id`, `set` (`support` by default or `base`), `order` and `limit`. |
| `history/use-history`        | `useHistory(filters?: HistoryFilters)`               | Infinite query. Optional fields are `status` (a run status) and `limit`.                                    |
| `preferences/hooks`          | `usePreferences()`                                   | Query for `{ currency: string \| null }`. A successful null value means unset.                              |
| `preferences/hooks`          | `useUpdatePreferences()`                             | Mutation. Call `mutate({ currency: "INR" })` or await `mutateAsync`.                                        |
| `preferences/hooks`          | `useClearPreferences()`                              | Mutation. Call `mutate()` or await `mutateAsync()`. A 204 yields `{ currency: null }`.                      |

Mount output hooks alongside `useResearch(id)`. They observe the same run cache without starting another status request or stream. A completed REST snapshot with a result kind enables reads. Neither a terminal activity nor a history summary authorizes a fetch. While waiting, use the run's status and error. A disabled query can be pending without fetching. Output hooks also expose `isExpired`. Invalid IDs or filters throw a Zod error before fetching.

The JSON contract keeps Pydantic decimals as strings, including trailing zeros. It retains attribution, fact IDs, confidence, run notes, scope, search attempts and model usage. A zero-result report has its own reason, unavailable dimensions and next search. The backend computes the statistics and supplies the Markdown. Treat Markdown and source text as untrusted data.

Both infinite queries expose `data.pages`, `hasNextPage`, `fetchNextPage()`, `isFetchingNextPage` and the other TanStack Query fields. Use `data?.pages.flatMap(page => page.items)` for server order. Request the next page when `hasNextPage && !isFetching`. The default limit is 20 and the allowed range is 1–100. The library passes each opaque `next_cursor` to the next request. A null cursor ends pagination. If a cursor expires or is rejected with 422, `refetch()` starts again at the first page.

- Evidence without `fact_id` returns all retained rows with null calculations. A fact selects its supporting postings or denominator. Each returned row includes the calculation metadata. See [the evidence projection](../backend/app/modules/research/evidence.py) for fields beyond OpenAPI. An unknown fact returns 404 for that filter. An empty page is a successful result. Evidence defaults to ID order. When preferred skills are present the jobs view requests `order=relevance`, which ranks by matched skills and uses ID order for ties.
- History uses descending creation time and UUID. Keep nullable role and location as supplied. Reopen an item at `/research/${item.id}`, where the existing `useResearch` resumes observation. Opening an item never submits research.
- Preference writes validate the same uppercase currency format as hiring requests. FastAPI validates ISO membership, stores preferences and resolves precedence at creation. Pass only explicit research inputs to creation. A 503 remains an error and cannot clear a previous value.

### Cache synchronization and limits

- JSON and Markdown have distinct keys per run. Evidence keys include the run and filters, including the order when specified. History keys include status and limit. Cursors belong to the infinite query's page parameters. All reads pass TanStack's abort signal to `apiRequest`.
- Completed outputs stay fresh while retained. The query client evicts them at `expires_at`, when the status query is removed or when a status read returns 404. Output hooks also check the deadline on render and before and after each read, including manual requests. A temporary network failure, HTTP 408, 429 or 5xx on a status refresh leaves an unexpired completed output available. Authorization failures and missing resources block access. Browser timers can be delayed while suspended and local checks depend on the device clock. FastAPI enforces retention on every request.
- One timer per QueryClient tracks the next retention deadline across cached runs and history pages. Expired rows disappear locally, including pauses and runs opened only in history. Pages may shrink or become empty while preserving their cursors.
- The cache observer compares committed status, role, location, result kind and expiry. Creation, accepted resumes and lifecycle transitions cancel obsolete history reads and invalidate affected lists. Active lists refetch from the first page and inactive lists revalidate on use. Stage changes and activity snapshots alone do not refresh history.
- Save and clear share a mutation scope per QueryClient. After success they cancel older preference reads and replace the exact cached value. Writes have no automatic retries. Cross-tab changes become visible on revalidation. There is no browser persistence layer.

These decisions follow the installed Next.js 16.5.1 client-side TanStack Query guide, [Next.js client boundaries](https://nextjs.org/docs/app/api-reference/directives/use-client), [React 19.3.1 external store subscriptions](https://react.dev/reference/react/useSyncExternalStore), [Zod 4.6.7 discriminated unions](https://zod.dev/api#discriminated-unions) and TanStack Query 5.108.7's [infinite queries](https://tanstack.com/query/v5/docs/framework/react/reference/useInfiniteQuery), [cancellation](https://tanstack.com/query/v5/docs/framework/react/guides/query-cancellation), [cache subscriptions](https://tanstack.com/query/v5/docs/reference/QueryCache) and [mutation scopes](https://tanstack.com/query/v5/docs/framework/react/reference/useMutation).

## Checks

```sh
bun test
bun run lint
bun run format:check
bun run typecheck
bun run build
```

The tests mock fetch. The [saved research runs](../samples/README.md) are separate from this suite. The JSON fixtures in `tests/fixtures/` come from the backend’s synthetic `FIVE` and empty market cases with a fixed run UUID. They require no live providers. `tests/outputs.test.js` and `tests/history-preferences.test.js` cover validation, pagination, cache races and expiry. `tests/stream.test.js` passes fragmented upstream events through the Next.js GET handler and exercises cache races, cleanup and recovery with controlled timers. The existing font setup needs access to Google Fonts on a fresh build.
