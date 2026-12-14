import { afterEach, expect, mock, test } from "bun:test";
import { z } from "zod";
import { apiRequest } from "../src/lib/api/client";
import { runQueryOptions } from "../src/modules/research/api";
import {
  hiringRequestSchema,
  runViewSchema,
} from "../src/modules/research/schemas";

mock.module("server-only", () => ({}));
const route = await import("../src/app/api/v1/[...path]/route");
const originalFetch = globalThis.fetch;
const originalUrl = process.env.BACKEND_API_URL;
const originalToken = process.env.BACKEND_API_TOKEN;

afterEach(() => {
  globalThis.fetch = originalFetch;
  if (originalUrl === undefined) delete process.env.BACKEND_API_URL;
  else process.env.BACKEND_API_URL = originalUrl;
  if (originalToken === undefined) delete process.env.BACKEND_API_TOKEN;
  else process.env.BACKEND_API_TOKEN = originalToken;
});

const id = "59acba18-b209-43e1-bb95-7517dca68c2c";
const timestamp = "2026-12-13T07:00:00Z";
const run = {
  id,
  status: "running",
  stage: "intake",
  created_at: timestamp,
  updated_at: timestamp,
  expires_at: null,
  request: { role: "Engineer" },
  resolved_scope: null,
  pause: null,
  result_kind: null,
  warnings: [],
  problem: null,
  activities: [
    { sequence: 1, timestamp, kind: "intake_started", payload: { turn: 1 } },
  ],
};

test("run views preserve omitted fields and validate each persisted activity payload", () => {
  expect(runViewSchema.parse(run)).toEqual(run);
  expect(
    runViewSchema.safeParse({ ...run, activities: undefined }).success,
  ).toBe(false);
  const invalid = { ...run.activities[0], kind: "completed" };
  expect(
    runViewSchema.safeParse({ ...run, activities: [invalid] }).success,
  ).toBe(false);
  for (const request of [
    {},
    { role: "Engineer", target: 0 },
    { role: "Engineer", location: null },
  ]) {
    expect(hiringRequestSchema.safeParse(request).success).toBe(false);
  }
});

test("run queries pass cancellation through and return validated data", async () => {
  const signal = new AbortController().signal;
  globalThis.fetch = mock(async () => Response.json(run));
  const options = runQueryOptions(id);
  expect(await options.queryFn({ signal })).toEqual(run);
  expect(fetch.mock.calls[0][0]).toBe(`/api/v1/runs/${id}`);
  expect(fetch.mock.calls[0][1].signal).toBe(signal);
});

test("REST client preserves metadata, text, empty responses and structured errors", async () => {
  globalThis.fetch = async () => new Response("# Brief");
  expect(
    (await apiRequest("/result", z.string(), { format: "text" })).data,
  ).toBe("# Brief");
  globalThis.fetch = async () => new Response(null, { status: 204 });
  expect(
    (await apiRequest("/preferences", z.void(), { method: "DELETE" })).data,
  ).toBeUndefined();
  const error = {
    code: "LIMIT",
    message: "Wait",
    details: null,
    request_id: "abc",
  };
  globalThis.fetch = async () =>
    Response.json({ error }, { status: 429, headers: { "Retry-After": "5" } });
  const failure = await apiRequest("/runs", runViewSchema).catch((e) => e);
  expect(failure.error).toEqual(error);
  expect(failure.headers.get("Retry-After")).toBe("5");
});

test("transport failures, malformed responses and cancellation stay distinct", async () => {
  const request = () => apiRequest("/runs", runViewSchema);
  for (const raw of ["{", "{}"]) {
    globalThis.fetch = async () => new Response(raw);
    await expect(request()).rejects.toMatchObject({ kind: "invalid_response" });
  }
  globalThis.fetch = async () => new Response("offline", { status: 503 });
  await expect(request()).rejects.toMatchObject({ kind: "http", status: 503 });
  globalThis.fetch = async () => {
    throw new TypeError();
  };
  await expect(request()).rejects.toMatchObject({ kind: "network" });
  const abort = new DOMException("Cancelled", "AbortError");
  globalThis.fetch = async () => {
    throw abort;
  };
  await expect(request()).rejects.toBe(abort);
});

test("proxy rejects unknown paths and methods before contacting FastAPI", async () => {
  globalThis.fetch = mock();
  for (const path of [
    "runs/invalid",
    "runs/%2Fsecret",
    "preferences/extra",
    `runs/${id}/unknown`,
  ]) {
    expect(
      (await route.GET(new Request(`http://localhost/api/v1/${path}`))).status,
    ).toBe(404);
  }
  const request = new Request("http://localhost/api/v1/runs", {
    method: "DELETE",
  });
  expect((await route.DELETE(request)).status).toBe(405);
  expect(fetch).not.toHaveBeenCalled();
});

test("proxy uses private credentials and passes through the response stream", async () => {
  process.env.BACKEND_API_URL = "http://127.0.0.1:8000";
  process.env.BACKEND_API_TOKEN = "test-only-credential";
  const stream = new ReadableStream();
  globalThis.fetch = mock(
    async () =>
      new Response(stream, {
        headers: {
          "Content-Type": "text/event-stream",
          "Set-Cookie": "private=value",
        },
      }),
  );
  const path = `/api/v1/runs/${id}/stream`;
  const response = await route.GET(
    new Request("http://localhost" + path, {
      headers: { Authorization: "Bearer browser", Cookie: "session=value" },
    }),
  );
  const [url, init] = fetch.mock.calls[0];
  expect(url.href).toBe(process.env.BACKEND_API_URL + path);
  expect(init.headers.get("Authorization")).toBe("Bearer test-only-credential");
  expect(init.headers.has("Cookie")).toBe(false);
  expect(init.redirect).toBe("manual");
  expect(response.headers.has("Set-Cookie")).toBe(false);
  expect(response.headers.get("Cache-Control")).toContain("no-store");
  expect(response.headers.get("Server-Timing")).toMatch(
    /^upstream;dur=\d+\.\d$/,
  );
  expect(response.body).toBe(stream);
});

test("proxy returns BACKEND_CONFIG for malformed URLs, missing credentials and unsupported protocols", async () => {
  globalThis.fetch = mock();

  const cases = [
    {
      url: "not-a-url",
      token: "test-only-credential",
      field: "BACKEND_API_URL",
    },
    {
      url: "http://[::1",
      token: "test-only-credential",
      field: "BACKEND_API_URL",
    },
    {
      url: "ftp://127.0.0.1:8000",
      token: "test-only-credential",
      field: "BACKEND_API_URL",
    },
    {
      url: "ws://127.0.0.1:8000",
      token: "test-only-credential",
      field: "BACKEND_API_URL",
    },
    {
      url: undefined,
      token: "test-only-credential",
      field: "BACKEND_API_URL",
    },
    {
      url: "http://127.0.0.1:8000",
      token: undefined,
      field: "BACKEND_API_TOKEN",
    },
  ];

  for (const { url, token, field } of cases) {
    if (url === undefined) delete process.env.BACKEND_API_URL;
    else process.env.BACKEND_API_URL = url;
    if (token === undefined) delete process.env.BACKEND_API_TOKEN;
    else process.env.BACKEND_API_TOKEN = token;

    const response = await route.GET(
      new Request("http://localhost/api/v1/runs"),
    );
    expect(response.status).toBe(500);
    expect(await response.json()).toEqual({
      error: {
        code: "BACKEND_CONFIG",
        message: `Missing or invalid ${field}.`,
        details: null,
        request_id: null,
      },
    });
  }

  expect(fetch).not.toHaveBeenCalled();
});
