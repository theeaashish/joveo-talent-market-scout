import { afterEach, expect, jest, mock, test } from "bun:test";
import {
  InfiniteQueryObserver,
  QueryClientProvider,
} from "@tanstack/react-query";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { makeQueryClient } from "../src/providers/query-provider";
import { runQueryOptions } from "../src/modules/research/api";
import { reportSchema } from "../src/modules/research/report-schema";
import { evidencePageSchema } from "../src/modules/research/evidence-schema";
import {
  evidenceQueryOptions,
  markdownQueryOptions,
  reportQueryOptions,
} from "../src/modules/research/outputs";
import {
  useEvidence,
  useMarkdownReport,
  useReport,
} from "../src/modules/research/hooks/use-outputs";
import { id, running, paused, queued } from "./research-fixtures";
import brief from "./fixtures/brief.json";
import empty from "./fixtures/no-evidence.json";
import evidence from "./fixtures/evidence.json";

const client = makeQueryClient();
const originalFetch = globalThis.fetch;
const run = runQueryOptions(id);
const completed = {
  ...running,
  request: brief.run_notes.request,
  resolved_scope: brief.scope,
  updated_at: "2026-12-13T07:02:00Z",
  status: "completed",
  stage: "finished",
  result_kind: "brief",
  expires_at: "2099-01-01T00:00:00Z",
};
const report = reportQueryOptions(id);
const markdown = markdownQueryOptions(id);
const fact_id = "skill.postgresql";
const support = evidenceQueryOptions(id, { fact_id, limit: 1 });
const base = evidenceQueryOptions(id, { fact_id, limit: 1, set: "base" });
const cursor = "next/+%?=&";

afterEach(() => {
  client.clear();
  jest.useRealTimers();
  globalThis.fetch = originalFetch;
});

function hooks(requested) {
  let result;
  function Probe() {
    result = [
      useReport(id),
      useMarkdownReport(id, requested),
      useEvidence(id, { fact_id, limit: 1 }),
    ];
    return null;
  }
  renderToString(
    createElement(QueryClientProvider, { client }, createElement(Probe)),
  );
  return result;
}

test("only authoritative completion enables reads, including after a terminal activity", async () => {
  globalThis.fetch = mock();
  const activity = {
    sequence: 5,
    timestamp: completed.updated_at,
    kind: "completed",
    payload: { result_kind: "brief" },
  };
  for (const state of [
    queued,
    paused,
    { ...running, activities: [...running.activities, activity] },
    { ...running, status: "failed" },
  ]) {
    client.setQueryData(run.queryKey, state);
    expect(hooks(true).every((query) => !query.isEnabled)).toBe(true);
    await expect(client.fetchQuery(report)).rejects.toMatchObject({
      status: 409,
    });
    await expect(client.fetchInfiniteQuery(support)).rejects.toMatchObject({
      status: 409,
    });
  }
  expect(fetch).not.toHaveBeenCalled();
  client.setQueryData(run.queryKey, completed);
  expect(hooks().map((query) => query.isEnabled)).toEqual([true, false, true]);
  expect(hooks(true).every((query) => query.isEnabled)).toBe(true);
});

test("canonical reports preserve decimal strings, references, attribution, and separate on-demand Markdown", async () => {
  client.setQueryData(run.queryKey, completed);
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(brief))
    .mockResolvedValueOnce(
      new Response("# Data Analyst\n\n80.0%\n", {
        headers: { "Content-Type": "text/markdown" },
      }),
    );
  expect(await client.fetchQuery(report)).toEqual(brief);
  expect(await client.fetchQuery(reportQueryOptions(id.toUpperCase()))).toEqual(
    brief,
  );
  const [json, md] = hooks();
  expect(json.data.metrics.median).toBe("70000.00");
  expect(json.data.insights.at(-1).fact_ids).toEqual(["skill.python"]);
  expect(md.data).toBeUndefined();
  expect((await md.refetch()).data).toBe("# Data Analyst\n\n80.0%\n");
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    `/api/v1/runs/${id}/result?format=json`,
    `/api/v1/runs/${id}/result?format=markdown`,
  ]);
  expect(client.getQueryData(report.queryKey)).toEqual(brief);
  expect(client.getQueryData(markdown.queryKey)).toBeString();
});

test("no_evidence keeps its own fields, rejects brief fields and permits empty evidence", async () => {
  client.setQueryData(run.queryKey, {
    ...completed,
    result_kind: "no_evidence",
  });
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(empty))
    .mockResolvedValueOnce(Response.json({ items: [], next_cursor: null }));
  expect(await client.fetchQuery(report)).toEqual(empty);
  expect(
    reportSchema.safeParse({ ...empty, metrics: brief.metrics }).success,
  ).toBe(false);
  const result = await client.fetchInfiniteQuery(evidenceQueryOptions(id));
  expect(result.pages[0].items).toEqual([]);
});

