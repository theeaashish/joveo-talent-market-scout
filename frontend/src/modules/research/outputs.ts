import {
  infiniteQueryOptions,
  queryOptions,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";
import { z } from "zod";
import { apiRequest } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import {
  evidenceFiltersSchema,
  evidencePageSchema,
  type EvidenceFilters,
  type EvidencePage,
} from "./evidence-schema";
import { researchKeys } from "./query-keys";
import { reportSchema, type ResearchReport } from "./report-schema";
import { runIdSchema, type RunView } from "./schemas";

export function transientFailure(error: unknown) {
  if (!(error instanceof ApiError)) return false;
  const status = error.status ?? 0;
  return (
    error.kind === "network" ||
    (error.kind === "http" &&
      (status === 408 || status === 429 || status >= 500))
  );
}

export function outputAccess(client: QueryClient, id: string) {
  const state = client.getQueryState<RunView>(researchKeys.run(id));
  const run = state?.data;
  if (run?.expires_at && Date.parse(run.expires_at) <= Date.now())
    return "expired";
  if (run?.status !== "completed") return null;
  if (state?.error && !transientFailure(state.error)) return null;
  return run.result_kind;
}

function requireCompleted(client: QueryClient, id: string) {
  const access = outputAccess(client, id);
  if (access === "expired")
    throw new ApiError("http", "Research expired.", 404);
  if (!access) {
    const error = client.getQueryState(researchKeys.run(id))?.error;
    throw error ?? new ApiError("http", "Research result unavailable.", 409);
  }
  return access;
}

// Imperative refetch, retries and fetchNextPage can bypass enabled. Check
// both sides of the request in case the deadline passes during a read.
async function readOutput<T>(
  client: QueryClient,
  id: string,
  read: (kind: ResearchReport["kind"]) => Promise<{ data: T }>,
) {
  const kind = requireCompleted(client, id);
  const response = await read(kind);
  requireCompleted(client, id);
  return response.data;
}

export function reportQueryOptions(id: string) {
  const runId = runIdSchema.parse(id);
  return queryOptions<ResearchReport, ApiError>({
    queryKey: researchKeys.report(runId, "json"),
    staleTime: Infinity,
    queryFn: ({ client, signal }) =>
      readOutput(client, runId, (kind) =>
        apiRequest(
          `/runs/${runId}/result`,
          reportSchema.refine(
            (report) => report.run_id === runId && report.kind === kind,
          ),
          { signal, query: { format: "json" } },
        ),
      ),
  });
}

export function markdownQueryOptions(id: string) {
  const runId = runIdSchema.parse(id);
  return queryOptions<string, ApiError>({
    queryKey: researchKeys.report(runId, "markdown"),
    enabled: false,
    staleTime: Infinity,
    queryFn: ({ client, signal }) =>
      readOutput(client, runId, () =>
        apiRequest(`/runs/${runId}/result`, z.string().min(1), {
          signal,
          query: { format: "markdown" },
          format: "text",
        }),
      ),
  });
}

export function evidenceQueryOptions(
  id: string,
  filters: EvidenceFilters = {},
) {
  const runId = runIdSchema.parse(id);
  const params = evidenceFiltersSchema.parse(filters);
  const pageSchema = evidencePageSchema.refine((page) =>
    page.items.every(
      (row) => (row.calculation !== null) === (params.fact_id !== undefined),
    ),
  );
  return infiniteQueryOptions<
    EvidencePage,
    ApiError,
    InfiniteData<EvidencePage, string | undefined>,
    ReturnType<typeof researchKeys.evidence>,
    string | undefined
  >({
    queryKey: researchKeys.evidence(runId, params),
    initialPageParam: undefined,
    getNextPageParam: (page) => page.next_cursor,
    staleTime: Infinity,
    queryFn: ({ client, pageParam, signal }) =>
      readOutput(client, runId, () =>
        apiRequest(`/runs/${runId}/evidence`, pageSchema, {
          signal,
          query: { ...params, cursor: pageParam },
        }),
      ),
  });
}
