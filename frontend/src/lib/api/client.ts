import type { z } from "zod";
import { ApiError, errorEnvelopeSchema } from "./errors";

type Options = {
  method?: "GET" | "POST" | "PUT" | "DELETE";
  query?:
    URLSearchParams | Record<string, string | number | boolean | undefined>;
  headers?: HeadersInit;
  body?: z.JSONType;
  signal?: AbortSignal;
  format?: "json" | "text";
};

export async function apiRequest<T>(
  path: `/${string}`,
  schema: z.ZodType<T>,
  {
    method = "GET",
    query,
    headers,
    body,
    signal,
    format = "json",
  }: Options = {},
) {
  const params = new URLSearchParams(
    query instanceof URLSearchParams ? query : undefined,
  );
  if (query && !(query instanceof URLSearchParams)) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined) params.set(key, String(value));
    }
  }

  const requestHeaders = new Headers(headers);
  if (body !== undefined)
    requestHeaders.set("Content-Type", "application/json");
  const url = `/api/v1${path}${params.size ? `?${params}` : ""}`;

  const payload = JSON.stringify(body);
  let response: Response | undefined;
  let data: unknown;
  try {
    response = await fetch(url, {
      method,
      headers: requestHeaders,
      body: payload,
      signal,
      cache: "no-store",
    });
    if (response.status !== 204) {
      data =
        response.ok && format === "text"
          ? await response.text()
          : await response.json();
    }
  } catch (error) {
    if (
      signal?.aborted ||
      (error instanceof Error && error.name === "AbortError")
    )
      throw error;
    if (!(error instanceof SyntaxError) || !response) {
      throw new ApiError("network", "Could not reach the API.");
    }
    if (response.ok) {
      throw new ApiError(
        "invalid_response",
        "Invalid JSON.",
        response.status,
        response.headers,
      );
    }
  }

  if (!response.ok) {
    const error = errorEnvelopeSchema.safeParse(data).data?.error;
    throw new ApiError(
      "http",
      error?.message ?? `HTTP ${response.status}`,
      response.status,
      response.headers,
      error,
    );
  }

  const result = schema.safeParse(data);
  if (!result.success) {
    throw new ApiError(
      "invalid_response",
      "Unexpected API response.",
      response.status,
      response.headers,
    );
  }
  return {
    status: response.status,
    headers: response.headers,
    data: result.data,
  };
}