test("mismatched identity, kind and malformed metadata cannot seed a report", async () => {
  client.setQueryData(run.queryKey, completed);
  for (const bad of [
    { ...brief, run_id: crypto.randomUUID() },
    empty,
    { ...brief, metrics: { ...brief.metrics, q1: 58000 } },
    { ...brief, outlook: { ...brief.outlook, confidence: "Likely" } },
    { ...brief, run_notes: { ...brief.run_notes, usage: [{}] } },
  ]) {
    globalThis.fetch = async () => Response.json(bad);
    await expect(client.fetchQuery(report)).rejects.toMatchObject({
      kind: "invalid_response",
    });
    expect(client.getQueryData(report.queryKey)).toBeUndefined();
  }
});

test("evidence passes opaque cursors, preserves order and isolates fact, set, page size and run", async () => {
  client.setQueryData(run.queryKey, completed);
  const [first, second] = evidence.items;
  globalThis.fetch = mock()
    .mockResolvedValueOnce(
      Response.json({ items: [first], next_cursor: cursor }),
    )
    .mockResolvedValueOnce(
      Response.json({ items: [second], next_cursor: null }),
    )
    .mockResolvedValueOnce(Response.json({ items: [first], next_cursor: null }))
    .mockResolvedValueOnce(
      Response.json({
        items: [{ ...second, calculation: null, extraction: null }],
        next_cursor: null,
      }),
    );
  const observer = new InfiniteQueryObserver(client, support);
  expect((await observer.refetch()).hasNextPage).toBe(true);
  const result = await observer.fetchNextPage();
  expect(result.hasNextPage).toBe(false);
  expect(result.data.pages.flatMap((page) => page.items)).toEqual(
    evidence.items,
  );
  expect(result.data.pageParams).toEqual([undefined, cursor]);
  await client.fetchInfiniteQuery(base);
  await client.fetchInfiniteQuery(evidenceQueryOptions(id));
  const params = fetch.mock.calls.map(([url]) => {
    const parsed = new URL(url, "http://localhost");
    expect(parsed.pathname).toBe(`/api/v1/runs/${id}/evidence`);
    return Object.fromEntries(parsed.searchParams);
  });
  const filter = { fact_id, set: "support", limit: "1" };
  expect(params).toEqual([
    filter,
    { ...filter, cursor },
    { ...filter, set: "base" },
    { set: "support", limit: "20" },
  ]);
  expect(client.getQueryData(support.queryKey).pages).toHaveLength(2);
  for (const options of [
    evidenceQueryOptions(id, { fact_id }),
    evidenceQueryOptions(id, { fact_id: "pay", limit: 1 }),
    evidenceQueryOptions(crypto.randomUUID(), { fact_id, limit: 1 }),
  ]) {
    expect(client.getQueryData(options.queryKey)).toBeUndefined();
  }
  expect(() => evidenceQueryOptions(id, { limit: 101 })).toThrow();
  expect(() => evidenceQueryOptions(id, { fact_id: "" })).toThrow();
});

test("evidence validates origins, extraction identity, pay and per-fact calculation", async () => {
  const row = evidence.items[0];
  for (const changes of [
    { origins: [{}] },
    { extraction: { ...row.extraction, evidence_id: "other" } },
    { pay: { ...row.pay, annual: 52000 } },
    { calculation: { ...row.calculation, coverage: "5" } },
  ]) {
    expect(
      evidencePageSchema.safeParse({
        items: [{ ...row, ...changes }],
        next_cursor: null,
      }).success,
    ).toBe(false);
  }
  client.setQueryData(run.queryKey, completed);
  globalThis.fetch = async () =>
    Response.json({
      items: [{ ...row, calculation: null }],
      next_cursor: null,
    });
  await expect(client.fetchInfiniteQuery(support)).rejects.toMatchObject({
    kind: "invalid_response",
  });
});

test("expiry evicts active and inactive formats, cancels pagination and blocks late results", async () => {
  jest.useFakeTimers();
  client.setQueryData(run.queryKey, {
    ...completed,
    expires_at: new Date(Date.now() + 1000).toISOString(),
  });
  client.setQueryData(report.queryKey, brief);
  client.setQueryData(markdown.queryKey, "# Brief");
  client.setQueryData(support.queryKey, {
    pages: [{ items: [evidence.items[0]], next_cursor: cursor }],
    pageParams: [undefined],
  });
  const deferred = Promise.withResolvers();
  globalThis.fetch = mock(() => deferred.promise);
  const observer = new InfiniteQueryObserver(client, support);
  const unsubscribe = observer.subscribe(() => {});
  try {
    const pending = observer.fetchNextPage();
    expect(hooks()[0].data).toEqual(brief);
    jest.advanceTimersByTime(1000);
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
    deferred.resolve(
      Response.json({ items: [evidence.items[1]], next_cursor: null }),
    );
    await pending;
    for (const { queryKey } of [report, markdown, support])
      expect(client.getQueryData(queryKey)).toBeUndefined();
    for (const query of hooks(true)) {
      expect(query.isExpired).toBe(true);
      expect(query.isEnabled).toBe(false);
      expect(query.data).toBeUndefined();
    }
    await expect(client.fetchQuery(report)).rejects.toMatchObject({
      status: 404,
    });
    expect(fetch).toHaveBeenCalledTimes(1);
  } finally {
    unsubscribe();
  }
});

