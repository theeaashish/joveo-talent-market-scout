import { afterEach, expect, jest, mock, test } from "bun:test";
import {
  InfiniteQueryObserver,
  QueryClientProvider,
} from "@tanstack/react-query";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { ResearchActivity } from "../src/components/research/activity";
import { SearchSummary } from "../src/components/research/search-summary";
import { runViewSchema } from "../src/modules/research/schemas";
import { ResearchResults } from "../src/components/research/research-results";
import { ResearchJobs } from "../src/components/research/research-jobs";
import { ResearchReport } from "../src/components/research/research-report";
import {
  collectTraceableFacts,
  formatExtractedWorkArrangement,
} from "../src/components/research/format";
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

test("completed research renders Markdown and hides expired reports", () => {
  const render = () =>
    renderToString(
      createElement(
        QueryClientProvider,
        { client },
        createElement(ResearchReport, { id }),
      ),
    );
  client.setQueryData(run.queryKey, completed);
  expect(render()).toContain("Loading report");
  client.setQueryData(
    markdown.queryKey,
    "# Market brief\n\n- **Hiring**\n\n| Skill | Count |\n| --- | --- |\n| SQL | 12 |",
  );
  const html = render();
  expect(html).toContain("<h1");
  expect(html).toContain("<ul");
  expect(html).toContain(">Hiring<");
  expect(html).toContain("<table");
  expect(html).toContain("SQL");

  client.setQueryData(run.queryKey, {
    ...completed,
    expires_at: "2000-01-01T00:00:00Z",
  });
  expect(render()).toContain("expired");
  expect(render()).not.toContain("Market brief");
});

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

test("live activity shows the newest backend batch and keeps prior events accessible", () => {
  const html = renderToString(
    createElement(ResearchActivity, {
      run: {
        ...running,
        activities: [
          ...running.activities,
          {
            sequence: 9,
            timestamp: running.updated_at,
            kind: "batch_finished",
            payload: { batch: 3, analysed: 12, failed: 1, skipped: 2 },
          },
        ],
      },
    }),
  );
  expect(html).toContain("Batch 3 · 12 analyzed · 1 failed · 2 skipped");
  expect(html).toContain("Received your answers");
});

test("results open on the structured report independently of Markdown and evidence shows fact calculations", () => {
  client.setQueryData(run.queryKey, completed);
  client.setQueryData(report.queryKey, brief);
  const render = (component, props = {}) =>
    renderToString(
      createElement(
        QueryClientProvider,
        { client },
        createElement(component, { id, report: brief, ...props }),
      ),
    );
  const html = render(ResearchResults);
  expect(html).toContain(brief.insights[0].text);
  expect(html).toContain(brief.recommendations.title);
  expect(html).toContain("Evidence");
  expect(html).not.toContain("Filter by skill");

  client.setQueryData(evidenceQueryOptions(id).queryKey, {
    pages: [
      {
        items: evidence.items.map((item) => ({ ...item, calculation: null })),
        next_cursor: "more",
      },
    ],
    pageParams: [undefined],
  });
  const jobs = render(ResearchJobs);
  expect(jobs).toContain("Atlas");
  expect(jobs).toContain("Filter by skill");
  expect(jobs).toContain("Load more jobs");

  client.setQueryData(
    evidenceQueryOptions(id, { fact_id, set: "support" }).queryKey,
    {
      pages: [evidence],
      pageParams: [undefined],
    },
  );
  const filtered = render(ResearchJobs, { fact: fact_id, factSet: "support" });
  expect(filtered).toContain("distinct mentions");
  expect(filtered).toContain("Low confidence");
});

