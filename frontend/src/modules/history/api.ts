import {
  infiniteQueryOptions,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";
import { z } from "zod";
import { apiRequest } from "@/lib/api/client";
import type { ApiError } from "@/lib/api/errors";
import { nextCursor, pageLimit } from "@/lib/api/schemas";
import { runViewSchema, type RunView } from "@/modules/research/schemas";

const filtersSchema = z.strictObject({
  status: runViewSchema.shape.status.optional(),
  limit: pageLimit,
});
const summary = runViewSchema
  .pick({
    id: true,
    status: true,
    result_kind: true,
    created_at: true,
    updated_at: true,
    expires_at: true,
  })
  .extend({
    role: z.string().nullable(),
    location: z.string().nullable(),
    finished_at: runViewSchema.shape.expires_at,
  });
const pageSchema = z.strictObject({
  items: z.array(summary).max(100),
  next_cursor: nextCursor,
});
export type HistoryFilters = z.input<typeof filtersSchema>;
export type HistoryPage = z.infer<typeof pageSchema>;

export const historyKeys = {
  all: ["history"] as const,
  list: (filters: z.output<typeof filtersSchema>) =>
    [...historyKeys.all, filters] as const,
};

export function historyQueryOptions(filters: HistoryFilters = {}) {
  const params = filtersSchema.parse(filters);
  return infiniteQueryOptions<
    HistoryPage,
    ApiError,
    InfiniteData<HistoryPage, string | undefined>,
    ReturnType<typeof historyKeys.list>,
    string | undefined
  >({
    queryKey: historyKeys.list(params),
    initialPageParam: undefined,
    getNextPageParam: (page) => page.next_cursor,
    async queryFn({ pageParam, signal }) {
      const response = await apiRequest("/runs", pageSchema, {
        signal,
        query: { ...params, cursor: pageParam },
      });
      return response.data;
    },
  });
}

// Leave page boundaries and opaque cursors intact, even for an empty page.
export function retainedHistory<T extends InfiniteData<HistoryPage>>(
  data: T,
  now: number,
) {
  let changed = false;
  const pages = data.pages.map((page) => {
    const items = page.items.filter(
      (item) => !item.expires_at || Date.parse(item.expires_at) > now,
    );
    if (items.length === page.items.length) return page;
    changed = true;
    return { ...page, items };
  });
  return changed ? { ...data, pages } : data;
}

// Prune inactive lists too. Updating only data preserves errors, freshness,
// invalidation and in-flight pagination state.
export function expireHistory(client: QueryClient, now: number) {
  let nearest = Infinity;
  for (const query of client
    .getQueryCache()
    .findAll({ queryKey: historyKeys.all })) {
    const data = query.state.data as InfiniteData<HistoryPage> | undefined;
    if (!data) continue;
    const retained = retainedHistory(data, now);
    if (retained !== data) query.setState({ data: retained });
    for (const page of retained.pages) {
      for (const item of page.items) {
        if (item.expires_at)
          nearest = Math.min(nearest, Date.parse(item.expires_at));
      }
    }
  }
  return nearest;
}

// History only changes membership or labels on these transitions. Keep activity
// sequences, stage progress and updated_at churn out of the comparison.
export function historyFields(run: RunView) {
  return {
    status: run.status,
    role: run.resolved_scope?.role ?? run.request.role ?? null,
    location: run.resolved_scope?.location ?? run.request.location ?? null,
    result_kind: run.result_kind,
    expires_at: run.expires_at,
  };
}

type HistoryFields = ReturnType<typeof historyFields>;

function unchanged(a: HistoryFields, b: HistoryFields) {
  return (
    a.status === b.status &&
    a.role === b.role &&
    a.location === b.location &&
    a.result_kind === b.result_kind &&
    a.expires_at === b.expires_at
  );
}

// Let the backend refresh ordering and cursor boundaries after membership changes.
export function synchronizeHistory(
  client: QueryClient,
  id: string,
  previous: HistoryFields | undefined,
  next: HistoryFields | undefined,
  submitted = false,
) {
  if (previous && next && unchanged(previous, next)) return;

  for (const [queryKey, data] of client.getQueriesData<
    InfiniteData<HistoryPage>
  >({ queryKey: historyKeys.all })) {
    const { status } = queryKey[1] as HistoryFilters;
    const cached = data?.pages
      .flatMap((page) => page.items)
      .find((item) => item.id === id);
    if (
      !cached &&
      status &&
      status !== previous?.status &&
      status !== next?.status
    )
      continue;
    const fetching = client.getQueryState(queryKey)?.fetchStatus === "fetching";
    if (!fetching && data) {
      if (cached && next && unchanged(cached, next)) continue;
      if (!cached && !next) continue;
      if (!previous && !submitted && !cached && !status) continue;
    }
    const exact = { queryKey, exact: true };
    // Invalidation alone would share an older first-page fetch with no data.
    void client.cancelQueries(exact);
    void client.invalidateQueries(exact);
  }
}