test("unknown facts are isolated, Markdown errors retain envelopes, missing runs purge all outputs", async () => {
  client.setQueryData(run.queryKey, completed);
  client.setQueryData(report.queryKey, brief);
  const failure = (status, code) =>
    Response.json(
      { error: { code, message: code, details: null, request_id: "req-1" } },
      { status },
    );
  globalThis.fetch = mock()
    .mockResolvedValueOnce(failure(404, "NOT_FOUND"))
    .mockResolvedValueOnce(failure(409, "RESULT_UNAVAILABLE"))
    .mockResolvedValueOnce(failure(404, "NOT_FOUND"));
  await expect(client.fetchInfiniteQuery(support)).rejects.toMatchObject({
    status: 404,
  });
  expect(client.getQueryData(report.queryKey)).toEqual(brief);
  await expect(client.fetchQuery(markdown)).rejects.toMatchObject({
    status: 409,
    error: { code: "RESULT_UNAVAILABLE" },
  });
  await expect(client.fetchQuery(run)).rejects.toMatchObject({ status: 404 });
  expect(client.getQueryData(report.queryKey)).toBeUndefined();
  expect(hooks(true).every((query) => !query.isEnabled)).toBe(true);
});

test("a failed background read hides stale output and retains its HTTP error", async () => {
  client.setQueryData(run.queryKey, completed);
  client.setQueryData(report.queryKey, brief);
  globalThis.fetch = async () =>
    Response.json(
      {
        error: {
          code: "NOT_FOUND",
          message: "Not found",
          details: null,
          request_id: null,
        },
      },
      { status: 404 },
    );
  await hooks()[0].refetch();
  const [result] = hooks();
  expect(result.error.status).toBe(404);
  expect(result.data).toBeUndefined();
});

test("a delayed expiry timer cannot expose cached data or accept a late response", async () => {
  jest.useFakeTimers();
  const expires = Date.now() + 1000;
  client.setQueryData(run.queryKey, {
    ...completed,
    expires_at: new Date(expires).toISOString(),
  });
  client.setQueryData(report.queryKey, brief);
  const pending = Promise.withResolvers();
  globalThis.fetch = mock(() => pending.promise);
  const loading = client.fetchQuery(markdown);
  jest.setSystemTime(expires);
  expect(hooks()[0].data).toBeUndefined();
  pending.resolve(new Response("# Too late"));
  await expect(loading).rejects.toMatchObject({ status: 404 });
  expect(client.getQueryData(markdown.queryKey)).toBeUndefined();
});

test("temporary status failures preserve completed outputs only through their deadline", async () => {
  jest.useFakeTimers();
  client.setQueryData(run.queryKey, {
    ...completed,
    expires_at: new Date(Date.now() + 500).toISOString(),
  });
  client.setQueryData(report.queryKey, brief);
  client.setQueryData(markdown.queryKey, "# Saved");
  const pages = { pages: [evidence], pageParams: [undefined] };
  client.setQueryData(support.queryKey, pages);
  for (const status of [0, 408, 429, 500, 503]) {
    globalThis.fetch = async () => {
      if (!status) throw new TypeError("Offline");
      return new Response(null, { status });
    };
    await expect(client.fetchQuery({ ...run, retry: false })).rejects.toThrow();
    expect(hooks().map((query) => query.data)).toEqual([
      brief,
      "# Saved",
      pages,
    ]);
  }
  jest.advanceTimersByTime(500);
  expect(
    hooks().every((query) => query.isExpired && query.data === undefined),
  ).toBe(true);
});

test("authorization and missing status errors still block cached reports", async () => {
  for (const status of [401, 403, 404, 410]) {
    client.setQueryData(run.queryKey, completed);
    client.setQueryData(report.queryKey, brief);
    globalThis.fetch = mock(async () => new Response(null, { status }));
    await expect(client.fetchQuery(run)).rejects.toMatchObject({ status });
    expect(hooks()[0].data).toBeUndefined();
    expect(client.getQueryData(report.queryKey)).toBeUndefined();
    await expect(client.fetchQuery(report)).rejects.toMatchObject({ status });
    expect(fetch).toHaveBeenCalledTimes(1);
  }
});
