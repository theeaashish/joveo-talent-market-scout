import { afterEach, expect, mock, test } from "bun:test";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import {
  QueryClient,
  QueryClientProvider,
  QueryObserver,
  environmentManager,
} from "@tanstack/react-query";
import { runQueryOptions, synchronizeRun } from "../src/modules/research/api";
import { clarificationResponseSchema } from "../src/modules/research/schemas";
import { useResearch } from "../src/modules/research/hooks/use-research";
import { useResumeResearch } from "../src/modules/research/hooks/use-resume-research";
import {
  id,
  pause,
  reply,
  queued,
  paused,
  resumed,
  running,
} from "./research-fixtures";

const push = mock();
const router = { push, bfcacheId: "initial" };
mock.module("next/navigation", () => ({ useRouter: () => router }));
const { DashboardComposer } =
  await import("../src/components/dashboard/dashboard-composer");
const { ResearchComposer } =
  await import("../src/components/research/research-composer");
const { useCreateResearch } =
  await import("../src/modules/research/hooks/use-create-research");
const originalFetch = globalThis.fetch;
const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
const options = runQueryOptions(id);
const key = options.queryKey;

afterEach(() => {
  globalThis.fetch = originalFetch;
  push.mockClear();
  router.bfcacheId = "initial";
  client.clear();
});

function capture(useHook) {
  let hook;
  function Probe() {
    hook = useHook();
    return null;
  }
  renderToString(
    createElement(QueryClientProvider, { client }, createElement(Probe)),
  );
  return hook;
}

async function waitFor(predicate) {
  const deadline = Date.now() + 5000;
  while (!predicate()) {
    if (Date.now() > deadline)
      throw new Error("Timed out waiting for query state");
    await Bun.sleep(10);
  }
}

async function settled() {
  await waitFor(() => !client.isMutating());
  return client.getMutationCache().getAll().at(-1).state;
}

function failure(status, code) {
  return Response.json(
    { error: { code, message: code, details: null, request_id: "request" } },
    { status },
  );
}

test("a fresh dashboard visit remounts the composer while rerenders preserve drafts", () => {
  function composerKey() {
    const content = capture(DashboardComposer).props.children;
    return content.props.children.find(
      (child) => child.type === ResearchComposer,
    ).key;
  }

  const initialKey = composerKey();
  expect(composerKey()).toBe(initialKey);
  router.bfcacheId = "new-research";
  expect(composerKey()).not.toBe(initialKey);
});

test("accepted creation validates input, seeds the server ID and navigates once", async () => {
  globalThis.fetch = mock(async () => Response.json(queued, { status: 202 }));
  const create = capture(useCreateResearch);
  create.submit({ role: "Engineer", review_plan: true });
  expect((await settled()).error.name).toBe("ZodError");
  expect(fetch).not.toHaveBeenCalled();
  create.submit(queued.request);
  create.submit(queued.request);
  expect((await settled()).status).toBe("success");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual(queued.request);
  expect(client.getQueryData(key)).toEqual(queued);
  expect(push).toHaveBeenCalledWith(`/research/${id}`);
});

test("creation opens a seeded run without waiting for an active status refetch", async () => {
  client.setQueryData(key, queued);
  const observer = new QueryObserver(client, {
    ...options,
    refetchOnMount: false,
  });
  const unsubscribe = observer.subscribe(() => {});
  const refresh = Promise.withResolvers();
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(running))
    .mockReturnValueOnce(refresh.promise);
  try {
    capture(useCreateResearch).submit(queued.request);
    await waitFor(() => push.mock.calls.length || fetch.mock.calls.length > 1);
    expect(push).toHaveBeenCalledWith(`/research/${id}`);
    expect(client.getQueryData(key)).toEqual(running);
  } finally {
    refresh.resolve(Response.json(running));
    await settled();
    unsubscribe();
  }
});

