"use client";

import { useCallback, useSyncExternalStore } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { runQueryOptions } from "../api";
import { runIdSchema } from "../schemas";
import { isStreaming, subscribeStream } from "../stream/observe";

export function useResearch(id: string) {
  const client = useQueryClient();
  const runId = runIdSchema.parse(id);
  const streaming = useSyncExternalStore(
    useCallback(
      (notify) => subscribeStream(client, runId, notify),
      [client, runId],
    ),
    () => isStreaming(client, runId),
    () => false,
  );
  const query = useQuery(runQueryOptions(runId, streaming));
  const status = query.data?.status;
  const isPollingFallback =
    !streaming && !query.error && (status === "queued" || status === "running");
  return { ...query, isStreaming: streaming, isPollingFallback };
}
