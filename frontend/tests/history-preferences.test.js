import { afterEach, expect, jest, mock, test } from "bun:test";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import {
  InfiniteQueryObserver,
  QueryClientProvider,
} from "@tanstack/react-query";
import { makeQueryClient } from "../src/providers/query-provider";
import { historyQueryOptions } from "../src/modules/history/api";
import { useHistory } from "../src/modules/history/use-history";
import { preferencesQueryOptions } from "../src/modules/preferences/api";
import {
  usePreferences,
  useUpdatePreferences,
  useClearPreferences,
} from "../src/modules/preferences/hooks";
import {
  runQueryOptions,
  synchronizeRun,
  createResearch,
} from "../src/modules/research/api";
import PreferencesPage from "../src/app/preferences/page";
import { id, queued, paused, resumed, running } from "./research-fixtures";

const client = makeQueryClient();
const originalFetch = globalThis.fetch;
const history = historyQueryOptions();
const run = runQueryOptions(id);
const preferences = preferencesQueryOptions();

afterEach(() => {
  client.clear();
  jest.useRealTimers();
  globalThis.fetch = originalFetch;
});

function capture(useHook) {
  let result;
  function Probe() {
    result = useHook();
    return null;
  }
  renderToString(
    createElement(QueryClientProvider, { client }, createElement(Probe)),
  );
  return result;
}

function summary({
  id,
  status,
  created_at,
  updated_at,
  expires_at,
  result_kind,
  resolved_scope,
  request,
}) {
  return {
    id,
    status,
    created_at,
    updated_at,
    expires_at,
    result_kind,
    role: resolved_scope?.role ?? request.role ?? null,
    location: resolved_scope?.location ?? request.location ?? null,
    finished_at: ["completed", "failed"].includes(status) ? updated_at : null,
  };
}
const page = (...items) => ({ items, next_cursor: null });
const seed = (options, ...items) =>
  client.setQueryData(options.queryKey, {
    pages: [page(...items)],
    pageParams: [undefined],
  });
const invalidated = (options) =>
  client.getQueryState(options.queryKey).isInvalidated;

test("history retains backend order, nullable labels and opaque pagination per status", async () => {
  const first = { ...summary(queued), role: null };
  const second = {
    ...first,
    id: crypto.randomUUID(),
    created_at: "2026-12-09T06:00:00Z",
  };
  const cursor = "page=?+/&";
  const filters = { status: "queued", limit: 1 };
  globalThis.fetch = mock()
    .mockResolvedValueOnce(
      Response.json({ items: [first], next_cursor: cursor }),
    )
    .mockResolvedValueOnce(Response.json(page(second)));
  const query = capture(() => useHistory(filters));
  const initial = await query.refetch();
  expect(initial.hasNextPage).toBe(true);
  const next = await initial.fetchNextPage();
  expect(next.hasNextPage).toBe(false);
  expect(next.data.pages.flatMap((p) => p.items)).toEqual([first, second]);
  expect(
    fetch.mock.calls.map(([url]) =>
      Object.fromEntries(new URL(url, "http://localhost").searchParams),
    ),
  ).toEqual([
    { status: "queued", limit: "1" },
    { status: "queued", limit: "1", cursor },
  ]);
  expect(client.getQueryData(history.queryKey)).toBeUndefined();
  expect(
    client.getQueryData(
      historyQueryOptions({ ...filters, status: "failed" }).queryKey,
    ),
  ).toBeUndefined();
  expect(() => historyQueryOptions({ status: "unknown" })).toThrow();
  expect(() => historyQueryOptions({ limit: 0 })).toThrow();
});

test("creation cancels stale initial history reads, refetches active lists and leaves unrelated caches alone", async () => {
  const pending = Promise.withResolvers();
  const updated = Promise.withResolvers();
  globalThis.fetch = mock()
    .mockImplementationOnce(() => pending.promise)
    .mockResolvedValueOnce(Response.json(page(summary(queued))));
  const observer = new InfiniteQueryObserver(client, history);
  const unsubscribe = observer.subscribe((result) => {
    if (result.isSuccess) updated.resolve(result.data);
  });
  const failed = historyQueryOptions({ status: "failed" });
  const waiting = historyQueryOptions({ status: "queued" });
  seed(failed);
  seed(waiting);
  client.setQueryData(preferences.queryKey, { currency: "USD" });
  try {
    await synchronizeRun(client, queued);
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
    expect((await updated.promise).pages[0]).toEqual(page(summary(queued)));
    pending.resolve(Response.json(page()));
    await Bun.sleep(0);
    expect(client.getQueryData(history.queryKey).pages[0].items).toEqual([
      summary(queued),
    ]);
    expect(invalidated(waiting)).toBe(true);
    expect(invalidated(failed)).toBe(false);
    expect(invalidated(preferences)).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(2);
  } finally {
    unsubscribe();
  }
});