test("no_evidence and missing salary briefs render accurate coverage without fabricated charts", () => {
  client.setQueryData(run.queryKey, {
    ...completed,
    result_kind: "no_evidence",
  });
  client.setQueryData(report.queryKey, empty);
  const noEvidenceHtml = renderToString(
    createElement(
      QueryClientProvider,
      { client },
      createElement(ResearchReport, { id, report: empty }),
    ),
  );
  expect(noEvidenceHtml).toContain("No matching evidence found");
  expect(noEvidenceHtml).toContain(empty.next_search);
  expect(noEvidenceHtml).toContain("Research notes, coverage");

  const noPayBrief = {
    ...brief,
    metrics: {
      ...brief.metrics,
      d: 0,
      c: 0,
      disclosure: "0.0",
      q1: null,
      median: null,
      q3: null,
      unavailable: { pay: "No disclosed salary data." },
    },
  };
  const noPayHtml = renderToString(
    createElement(
      QueryClientProvider,
      { client },
      createElement(ResearchReport, { id, report: noPayBrief }),
    ),
  );
  expect(noPayHtml).toContain("Undisclosed");
  expect(noPayHtml).toContain("zero collected postings included salary data");
});

test("traceable facts and work arrangement formatting stay faithful to backend data", () => {
  const facts = collectTraceableFacts(brief);
  const ids = facts.map((item) => item.id);
  expect(ids).toContain("volume");
  expect(ids).toContain("recent");
  expect(ids).toContain("pay");
  expect(ids).toContain("disclosure");
  expect(ids).toContain("employer.1");
  expect(ids).toContain("skill.postgresql");

  expect(formatExtractedWorkArrangement("remote")).toBe("Remote");
  expect(formatExtractedWorkArrangement("on_site")).toBe("On-site");
  expect(formatExtractedWorkArrangement("Flexible")).toBe("Flexible");
  expect(formatExtractedWorkArrangement("Flexible")).not.toBe("All work modes");
  expect(formatExtractedWorkArrangement(null)).toBeNull();
});

test("failed runs explain overlapping exclusions and distinguish skill preferences", () => {
  const failed = runViewSchema.parse({
    ...running,
    status: "failed",
    resolved_scope: {
      ...running.resolved_scope,
      required_skills: ["Python"],
      preferred_skills: ["AWS"],
    },
    activities: [
      {
        kind: "search_finished",
        sequence: 1,
        timestamp: running.updated_at,
        payload: {
          raw: 20,
          duplicates: 0,
          eligible: 0,
          reason: "BUDGET",
          exclusions: { "skill:Python": 18, location: 5 },
        },
      },
    ],
  });
  const html = renderToString(createElement(SearchSummary, { run: failed }));
  expect(html).toContain("Search limit reached");
  expect(html).toContain("No confirmed match for Python");
  expect(html).toContain("AWS");
  expect(html).toContain("Location");
  expect(html).toContain("18");
});

test("ranked jobs have a separate cache and request order", async () => {
  client.setQueryData(run.queryKey, completed);
  globalThis.fetch = mock(async () =>
    Response.json({ items: [], next_cursor: null }),
  );
  const ranked = evidenceQueryOptions(id, { order: "relevance" });
  await client.fetchInfiniteQuery(ranked);
  expect(fetch.mock.calls[0][0]).toContain("order=relevance");
  expect(
    client.getQueryData(evidenceQueryOptions(id).queryKey),
  ).toBeUndefined();
});

test("results wait for the JSON report instead of defaulting to Markdown while loading", () => {
  client.setQueryData(run.queryKey, completed);
  const fetchMock = mock(async () => Response.json(brief));
  globalThis.fetch = fetchMock;

  const loadingHtml = renderToString(
    createElement(
      QueryClientProvider,
      { client },
      createElement(ResearchResults, { id }),
    ),
  );
  expect(loadingHtml).toContain("Loading report");
  expect(
    fetchMock.mock.calls.some(([url]) =>
      String(url).includes("format=markdown"),
    ),
  ).toBe(false);

  client.setQueryData(report.queryKey, brief);
  const readyHtml = renderToString(
    createElement(
      QueryClientProvider,
      { client },
      createElement(ResearchResults, { id }),
    ),
  );
  expect(readyHtml).toContain(brief.insights[0].text);
  expect(readyHtml).toMatch(/aria-pressed="true"[^>]*>Brief<\/button>/);
});
