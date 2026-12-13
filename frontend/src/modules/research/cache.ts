import { matchQuery, type QueryClient } from "@tanstack/react-query";
import { ApiError } from "@/lib/api/errors";
import {
  expireHistory,
  historyKeys,
  historyFields,
  synchronizeHistory,
} from "@/modules/history/api";
import { researchKeys } from "./query-keys";
import type { RunView } from "./schemas";

type Snapshot = ReturnType<typeof historyFields>;

// Observe committed data after the status query's sequence/timestamp merge.
// This covers mutation seeds, polling and stream reconciliation.
export function observeResearchCache(client: QueryClient) {
  const snapshots = new Map<string, Snapshot>();
  let timer: ReturnType<typeof setTimeout> | undefined;

  function discard(id: string) {
    client.removeQueries({ queryKey: researchKeys.outputs(id) });
  }

  // One timer for the earliest deadline across all cached lists and runs.
  function scheduleExpiry() {
    clearTimeout(timer);
    const now = Date.now();
    let nearest = expireHistory(client, now);
    for (const [id, snapshot] of snapshots) {
      if (!snapshot.expires_at) continue;
      const deadline = Date.parse(snapshot.expires_at);
      if (deadline > now) {
        nearest = Math.min(nearest, deadline);
      } else if (snapshot.status === "completed") {
        discard(id);
      } else if (snapshot.status === "awaiting_clarification") {
        const queryKey = researchKeys.run(id);
        const state = client.getQueryState(queryKey);
        if (state?.data && state.fetchStatus === "idle") {
          void client.resetQueries({ queryKey, exact: true });
        }
      }
    }
    if (Number.isFinite(nearest)) {
      timer = setTimeout(
        scheduleExpiry,
        Math.min(nearest - now, 2_147_483_647),
      );
    }
  }

  const unsubscribe = client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" && event.type !== "removed") return;
    if (
      event.type === "updated" &&
      !["success", "error"].includes(event.action.type)
    )
      return;
    if (matchQuery({ queryKey: historyKeys.all }, event.query)) {
      scheduleExpiry();
      return;
    }
    if (!matchQuery({ queryKey: researchKeys.runs }, event.query)) return;
    const id = event.query.queryKey[2] as string;
    const previous = snapshots.get(id);
    if (event.type === "removed") {
      snapshots.delete(id);
      discard(id);
      scheduleExpiry();
      return;
    }
    const { action } = event;
    if (
      action.type === "error" &&
      action.error instanceof ApiError &&
      [401, 403, 404, 410].includes(action.error.status ?? 0)
    ) {
      discard(id);
      snapshots.delete(id);
      scheduleExpiry();
      if (action.error.status === 404 || action.error.status === 410)
        synchronizeHistory(client, id, previous, undefined);
      return;
    }
    if (action.type !== "success") return;
    const next = historyFields(event.query.state.data as RunView);
    snapshots.set(id, next);
    if (
      previous?.expires_at !== next.expires_at ||
      previous?.status !== next.status
    ) {
      scheduleExpiry();
    }
    synchronizeHistory(client, id, previous, next, action.manual);
  });

  return () => {
    unsubscribe();
    clearTimeout(timer);
  };
}
