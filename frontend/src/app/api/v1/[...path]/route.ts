import { z } from "zod";
import { backendConfig } from "@/lib/server/backend";

const prefix = "/api/v1/";
const runId = z.guid();

function allowedMethods(pathname: string) {
  if (!pathname.startsWith(prefix)) return [];
  const path = pathname.slice(prefix.length);
  const [resource, id, action, ...rest] = path.split("/");
  if (resource === "preferences" && id === undefined)
    return ["GET", "PUT", "DELETE"];
  if (resource !== "runs" || rest.length) return [];
  if (id === undefined) return ["GET", "POST"];
  if (!runId.safeParse(id).success) return [];
  if (action === "resume") return ["POST"];
  if (action === undefined || ["result", "evidence", "stream"].includes(action))
    return ["GET"];
  return [];
}

const responseHeaders = [
  "Content-Type",
  "Retry-After",
  "X-Request-ID",
  "X-Accel-Buffering",
  "Allow",
  "WWW-Authenticate",
];

const cacheControl = "private, no-store, no-transform";

function failure(status: number, code: string, message: string) {
  return Response.json(
    { error: { code, message, details: null, request_id: null } },
    { status, headers: { "Cache-Control": cacheControl } },
  );
}

async function proxy(request: Request) {
  const { pathname, search } = new URL(request.url);
  const methods = allowedMethods(pathname);
  if (!methods.length) return failure(404, "NOT_FOUND", "Unknown API route.");
  if (!methods.includes(request.method)) {
    const response = failure(405, "METHOD_NOT_ALLOWED", "Unsupported method.");
    response.headers.set("Allow", methods.join(", "));
    return response;
  }

  const config = backendConfig();
  if (!config.success) {
    const field = config.error.issues[0].path[0];
    return failure(
      500,
      "BACKEND_CONFIG",
      `Missing or invalid ${String(field)}.`,
    );
  }

  const url = new URL(config.data.BACKEND_API_URL);
  url.pathname = pathname;
  url.search = search;
  const headers = new Headers({
    Authorization: `Bearer ${config.data.BACKEND_API_TOKEN}`,
  });
  for (const name of ["Content-Type", "Accept", "Idempotency-Key"]) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }

  try {
    const body = request.body ? await request.arrayBuffer() : undefined;
    const start = performance.now();
    const upstream = await fetch(url, {
      method: request.method,
      headers,
      body,
      signal: request.signal,
      cache: "no-store",
      redirect: "manual",
    });

    const outgoing = new Headers({ "Cache-Control": cacheControl });
    outgoing.set(
      "Server-Timing",
      `upstream;dur=${(performance.now() - start).toFixed(1)}`,
    );
    for (const name of responseHeaders) {
      const value = upstream.headers.get(name);
      if (value !== null) outgoing.set(name, value);
    }
    const location = upstream.headers.get("Location");
    if (location?.startsWith("/api/v1/runs/"))
      outgoing.set("Location", location);

    return new Response(upstream.body, {
      status: upstream.status,
      headers: outgoing,
    });
  } catch {
    return failure(
      502,
      "BACKEND_UNAVAILABLE",
      "Could not reach the research API.",
    );
  }
}

export {
  proxy as GET,
  proxy as POST,
  proxy as PUT,
  proxy as DELETE,
  proxy as HEAD,
  proxy as OPTIONS,
  proxy as PATCH,
};