test("resume, pause, failure and completion invalidate relevant histories, not stage or activity updates", async () => {
  const waiting = historyQueryOptions({ status: "awaiting_clarification" });
  const active = historyQueryOptions({ status: "running" });
  const done = historyQueryOptions({ status: "completed" });
  const failed = historyQueryOptions({ status: "failed" });
  const read = async (state) => {
    globalThis.fetch = mock(async () => Response.json(state));
    await client.fetchQuery(run);
  };
  await read(queued);
  seed(history, summary(queued));
  seed(waiting);
  await read(paused);
  expect(invalidated(waiting)).toBe(true);
  expect(invalidated(history)).toBe(true);
  seed(waiting, summary(paused));
  seed(history, summary(paused));
  await synchronizeRun(client, resumed);
  expect(invalidated(waiting)).toBe(true);
  expect(invalidated(history)).toBe(true);
  seed(active);
  await read(running);
  expect(invalidated(active)).toBe(true);
  seed(history, summary(running));
  seed(active, summary(running));
  seed(done);
  seed(failed);
  const activity = {
    sequence: 5,
    timestamp: running.updated_at,
    kind: "planning_started",
    payload: {},
  };
  const activityOnly = {
    ...running,
    activities: [...running.activities, activity],
  };
  client.setQueryData(run.queryKey, activityOnly);
  await read({
    ...activityOnly,
    stage: "search",
    updated_at: "2026-12-13T07:00:09Z",
  });
  expect(invalidated(history)).toBe(false);
  expect(invalidated(active)).toBe(false);
  const terminal = {
    ...activityOnly,
    stage: "finished",
    status: "completed",
    result_kind: "brief",
    updated_at: "2026-12-13T07:02:00Z",
  };
  await read(terminal);
  expect(invalidated(history)).toBe(true);
  expect(invalidated(active)).toBe(true);
  expect(invalidated(done)).toBe(true);
  expect(invalidated(failed)).toBe(false);
  seed(history, summary(terminal));
  await synchronizeRun(client, resumed);
  expect(invalidated(history)).toBe(false);
  expect(client.getQueryData(run.queryKey).status).toBe("completed");
  const other = crypto.randomUUID();
  await synchronizeRun(client, { ...running, id: other });
  await synchronizeRun(client, {
    ...running,
    id: other,
    status: "failed",
    stage: "finished",
    updated_at: terminal.updated_at,
  });
  expect(invalidated(failed)).toBe(true);
});

test("reopening an up-to-date row uses the existing status query without refreshing history", async () => {
  seed(history, summary(running));
  globalThis.fetch = mock(async () => Response.json(running));
  await client.fetchQuery(run);
  expect(invalidated(history)).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toBe(`/api/v1/runs/${id}`);
});

test("preference reads, strict writes and idempotent clearing update only the preference cache", async () => {
  const get = capture(usePreferences);
  const put = capture(useUpdatePreferences);
  const clear = capture(useClearPreferences);
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json({ currency: null }))
    .mockResolvedValueOnce(Response.json({ currency: "INR" }))
    .mockResolvedValueOnce(Response.json(queued, { status: 202 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  expect((await get.refetch()).data).toEqual({ currency: null });
  for (const bad of [
    { currency: "usd" },
    { currency: null },
    { currency: "USD", extra: true },
  ]) {
    await expect(put.mutateAsync(bad)).rejects.toMatchObject({
      name: "ZodError",
    });
  }
  await put.mutateAsync({ currency: "INR" });
  expect(capture(usePreferences).data).toEqual({ currency: "INR" });
  await createResearch(queued.request, "key");
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual(queued.request);
  await clear.mutateAsync();
  expect(capture(usePreferences).data).toEqual({ currency: null });
  expect(fetch.mock.calls.map(([url, init]) => [url, init.method])).toEqual([
    ["/api/v1/preferences", "GET"],
    ["/api/v1/preferences", "PUT"],
    ["/api/v1/runs", "POST"],
    ["/api/v1/preferences", "DELETE"],
  ]);
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ currency: "INR" });
  expect(fetch.mock.calls[3][1].body).toBeUndefined();
});

test("older preference reads cannot overwrite serialized save and clear operations", async () => {
  const pending = Promise.withResolvers();
  const save = Promise.withResolvers();
  globalThis.fetch = mock()
    .mockImplementationOnce(() => pending.promise)
    .mockImplementationOnce(() => save.promise)
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  const read = client.fetchQuery(preferences).catch(() => {});
  const put = capture(useUpdatePreferences).mutateAsync({ currency: "USD" });
  const clear = capture(useClearPreferences).mutateAsync();
  await Bun.sleep(0);
  expect(fetch.mock.calls.map(([, init]) => init.method)).toEqual([
    "GET",
    "PUT",
  ]);
  save.resolve(Response.json({ currency: "USD" }));
  await Promise.all([put, clear]);
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  pending.resolve(Response.json({ currency: "INR" }));
  await read;
  expect(client.getQueryData(preferences.queryKey)).toEqual({ currency: null });
});

