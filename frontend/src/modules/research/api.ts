import { queryOptions, type QueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { apiRequest } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { researchKeys } from "./query-keys";
import {
  clarificationResponseSchema,
  hiringRequestSchema,
  runIdSchema,
  runViewSchema,
  type Clarification,
  type ClarificationResponse,
  type HiringRequest,
  type RunView,
} from "./schemas";

function runSchemaFor(id: string) {
  return runViewSchema.refine((run) => run.id === id);
}

export function runQueryOptions(id: string) {
  const runId = runIdSchema.parse(id);

  return queryOptions<RunView, ApiError>({
    queryKey: researchKeys.run(runId),
    staleTime: 0,
    refetchInterval({ state }) {
      if (state.error) return false;
      const status = state.data?.status;
      return status === "queued" || status === "running" ? 1500 : false;
    },
    queryFn: async ({ signal }) => {
      const response = await apiRequest(`/runs/${runId}`, runSchemaFor(runId), {
        signal,
      });
      return response.data;
    },
  });
}

export async function createResearch(request: HiringRequest, key: string) {
  const response = await apiRequest("/runs", runViewSchema, {
    method: "POST",
    headers: {
      "Idempotency-Key": z
        .string()
        .regex(/^[!-~]{1,128}$/)
        .parse(key),
    },
    body: hiringRequestSchema.parse(request),
  });
  return response.data;
}

export async function resumeResearch(
  id: string,
  pause: Clarification,
  reply: ClarificationResponse,
) {
  const runId = runIdSchema.parse(id);
  const response = await apiRequest(
    `/runs/${runId}/resume`,
    runSchemaFor(runId),
    {
      method: "POST",
      body: clarificationResponseSchema(pause).parse(reply),
    },
  );
  return response.data;
}

function latestSequence(run: RunView) {
  return run.activities.reduce(
    (max, activity) => Math.max(max, activity.sequence),
    0,
  );
}

function compareTimestamps(a: string, b: string) {
  const msA = Date.parse(a);
  const msB = Date.parse(b);
  if (msA !== msB) return msA - msB;
  const subA = Number(
    (/\.(\d+)/.exec(a)?.[1] ?? "").slice(3, 9).padEnd(6, "0"),
  );
  const subB = Number(
    (/\.(\d+)/.exec(b)?.[1] ?? "").slice(3, 9).padEnd(6, "0"),
  );
  return subA - subB;
}

function isNewerRun(current: RunView, incoming: RunView) {
  const currentSeq = latestSequence(current);
  const incomingSeq = latestSequence(incoming);
  if (currentSeq !== incomingSeq) return currentSeq > incomingSeq;
  return compareTimestamps(current.updated_at, incoming.updated_at) > 0;
}

export async function synchronizeRun(client: QueryClient, run: RunView) {
  const queryKey = researchKeys.run(run.id);
  await client.cancelQueries({ queryKey, exact: true });
  client.setQueryData<RunView>(queryKey, (current) => {
    // A status read may already have observed a later step during a replay.
    if (current && isNewerRun(current, run)) return current;
    return run;
  });
  await client.invalidateQueries({ queryKey, exact: true });
}
