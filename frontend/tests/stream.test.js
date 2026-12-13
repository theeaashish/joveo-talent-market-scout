import { afterEach, expect, jest, mock, test } from "bun:test";
import {
  QueryClient,
  QueryObserver,
  environmentManager,
} from "@tanstack/react-query";
import { historyQueryOptions } from "../src/modules/history/api";
import { observeResearchCache } from "../src/modules/research/cache";
import { outputAccess } from "../src/modules/research/outputs";
import { ApiError } from "../src/lib/api/errors";
import { runQueryOptions, synchronizeRun } from "../src/modules/research/api";
import {
  isStreaming,
  subscribeStream,
} from "../src/modules/research/stream/observe";
import { researchProtocol } from "../src/modules/research/stream/protocol";
import { readStream } from "../src/modules/research/stream/transport";
import { id, paused, queued, resumed, running } from "./research-fixtures";

const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
const key = runQueryOptions(id).queryKey;
const originalFetch = globalThis.fetch;
const wasServer = environmentManager.isServer();
const cleanup = [];
const healthy = () => isStreaming(client, id);
const current = () => client.getQueryData(key);
const headers = { "Content-Type": "text/event-stream; charset=utf-8" };
const encoder = new TextEncoder();
const execution = crypto.randomUUID();
const start = { type: "RUN_STARTED", threadId: id, runId: execution };
const activity = (activities) => ({
  type: "ACTIVITY_SNAPSHOT",
  activityType: "research.timeline",
  messageId: `research-activity-${id}`,
  replace: true,
  content: { activities },
});
function frames(
  { status, stage, result_kind, pause, activities },
  runId = execution,
) {
  return [
    { ...start, runId },
    activity(activities),
    {
      type: "STATE_SNAPSHOT",
      snapshot: {
        id,
        status,
        stage,
        result_kind,
        clarification: pause,
        error_code: null,
      },
    },
    {
      type: "CUSTOM",
      name: `research.${status}`,
      value: { stage, result_kind },
    },
  ];
}
const finish = {
  type: "RUN_FINISHED",
  threadId: id,
  runId: execution,
  outcome: { type: "success" },
};
const interrupt = {
  ...finish,
  outcome: {
    type: "interrupt",
    interrupts: [
      {
        id: paused.pause.pause_id,
        reason: "input_required",
        responseSchema: {},
      },
    ],
  },
};
const wire = (events) =>
  events.map((e) => "data: " + JSON.stringify(e) + "\r\n\r\n").join("");
const realImmediate = setImmediate;
const flush = async (ms = 0) => {
  jest.advanceTimersByTime(ms);
  await new Promise((resolve) => realImmediate(resolve));
};
afterEach(() => {
  while (cleanup.length) cleanup.pop()();
  client.clear();
  jest.useRealTimers();
  environmentManager.setIsServer(() => wasServer);
  globalThis.fetch = originalFetch;
});

function upstream() {
  const streams = [];
  const reads = [];
  globalThis.fetch = mock(async (url, init) => {
    if (init.method !== "GET") throw new Error("Unexpected write");
    if (url.endsWith("/stream")) {
      const channel = { signal: init.signal, cancel: mock() };
      const body = new ReadableStream({
        start(controller) {
          channel.send = (events) =>
            controller.enqueue(
              encoder.encode(
                typeof events === "string" ? events : wire(events),
              ),
            );
          channel.close = () => controller.close();
        },
        cancel: channel.cancel,
      });
      streams.push(channel);
      return new Response(body, { headers });
    }
    reads.push(init.signal);
    return Response.json(server.run);
  });
  const server = { streams, reads, run: queued };
  return server;
}

function mount(run = queued) {
  jest.useFakeTimers();
  environmentManager.setIsServer(() => false);
  client.setQueryData(key, run);
  const options = () => ({
    ...runQueryOptions(id, healthy()),
    refetchOnMount: false,
  });
  const observer = new QueryObserver(client, options());
  const unsubscribe = observer.subscribe(() => {});
  const dispose = subscribeStream(client, id, () =>
    observer.setOptions(options()),
  );
  cleanup.push(unsubscribe, dispose);
  return () => {
    dispose();
    unsubscribe();
  };
}

