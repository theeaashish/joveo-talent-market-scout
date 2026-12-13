"use client";

import { useRef } from "react";
import { useMutation, type UseMutationOptions } from "@tanstack/react-query";
import type { ZodError } from "zod";
import { ApiError } from "@/lib/api/errors";
import { researchKeys } from "../query-keys";
import type { RunView } from "../schemas";

type SubmissionError = ApiError | ZodError;

function canReplay(error: SubmissionError | null) {
  return (
    error instanceof ApiError &&
    (error.kind !== "http" ||
      [401, 403, 408, 429].includes(error.status ?? 0) ||
      (error.status ?? 0) >= 500)
  );
}

// Keep the replay payload private. Raw mutate/reset would bypass the same-tick lock.
export function useSubmission<T>(
  scope: string,
  options: Pick<
    UseMutationOptions<RunView, SubmissionError, T>,
    "mutationFn" | "onSuccess" | "onError"
  >,
) {
  const active = useRef<{
    scope: string;
    variables: T;
    pending: boolean;
  } | null>(null);
  const mutation = useMutation({
    ...options,
    mutationKey: researchKeys.submission(scope),
    retry: false,
    // An offline submit should fail visibly, never queue a billable write on reconnect.
    networkMode: "always",
    onSettled(_, error, variables) {
      const attempt = active.current;
      if (!attempt || attempt.variables !== variables) return;
      if (canReplay(error)) attempt.pending = false;
      else active.current = null;
    },
  });

  function submit(prepare: () => T) {
    if (active.current?.scope === scope) return;
    const snapshot = structuredClone(prepare());
    active.current = { scope, variables: snapshot, pending: true };
    mutation.mutate(snapshot);
  }

  function retry() {
    const attempt = active.current;
    if (attempt?.scope !== scope || attempt.pending) return;
    attempt.pending = true;
    mutation.mutate(attempt.variables);
  }

  function reset() {
    if (active.current?.pending) return false;
    active.current = null;
    mutation.reset();
    return true;
  }

  return {
    submit,
    retry,
    reset,
    canRetry: canReplay(mutation.error),
    status: mutation.status,
    isPending: mutation.isPending,
    isSuccess: mutation.isSuccess,
    isError: mutation.isError,
    isIdle: mutation.isIdle,
    error: mutation.error,
    data: mutation.data,
  };
}