test("ambiguous creation locks edits and retries the exact key and payload until replay", async () => {
  globalThis.fetch = mock()
    .mockRejectedValueOnce(new TypeError())
    .mockResolvedValueOnce(new Response("{"))
    .mockResolvedValueOnce(Response.json(running));
  const create = capture(useCreateResearch);
  const request = {
    role: "Engineer",
    target: 100,
    review_plan: false,
    required_skills: ["CAD"],
  };
  create.submit(request);
  request.required_skills.push("GIS");
  expect((await settled()).error.kind).toBe("network");
  create.submit(request);
  create.retry();
  create.retry();
  expect((await settled()).error.kind).toBe("invalid_response");
  create.retry();
  expect((await settled()).status).toBe("success");
  expect(fetch).toHaveBeenCalledTimes(3);
  const attempts = fetch.mock.calls.map(([, init]) => [
    init.headers.get("Idempotency-Key"),
    init.body,
  ]);
  expect(attempts[0][0]).toMatch(/^[a-f0-9-]{36}$/);
  expect(JSON.parse(attempts[0][1])).toEqual({
    ...request,
    required_skills: ["CAD"],
  });
  expect(attempts).toEqual(Array(3).fill(attempts[0]));
  expect(client.getQueryData(key)).toEqual(running);
  expect(push).toHaveBeenCalledTimes(1);
});

test("key conflicts and expiry surface without another request", async () => {
  for (const code of ["KEY_EXPIRED", "KEY_CONFLICT"]) {
    globalThis.fetch = mock(async () => failure(409, code));
    const create = capture(useCreateResearch);
    create.submit(queued.request);
    expect((await settled()).error.error.code).toBe(code);
    create.retry();
    expect(fetch).toHaveBeenCalledTimes(1);
  }
});

test("dynamic answer validation preserves free text and distinguishes structured choices", () => {
  const schema = clarificationResponseSchema(pause);
  expect(schema.parse(reply)).toEqual(reply);
  const check = (value) =>
    schema.safeParse({
      ...reply,
      answers: { ...reply.answers, market: value },
    });
  for (const value of [
    "",
    "  ",
    "oThEr",
    "a@b",
    "https://x",
    "12345678",
    "tab\t",
    "a".repeat(241),
    { option: "Unknown" },
    { option: "Other" },
    { option: "Other", text: "OTHER" },
    { option: "All of Texas", text: "x" },
  ]) {
    const result = check(value);
    expect(result.success).toBe(false);
    expect(result.error.issues[0].path.slice(0, 2)).toEqual([
      "answers",
      "market",
    ]);
  }
  expect(check(" " + "🌍".repeat(240) + " ").data.answers.market).toBe(
    "🌍".repeat(240),
  );
  expect(check({ option: " All of Texas ", text: null }).success).toBe(true);
  expect(check("Dallas").success).toBe(true);
  for (const answers of [{}, { ...reply.answers, extra: "value" }]) {
    expect(schema.safeParse({ ...reply, answers }).success).toBe(false);
  }
  expect(schema.safeParse({ ...reply, pause_id: "old" }).success).toBe(false);
});

test("resume accepts only the active pause, prevents duplicates and supports a second round", async () => {
  client.setQueryData(key, paused);
  const resume = capture(() => useResumeResearch(id));
  const second = {
    ...pause,
    pause_id: "second",
    questions: [pause.questions[1]],
  };
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(resumed, { status: 202 }))
    .mockResolvedValueOnce(Response.json(running, { status: 202 }));
  resume.submit(reply);
  resume.submit(reply);
  await settled();
  expect(client.getQueryData(key)).toEqual(resumed);
  client.setQueryData(key, { ...paused, pause: second });
  resume.submit(reply);
  expect((await settled()).error.name).toBe("ZodError");
  const next = { ...reply, pause_id: "second", answers: { market: "Austin" } };
  resume.submit(next);
  await settled();
  expect(
    fetch.mock.calls.map(([url, init]) => [url, JSON.parse(init.body)]),
  ).toEqual([reply, next].map((body) => [`/api/v1/runs/${id}/resume`, body]));
  expect(client.getQueryData(key)).toEqual(running);
  expect(push).not.toHaveBeenCalled();
});