test("protocol validates identity, order, payloads, retained gaps and outcomes", () => {
  const decode = researchProtocol(id, { activity: mock(), state: mock() });
  const accept = (event) => decode(JSON.stringify(event));
  expect(() => accept(activity([]))).toThrow();
  expect(() => accept({ ...start, threadId: crypto.randomUUID() })).toThrow();
  accept(start);
  expect(() => accept(start)).toThrow();
  const [first, second] = paused.activities;
  for (const invalid of [
    { ...activity([]), replace: false },
    { ...activity([]), messageId: "wrong" },
    activity([first, first]),
    activity([second, first]),
    activity([{ ...first, payload: {} }]),
    activity(
      Array.from({ length: 129 }, (_, i) => ({ ...first, sequence: i + 1 })),
    ),
  ])
    expect(() => accept(invalid)).toThrow();
  accept(activity([first, running.activities.at(-1)]));
  expect(() => accept(activity([second]))).toThrow();
  accept(frames(paused)[2]);
  expect(() => accept(frames(queued)[3])).toThrow();
  expect(() => accept(finish)).toThrow();
  expect(() => accept({ ...interrupt, runId: crypto.randomUUID() })).toThrow();
  expect(accept(interrupt)).toBe("interrupt");
});

test("Next route relays fragmented UTF-8, multiline SSE, comments and success through the actual decoder", async () => {
  mock.module("server-only", () => ({}));
  const route = await import("../src/app/api/v1/[...path]/route");
  const { BACKEND_API_URL: url, BACKEND_API_TOKEN: token } = process.env;
  process.env.BACKEND_API_URL = "http://127.0.0.1:8000";
  process.env.BACKEND_API_TOKEN = "test-only-credential";
  cleanup.push(() => {
    if (url === undefined) delete process.env.BACKEND_API_URL;
    else process.env.BACKEND_API_URL = url;
    if (token === undefined) delete process.env.BACKEND_API_TOKEN;
    else process.env.BACKEND_API_TOKEN = token;
  });
  const run = {
    ...running,
    status: "completed",
    stage: "finished",
    result_kind: "brief",
  };
  const events = frames(run);
  events[1].content.activities = structuredClone(run.activities);
  events[1].content.activities.at(-1).payload.role = "Ingénieur";
  const bytes = encoder.encode(
    ": heartbeat\r\n\r\n" +
      wire([...events, finish]).replace(',"threadId"', ',\r\ndata: "threadId"'),
  );
  const body = new ReadableStream({
    start(c) {
      for (const byte of bytes) c.enqueue(Uint8Array.of(byte));
      c.close();
    },
  });
  globalThis.fetch = mock(async (path, init) =>
    typeof path === "string"
      ? route.GET(new Request("http://localhost" + path, init))
      : new Response(body, { headers }),
  );
  const activity = mock();
  const result = await readStream(
    id,
    new AbortController().signal,
    researchProtocol(id, { activity, state: mock() }),
  );
  expect(result).toBe("success");
  expect(activity.mock.calls[0][0].at(-1).payload.role).toBe("Ingénieur");
  expect(fetch.mock.calls[1][0].href).toBe(
    `http://127.0.0.1:8000/api/v1/runs/${id}/stream`,
  );
  expect(fetch.mock.calls[1][1].headers.get("Accept")).toBe(
    "text/event-stream",
  );
});

