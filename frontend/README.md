# Talent Market Scout frontend

Feature 07.2 adds headless creation, status and clarification workflows. The starter page is unchanged. Open `/research/<run UUID>` to load a minimal status page for an existing run.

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

Open [the starter page](http://127.0.0.1:3000). With FastAPI running, check history without starting research or calling providers.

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

Use `apiRequest` with paths relative to `/api/v1` and a Zod response schema. It returns data, status and headers. Use `format: "text"` with `z.string()` for Markdown and `z.void()` for 204. HTTP failures retain the FastAPI error envelope when present. Network and malformed-response errors have distinct kinds. Abort signals propagate through the client. SSE consumers will use the stream route directly in a later phase.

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

Run queries override the normal stale time to revalidate on mount. They poll queued and running investigations every 1.5 seconds in the foreground. Polling stops during clarification, on completion or failure, and after read retries are exhausted. A 404 covers missing, expired and inaccessible runs. Use the query's `refetch()` to retry manually.

Successful mutations cancel older reads, seed the exact run key and invalidate it for reconciliation. A newer cached snapshot takes precedence over an older replay. An accepted resume restarts polling when the run is active. Use the query as the current run state. Mutation data records the individual response.

## Checks

```sh
bun test
bun run lint
bun run format:check
bun run typecheck
bun run build
```

The tests mock fetch. The existing font setup needs access to Google Fonts on a fresh build.
