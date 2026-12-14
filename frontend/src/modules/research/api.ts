import {
  replaceEqualDeep,
  queryOptions,
  type QueryClient,
} from "@tanstack/react-query";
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

export function runQueryOptions(id: string, streaming = false) {
  const runId = runIdSchema.parse(id);

  return queryOptions<RunView, ApiError>({
    queryKey: researchKeys.run(runId),
    staleTime: 0,
    refetchInterval({ state }) {
      if (streaming || state.error) return false;
      const status = state.data?.status;
      return status === "queued" || status === "running" ? 1500 : false;
    },
    // Compare at commit time, including reads that started before an SSE update.
    structuralSharing(previous, next) {
      const current = previous as RunView | undefined;
      const merged = mergeRun(current, next as RunView);
      return merged === current ? current : replaceEqualDeep(previous, merged);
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

export function latestSequence(run: RunView) {
  return run.activities.at(-1)?.sequence ?? 0;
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

function mergeRun(current: RunView | undefined, incoming: RunView): RunView {
  if (!current) return incoming;
  const currentSeq = latestSequence(current);
  const incomingSeq = latestSequence(incoming);
  const time = compareTimestamps(current.updated_at, incoming.updated_at);

  if (currentSeq > incomingSeq) {
    // REST can carry newer authoritative status/stage/scope while SSE only advanced activities.
    if (time < 0) return { ...incoming, activities: current.activities };
    return current;
  }
  if (currentSeq === incomingSeq) {
    if (time > 0) return current;
    if (
      time === 0 &&
      ((current.status === "running" && incoming.status === "queued") ||
        (current.status !== "queued" &&
          current.status !== "running" &&
          current.status !== incoming.status))
    ) {
      return current;
    }
  }
  return incoming;
}

export async function seedRun(client: QueryClient, run: RunView) {
  const queryKey = researchKeys.run(run.id);
  await client.cancelQueries({ queryKey, exact: true });
  client.setQueryData<RunView>(queryKey, (current) => mergeRun(current, run));
  return queryKey;
}

export async function synchronizeRun(client: QueryClient, run: RunView) {
  const queryKey = await seedRun(client, run);
  await client.invalidateQueries({ queryKey, exact: true });
}