test("shared observation survives Strict Mode, replaces history and fences late reads and replays", async () => {
  const server = upstream();
  client.setQueryData(key, running);
  subscribeStream(client, id, () => {})();
  const dispose = mount(running);
  const second = subscribeStream(client, id, () => {});
  cleanup.push(second);
  await flush();
  expect(server.streams).toHaveLength(1);
  const stream = server.streams[0];
  stream.send(frames(running));
  await flush();
  expect(healthy()).toBe(true);
  await flush(4500);
  expect(server.reads).toHaveLength(0);
  const pending = Promise.withResolvers();
  globalThis.fetch = mock(() => pending.promise);
  const read = client.fetchQuery(runQueryOptions(id));
  const replacement = [
    ...resumed.activities,
    { ...running.activities.at(-1), sequence: 7 },
  ];
  stream.send([activity(replacement), activity(replacement)]);
  await flush();
  pending.resolve(Response.json(running));
  await read;
  expect(current()).toEqual({ ...running, activities: replacement });
  globalThis.fetch = mock(async () => Response.json(resumed));
  await synchronizeRun(client, resumed);
  expect(current()).toEqual({ ...running, activities: replacement });
  dispose();
  expect(stream.signal.aborted).toBe(false);
  second();
  expect(stream.signal.aborted).toBe(true);
  expect(stream.cancel).toHaveBeenCalledTimes(1);
});

test("interrupt reconciles the full pause, resume observes a different execution and RUN_ERROR checks REST", async () => {
  const server = upstream();
  mount();
  await flush();
  server.run = paused;
  server.streams[0].send([...frames(paused), interrupt]);
  await flush();
  expect(current()).toEqual(paused);
  expect(healthy()).toBe(false);
  await flush(5000);
  expect(server.streams).toHaveLength(1);
  server.run = resumed;
  await synchronizeRun(client, resumed);
  await flush();
  const next = server.streams[1];
  server.run = running;
  next.send(frames(running, crypto.randomUUID()));
  await flush();
  expect(current()).toEqual(running);
  next.send([
    {
      type: "RUN_ERROR",
      message: "Check run status.",
      code: "STREAM_UNAVAILABLE",
    },
  ]);
  await flush();
  expect(current().status).toBe("running");
  await flush(1000);
  server.run = {
    ...running,
    status: "failed",
    problem: {
      code: "FAILED",
      message: "Failed",
      next_action: "Retry",
      retryable: false,
    },
  };
  server.streams[2].send([
    ...frames(running),
    { type: "RUN_ERROR", message: "Research failed.", code: "FAILED" },
  ]);
  await flush();
  expect(current()).toEqual(server.run);
  await flush(10000);
  expect(server.streams).toHaveLength(3);
  expect(fetch.mock.calls.every(([, init]) => init.method === "GET")).toBe(
    true,
  );
});

test("heartbeat extends idle deadline, retries are bounded and fallback polling stops on completion", async () => {
  const server = upstream();
  mount();
  await flush();
  server.streams[0].send(frames(queued));
  await flush();
  await flush(30000);
  server.streams[0].send(": heartbeat\n\n");
  await flush();
  await flush(30000);
  expect(healthy()).toBe(true);
  await flush(5001);
  expect(healthy()).toBe(false);
  expect(server.streams[0].signal.aborted).toBe(true);
  for (const delay of [1000, 2000, 4000]) {
    await flush(delay);
    server.streams.at(-1).close();
    await flush();
  }
  expect(server.streams).toHaveLength(4);
  const count = server.reads.length;
  await flush(1500);
  expect(server.reads.length).toBeGreaterThan(count);
  server.run = {
    ...queued,
    status: "completed",
    stage: "finished",
    result_kind: "brief",
  };
  await flush(1500);
  expect(current().status).toBe("completed");
  const end = server.reads.length;
  await flush(15000);
  expect(server.reads).toHaveLength(end);
  expect(server.streams).toHaveLength(4);
});