test("a preference store outage or malformed success cannot simulate a reset", async () => {
  client.setQueryData(preferences.queryKey, { currency: "USD" });
  globalThis.fetch = mock()
    .mockResolvedValueOnce(
      Response.json(
        {
          error: {
            code: "PREFERENCES_UNAVAILABLE",
            message: "Unavailable",
            details: null,
            request_id: "req",
          },
        },
        { status: 503 },
      ),
    )
    .mockResolvedValueOnce(Response.json({ currency: null }));
  await expect(
    capture(useClearPreferences).mutateAsync(),
  ).rejects.toMatchObject({
    status: 503,
    error: { code: "PREFERENCES_UNAVAILABLE" },
  });
  await expect(
    capture(useUpdatePreferences).mutateAsync({ currency: "INR" }),
  ).rejects.toMatchObject({ kind: "invalid_response" });
  expect(client.getQueryData(preferences.queryKey)).toEqual({
    currency: "USD",
  });
  expect(fetch).toHaveBeenCalledTimes(2);
});

test("history-only deadlines prune every cached list without refetching or changing page boundaries", () => {
  jest.useFakeTimers();
  globalThis.fetch = mock();
  const now = Date.now();
  const first = {
    ...summary(paused),
    expires_at: new Date(now + 1000).toISOString(),
  };
  const second = {
    ...summary(running),
    id: crypto.randomUUID(),
    status: "failed",
    expires_at: new Date(now + 2000).toISOString(),
  };
  const keep = { ...summary(queued), id: crypto.randomUUID() };
  const waiting = historyQueryOptions({ status: "awaiting_clarification" });
  seed(waiting, first);
  client.setQueryData(history.queryKey, {
    pages: [{ items: [first], next_cursor: "opaque" }, page(second, keep)],
    pageParams: [undefined, "opaque"],
  });
  const updated = client.getQueryState(history.queryKey).dataUpdatedAt;
  expect(client.getQueryData(run.queryKey)).toBeUndefined();
  jest.advanceTimersByTime(1000);
  expect(client.getQueryData(waiting.queryKey).pages).toEqual([page()]);
  expect(client.getQueryData(history.queryKey).pages[1]).toEqual(
    page(second, keep),
  );
  jest.advanceTimersByTime(1000);
  expect(client.getQueryData(history.queryKey)).toEqual({
    pages: [{ items: [], next_cursor: "opaque" }, page(keep)],
    pageParams: [undefined, "opaque"],
  });
  expect(client.getQueryState(history.queryKey).dataUpdatedAt).toBe(updated);
  expect(fetch).not.toHaveBeenCalled();
});

test("expired pauses disappear from status and history, but resume supersedes the old deadline", async () => {
  jest.useFakeTimers();
  const expires_at = new Date(Date.now() + 500).toISOString();
  const waiting = { ...paused, expires_at };
  const other = { ...waiting, id: crypto.randomUUID() };
  client.setQueryData(run.queryKey, waiting);
  const otherKey = runQueryOptions(other.id).queryKey;
  client.setQueryData(otherKey, other);
  await synchronizeRun(client, resumed);
  seed(history, summary(resumed), summary(other));
  jest.advanceTimersByTime(500);
  expect(client.getQueryData(otherKey)).toBeUndefined();
  expect(client.getQueryData(run.queryKey)).toEqual(resumed);
  expect(client.getQueryData(history.queryKey).pages).toEqual([
    page(summary(resumed)),
  ]);
});

test("late history responses and suspended timers never expose expired summaries", () => {
  jest.useFakeTimers();
  const now = Date.now();
  const old = {
    ...summary(paused),
    expires_at: new Date(now - 100).toISOString(),
  };
  const soon = {
    ...summary(running),
    id: crypto.randomUUID(),
    expires_at: new Date(now + 500).toISOString(),
  };
  seed(history, old, soon);
  expect(client.getQueryData(history.queryKey).pages).toEqual([page(soon)]);
  jest.setSystemTime(now + 501);
  expect(capture(useHistory).data.pages).toEqual([page()]);
});

test("preferences page renders saved currency and unset states honestly", () => {
  client.setQueryData(preferences.queryKey, { currency: "INR" });
  const savedHtml = renderToString(
    createElement(
      QueryClientProvider,
      { client },
      createElement(PreferencesPage),
    ),
  );
  expect(savedHtml).toContain("Saved: INR");
  expect(savedHtml).toContain("Save currency");
  expect(savedHtml).toContain("Reset preference");

  client.setQueryData(preferences.queryKey, { currency: null });
  const unsetHtml = renderToString(
    createElement(
      QueryClientProvider,
      { client },
      createElement(PreferencesPage),
    ),
  );
  expect(unsetHtml).toContain("Unset (market native)");
});