test("uncertain resume replays the original receipt even after a newer pause appears", async () => {
  client.setQueryData(key, paused);
  const resume = capture(() => useResumeResearch(id));
  const next = { ...paused, pause: { ...pause, pause_id: "next" } };
  globalThis.fetch = mock()
    .mockRejectedValueOnce(new TypeError())
    .mockResolvedValueOnce(Response.json(next));
  const draft = structuredClone(reply);
  resume.submit(draft);
  await settled();
  draft.answers.market = "Edited";
  client.setQueryData(key, next);
  resume.retry();
  await settled();
  expect(fetch.mock.calls.map(([, init]) => JSON.parse(init.body))).toEqual([
    reply,
    reply,
  ]);
  expect(client.getQueryData(key)).toEqual(next);
});

test("stale or conflicting answers refresh only the active run without resubmitting", async () => {
  for (const code of ["STALE_PAUSE", "REPLY_CONFLICT"]) {
    client.removeQueries({ queryKey: key, exact: true });
    client.setQueryData(key, paused);
    const observer = new QueryObserver(client, {
      ...options,
      refetchOnMount: false,
    });
    const unsubscribe = observer.subscribe(() => {});
    globalThis.fetch = mock()
      .mockResolvedValueOnce(failure(409, code))
      .mockResolvedValueOnce(Response.json(running));
    const resume = capture(() => useResumeResearch(id));
    resume.submit(reply);
    expect((await settled()).error.error.code).toBe(code);
    expect(fetch.mock.calls.map(([, init]) => init.method)).toEqual([
      "POST",
      "GET",
    ]);
    expect(client.getQueryData(key)).toEqual(running);
    unsubscribe();
  }
});

test("late reads are cancelled and an older replay cannot regress persisted activities", async () => {
  let resolve;
  globalThis.fetch = mock(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  const read = client.fetchQuery(options).catch(() => {});
  const signal = fetch.mock.calls[0][1].signal;
  await synchronizeRun(client, running);
  expect(signal.aborted).toBe(true);
  resolve(Response.json(paused));
  await read;
  await synchronizeRun(client, resumed);
  expect(client.getQueryData(key)).toEqual(running);
});

test("fresh status reads recover complete data, reject foreign IDs and stop on 404", async () => {
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(running))
    .mockResolvedValueOnce(
      Response.json({ ...running, id: crypto.randomUUID() }),
    )
    .mockResolvedValueOnce(failure(404, "NOT_FOUND"));
  expect(await client.fetchQuery(options)).toEqual(running);
  await expect(client.fetchQuery(options)).rejects.toMatchObject({
    kind: "invalid_response",
  });
  await expect(client.fetchQuery(options)).rejects.toMatchObject({
    status: 404,
  });
  expect(
    options.refetchInterval(client.getQueryCache().find({ queryKey: key })),
  ).toBe(false);
  expect(() => runQueryOptions("invalid")).toThrow();
});

test("polling observes queued and running, then pauses and restarts after resume", async () => {
  const wasServer = environmentManager.isServer();
  environmentManager.setIsServer(() => false);
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(queued))
    .mockResolvedValueOnce(Response.json({ ...queued, status: "running" }))
    .mockResolvedValueOnce(Response.json(paused));
  const observer = new QueryObserver(client, options);
  const unsubscribe = observer.subscribe(() => {});
  try {
    await waitFor(
      () => client.getQueryData(key)?.status === "awaiting_clarification",
    );
    expect(fetch).toHaveBeenCalledTimes(3);
    for (const status of ["awaiting_clarification", "failed", "completed"]) {
      expect(options.refetchInterval({ state: { data: { status } } })).toBe(
        false,
      );
    }
    globalThis.fetch = mock(async () => Response.json(running));
    await synchronizeRun(client, resumed);
    expect(
      options.refetchInterval(client.getQueryCache().find({ queryKey: key })),
    ).toBe(1500);
  } finally {
    unsubscribe();
    environmentManager.setIsServer(() => wasServer);
  }
}, 7000);

test("capacity exposes Retry-After and abandoning an attempt uses a new key", async () => {
  const blocked = failure(429, "CAPACITY_EXCEEDED");
  blocked.headers.set("Retry-After", "5");
  globalThis.fetch = mock()
    .mockResolvedValueOnce(blocked)
    .mockResolvedValueOnce(Response.json(queued, { status: 202 }));
  const create = capture(useCreateResearch);
  create.submit(queued.request);
  const { error } = await settled();
  expect(error.error.code).toBe("CAPACITY_EXCEEDED");
  expect(error.headers.get("Retry-After")).toBe("5");
  expect(fetch).toHaveBeenCalledTimes(1);
  create.reset();
  create.submit({ role: "Analyst" });
  await settled();
  const keys = fetch.mock.calls.map(([, init]) =>
    init.headers.get("Idempotency-Key"),
  );
  expect(keys[1]).not.toBe(keys[0]);
});

