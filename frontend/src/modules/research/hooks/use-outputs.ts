"use client";

import { useCallback, useSyncExternalStore } from "react";
import {
  matchQuery,
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import type { ApiError } from "@/lib/api/errors";
import type { EvidenceFilters } from "../evidence-schema";
import {
  evidenceQueryOptions,
  markdownQueryOptions,
  outputAccess,
  reportQueryOptions,
  transientFailure,
} from "../outputs";
import { researchKeys } from "../query-keys";

// Follow the existing useResearch observer without mounting another status
// fetch or opening a stream. Activity-only writes leave this snapshot unchanged.
function useOutputAccess(id: string) {
  const client = useQueryClient();
  const access = useSyncExternalStore(
    useCallback(
      (notify) =>
        client.getQueryCache().subscribe((event) => {
          if (
            (event.type === "updated" || event.type === "removed") &&
            matchQuery(
              { queryKey: researchKeys.run(id), exact: true },
              event.query,
            )
          )
            notify();
          if (
            event.type === "removed" &&
            matchQuery({ queryKey: researchKeys.outputs(id) }, event.query)
          )
            notify();
        }),
      [client, id],
    ),
    () => outputAccess(client, id),
    () => outputAccess(client, id),
  );
  return {
    available: access === "brief" || access === "no_evidence",
    isExpired: access === "expired",
  };
}

// A failed background refresh normally keeps previous data. Do not expose
// that data when the resource is unavailable or its retention window closed.
function outputResult<T extends { data: unknown; error: ApiError | null }>(
  query: T,
  access: ReturnType<typeof useOutputAccess>,
) {
  if (!access.available || (query.error && !transientFailure(query.error))) {
    return { ...query, data: undefined, isExpired: access.isExpired };
  }
  return { ...query, isExpired: false };
}

export function useReport(id: string) {
  const access = useOutputAccess(id);
  const query = useQuery({
    ...reportQueryOptions(id),
    enabled: access.available,
  });
  return outputResult(query, access);
}

export function useMarkdownReport(id: string, requested = false) {
  const access = useOutputAccess(id);
  const query = useQuery({
    ...markdownQueryOptions(id),
    enabled: access.available && requested,
  });
  return outputResult(query, access);
}

export function useEvidence(id: string, filters?: EvidenceFilters) {
  const access = useOutputAccess(id);
  const query = useInfiniteQuery({
    ...evidenceQueryOptions(id, filters),
    enabled: access.available,
  });
  return outputResult(query, access);
}