test("obsolete response after navigation cannot update the run or schedule reconnects", async () => {
  const pending = Promise.withResolvers();
  globalThis.fetch = mock(() => pending.promise);
  const dispose = mount();
  await flush();
  dispose();
  pending.resolve(new Response(wire(frames(paused)), { headers }));
  await flush();
  await flush(40000);
  expect(current()).toEqual(queued);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("invalid HTTP, MIME, malformed JSON and incomplete frames cannot publish state", async () => {
  const state = mock();
  const data = wire(frames(queued));
  for (const response of [
    new Response(data, { status: 503, headers }),
    new Response(data, { headers: { "Content-Type": "application/json" } }),
    new Response("data: {\n\n", { headers }),
    new Response(wire([start]).trimEnd(), { headers }),
  ]) {
    globalThis.fetch = mock(async () => response);
    await expect(
      readStream(
        id,
        new AbortController().signal,
        researchProtocol(id, { state, activity: mock() }),
      ),
    ).rejects.toThrow();
  }
  expect(state).not.toHaveBeenCalled();
});

test("a REST-observed resume supersedes a live connection even without a rendered pause", async () => {
  const server = upstream();
  mount();
  await flush();
  const old = server.streams[0];
  old.send(frames(queued));
  await flush();
  expect(healthy()).toBe(true);
  server.run = resumed;
  await synchronizeRun(client, resumed);
  expect(old.signal.aborted).toBe(true);
  await flush();
  server.streams[1].send(frames(resumed, crypto.randomUUID()));
  await flush();
  expect(healthy()).toBe(true);
  expect(current()).toEqual(resumed);
  await flush(5000);
  expect(server.streams).toHaveLength(2);
});

test("in-flight REST read reconciles newer stage and scope without losing newer SSE activities", async () => {
  const server = upstream();
  mount(resumed);
  await flush();
  const stream = server.streams[0];
  stream.send(frames(resumed));
  await flush();

  const pending = Promise.withResolvers();
  globalThis.fetch = mock(() => pending.promise);
  const read = client.fetchQuery(runQueryOptions(id));
  const replacement = [
    ...resumed.activities,
    { ...running.activities.at(-1), sequence: 7 },
  ];
  stream.send([activity(replacement)]);
  await flush();
  pending.resolve(Response.json(running));
  await read;

  expect(current()).toEqual({ ...running, activities: replacement });
});

test("stream transport preserves HTTP metadata and observe skips reconnect on permanent HTTP errors", async () => {
  const envelope = {
    error: {
      code: "RATE_LIMITED",
      message: "Slow down",
      details: null,
      request_id: "req-1",
    },
  };
  globalThis.fetch = mock(async () =>
    Response.json(envelope, {
      status: 429,
      headers: { "Retry-After": "5" },
    }),
  );
  const error = await readStream(
    id,
    new AbortController().signal,
    researchProtocol(id, { state: mock(), activity: mock() }),
  ).catch((e) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error.kind).toBe("http");
  expect(error.status).toBe(429);
  expect(error.headers.get("Retry-After")).toBe("5");
  expect(error.error).toEqual(envelope.error);

  let streamCalls = 0;
  globalThis.fetch = mock(async (url) => {
    if (url.endsWith("/stream")) {
      streamCalls += 1;
      return Response.json(
        {
          error: {
            code: "NOT_FOUND",
            message: "Missing",
            details: null,
            request_id: "req-2",
          },
        },
        { status: 404 },
      );
    }
    return Response.json(queued);
  });
  mount(queued);
  await flush();
  expect(streamCalls).toBe(1);
  await flush(10000);
  expect(streamCalls).toBe(1);
});

test("SSE completion waits for REST before enabling reports and refreshing history", async () => {
  cleanup.push(observeResearchCache(client));
  const server = upstream();
  mount(running);
  await flush();
  const history = historyQueryOptions({ status: "completed" }).queryKey;
  client.setQueryData(history, {
    pages: [{ items: [], next_cursor: null }],
    pageParams: [undefined],
  });
  server.run = {
    ...running,
    status: "completed",
    result_kind: "brief",
    stage: "finished",
    updated_at: "2026-12-13T07:00:10Z",
    activities: [
      ...running.activities,
      {
        sequence: 5,
        timestamp: "2026-12-13T07:00:10Z",
        kind: "completed",
        payload: { result_kind: "brief" },
      },
    ],
  };
  server.streams[0].send(frames(server.run));
  await flush();
  expect(current().activities.at(-1).kind).toBe("completed");
  expect(outputAccess(client, id)).toBeNull();
  expect(client.getQueryState(history).isInvalidated).toBe(false);
  server.streams[0].send([finish]);
  await flush();
  expect(server.reads).toHaveLength(1);
  expect(outputAccess(client, id)).toBe("brief");
  expect(client.getQueryState(history).isInvalidated).toBe(true);
});