test("removing the last status observer aborts its request", () => {
  globalThis.fetch = mock(
    (_, { signal }) =>
      new Promise((_, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason));
      }),
  );
  const observer = new QueryObserver(client, options);
  const unsubscribe = observer.subscribe(() => {});
  const signal = fetch.mock.calls[0][1].signal;
  expect(signal.aborted).toBe(false);
  unsubscribe();
  expect(signal.aborted).toBe(true);
});

test("synchronizeRun compares latest activity sequence and sub-millisecond timestamps for equal-length timelines", async () => {
  globalThis.fetch = mock(async () => Response.json(running));
  const bounded = (start, updatedAt) => ({
    ...running,
    updated_at: updatedAt,
    activities: Array.from({ length: 128 }, (_, index) => ({
      sequence: start + index,
      timestamp: "2026-12-13T07:00:05Z",
      kind: "intake_started",
      payload: { turn: 1 },
    })),
  });
  const older = bounded(2, "2026-12-13T07:00:05.000100Z");
  const newer = bounded(3, "2026-12-13T07:00:05.000100Z");

  client.setQueryData(key, newer);
  await synchronizeRun(client, older);
  expect(client.getQueryData(key)).toEqual(newer);

  client.setQueryData(key, older);
  await synchronizeRun(client, newer);
  expect(client.getQueryData(key)).toEqual(newer);

  const sameSeqNewerSubMs = bounded(3, "2026-12-13T07:00:05.000500Z");
  client.setQueryData(key, sameSeqNewerSubMs);
  await synchronizeRun(client, newer);
  expect(client.getQueryData(key)).toEqual(sameSeqNewerSubMs);
});

test("stale create callbacks remain blocked after success, KEY_CONFLICT and KEY_EXPIRED until reset", async () => {
  globalThis.fetch = mock()
    .mockResolvedValueOnce(Response.json(queued, { status: 202 }))
    .mockResolvedValueOnce(Response.json(queued, { status: 202 }));
  const create = capture(useCreateResearch);
  create.submit(queued.request);
  expect((await settled()).status).toBe("success");
  create.submit({ role: "Analyst" });
  expect(fetch).toHaveBeenCalledTimes(1);
  create.reset();
  create.submit({ role: "Analyst" });
  expect((await settled()).status).toBe("success");
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[1][1].headers.get("Idempotency-Key")).not.toBe(
    fetch.mock.calls[0][1].headers.get("Idempotency-Key"),
  );

  for (const code of ["KEY_CONFLICT", "KEY_EXPIRED"]) {
    globalThis.fetch = mock()
      .mockResolvedValueOnce(failure(409, code))
      .mockResolvedValueOnce(Response.json(queued, { status: 202 }));
    const stale = capture(useCreateResearch);
    stale.submit(queued.request);
    expect((await settled()).error.error.code).toBe(code);
    stale.submit({ role: "Analyst" });
    expect(fetch).toHaveBeenCalledTimes(1);
    stale.reset();
    stale.submit({ role: "Analyst" });
    expect((await settled()).status).toBe("success");
    expect(fetch).toHaveBeenCalledTimes(2);
  }
});

test("useResearch exposes streaming health and polling fallback state", () => {
  client.setQueryData(key, running);
  const active = capture(() => useResearch(id));
  expect(active.isStreaming).toBe(false);
  expect(active.isPollingFallback).toBe(true);

  client.setQueryData(key, {
    ...running,
    status: "completed",
    stage: "finished",
    result_kind: "brief",
    updated_at: "2026-12-13T07:00:10Z",
  });
  const settledRun = capture(() => useResearch(id));
  expect(settledRun.isStreaming).toBe(false);
  expect(settledRun.isPollingFallback).toBe(false);
});
