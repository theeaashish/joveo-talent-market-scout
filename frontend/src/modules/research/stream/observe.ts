import { matchQuery, type QueryClient } from "@tanstack/react-query";
import { ApiError } from "@/lib/api/errors";
import { latestSequence } from "../api";
import { researchKeys } from "../query-keys";
import type { Activity, RunView } from "../schemas";
import { researchProtocol } from "./protocol";
import { readStream } from "./transport";

const delays = [1000, 2000, 4000];

function isPermanentHttpError(error: unknown) {
  return (
    error instanceof ApiError &&
    error.kind === "http" &&
    (error.status ?? 0) < 500 &&
    ![401, 403, 408, 429].includes(error.status ?? 0)
  );
}

// The backend retains every accepted clarification even when it evicts detail.
function lastResume(entries: Activity[]) {
  return (
    entries.findLast((entry) => entry.kind === "answers_accepted")?.sequence ??
    0
  );
}

function observe(
  client: QueryClient,
  id: string,
  setHealthy: (value: boolean) => void,
) {
  const queryKey = researchKeys.run(id);
  const cache = client.getQueryCache();
  const current = () => client.getQueryData<RunView>(queryKey);
  const reconcile = () => client.invalidateQueries({ queryKey, exact: true });
  let turn: number | undefined;
  let controller: AbortController | undefined;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;

  async function connect() {
    controller = new AbortController();
    const { signal } = controller;
    const decode = researchProtocol(id, {
      activity(activities) {
        const run = current();
        if (!run || signal.aborted) return;
        const sequence = activities.at(-1)?.sequence ?? 0;
        if (lastResume(activities) !== turn || sequence < latestSequence(run)) {
          throw new Error("Stream and persisted history disagree.");
        }
        if (sequence > latestSequence(run)) {
          client.setQueryData<RunView>(queryKey, { ...run, activities });
        }
      },
      state(state) {
        const run = current();
        if (!run || signal.aborted) return;
        setHealthy(true);
        // Snapshots have no revision, updated_at, problem, or resolved scope.
        // Let REST commit transitions. Terminal frames reconcile below.
        if (
          (state.status === "queued" || state.status === "running") &&
          (state.status !== run.status ||
            state.stage !== run.stage ||
            state.result_kind !== run.result_kind)
        ) {
          void reconcile();
        }
      },
    });
    let permanent = false;
    try {
      await readStream(id, signal, decode);
    } catch (error) {
      // Malformed data, silence and dropped connections use the same recovery
      // as RUN_ERROR. Only the run query can establish a research failure.
      permanent = isPermanentHttpError(error);
    }
    if (signal.aborted) return;
    setHealthy(false);
    await reconcile();
    if (signal.aborted || permanent) return;
    const delay = delays[failures++];
    if (delay !== undefined) retry = setTimeout(connect, delay);
  }

  function stop() {
    clearTimeout(retry);
    controller?.abort();
    setHealthy(false);
  }

  function sync() {
    const state = client.getQueryState<RunView>(queryKey);
    const run = state?.data;
    const next =
      !state?.error &&
      run &&
      (run.status === "queued" || run.status === "running")
        ? lastResume(run.activities)
        : undefined;
    if (turn === next) return;
    stop();
    turn = next;
    failures = 0;
    // Defer through the Strict Mode subscribe/unsubscribe probe.
    if (turn !== undefined) retry = setTimeout(connect, 0);
  }

  const unsubscribe = cache.subscribe((event) => {
    if (event.type === "updated" || event.type === "removed") {
      if (matchQuery({ queryKey, exact: true }, event.query)) sync();
    }
  });
  sync();
  return () => {
    unsubscribe();
    stop();
  };
}

type Subscription = {
  healthy: boolean;
  listeners: Set<() => void>;
  dispose: () => void;
};
const clients = new WeakMap<QueryClient, Map<string, Subscription>>();

export function isStreaming(client: QueryClient, id: string) {
  return clients.get(client)?.get(id)?.healthy ?? false;
}

export function subscribeStream(
  client: QueryClient,
  id: string,
  notify: () => void,
) {
  let streams = clients.get(client);
  if (!streams) {
    streams = new Map();
    clients.set(client, streams);
  }
  let stream = streams.get(id);
  if (!stream) {
    const listeners = new Set<() => void>();
    stream = {
      healthy: false,
      listeners,
      dispose: observe(client, id, (healthy) => {
        if (stream && stream.healthy !== healthy) {
          stream.healthy = healthy;
          listeners.forEach((listener) => listener());
        }
      }),
    };
    streams.set(id, stream);
  }
  stream.listeners.add(notify);
  return () => {
    if (!stream.listeners.delete(notify)) return;
    if (!stream.listeners.size) {
      streams.delete(id);
      stream.dispose();
    }
  };
}
