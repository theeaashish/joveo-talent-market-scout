import { createParser } from "eventsource-parser";
import { ApiError, errorEnvelopeSchema } from "@/lib/api/errors";
import type { researchProtocol } from "./protocol";

type Decoder = ReturnType<typeof researchProtocol>;

export async function readStream(
  id: string,
  signal: AbortSignal,
  decode: Decoder,
) {
  const idle = new AbortController();
  const lifetime = AbortSignal.any([signal, idle.signal]);
  let timer: ReturnType<typeof setTimeout> | undefined;
  function touch() {
    clearTimeout(timer);
    timer = setTimeout(() => idle.abort(), 35_000);
  }
  let outcome: ReturnType<Decoder>;
  const parser = createParser({
    maxBufferSize: 256 * 1024,
    onError(error) {
      throw error;
    },
    onComment(comment) {
      if (comment.trim() === "heartbeat") touch();
    },
    onEvent({ data }) {
      lifetime.throwIfAborted();
      if (outcome) return;
      outcome = decode(data);
      touch();
    },
  });

  lifetime.throwIfAborted();
  touch();
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  function cancel() {
    void reader?.cancel().catch(() => {});
  }
  try {
    let response: Response;
    try {
      response = await fetch(`/api/v1/runs/${id}/stream`, {
        method: "GET",
        headers: { Accept: "text/event-stream" },
        signal: lifetime,
        cache: "no-store",
        redirect: "error",
      });
    } catch (error) {
      if (
        lifetime.aborted ||
        (error instanceof Error && error.name === "AbortError")
      ) {
        throw error;
      }
      throw new ApiError("network", "Could not reach the API.");
    }
    lifetime.throwIfAborted();
    if (!response.ok) {
      let data: unknown;
      try {
        if (response.status !== 204) data = await response.json();
      } catch {
        // Non-JSON error bodies still preserve HTTP status and headers.
      }
      const error = errorEnvelopeSchema.safeParse(data).data?.error;
      throw new ApiError(
        "http",
        error?.message ?? `HTTP ${response.status}`,
        response.status,
        response.headers,
        error,
      );
    }
    reader = response.body?.getReader();
    lifetime.throwIfAborted();
    if (
      response.status !== 200 ||
      !reader ||
      response.headers
        .get("content-type")
        ?.split(";")[0]
        .trim()
        .toLowerCase() !== "text/event-stream"
    ) {
      throw new ApiError(
        "invalid_response",
        "Research stream unavailable.",
        response.status,
        response.headers,
      );
    }
    lifetime.addEventListener("abort", cancel);
    const decoder = new TextDecoder("utf-8", { fatal: true });
    while (!outcome) {
      const { done, value } = await reader.read();
      lifetime.throwIfAborted();
      if (done) throw new Error("Unexpected research stream EOF.");
      parser.feed(decoder.decode(value, { stream: true }));
    }
    return outcome;
  } finally {
    clearTimeout(timer);
    lifetime.removeEventListener("abort", cancel);
    cancel();
    reader?.releaseLock();
  }
}
