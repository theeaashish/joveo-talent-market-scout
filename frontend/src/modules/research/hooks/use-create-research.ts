"use client";

import { useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { ApiError } from "@/lib/api/errors";
import { createResearch, synchronizeRun } from "../api";
import type { HiringRequest } from "../schemas";
import { useSubmission } from "./use-submission";

export function useCreateResearch() {
  const client = useQueryClient();
  const router = useRouter();
  const locked = useRef(false);
  const mutation = useSubmission<{ request: HiringRequest; key: string }>(
    "create",
    {
      mutationFn: ({ request, key }) => createResearch(request, key),
      async onSuccess(run) {
        locked.current = true;
        await synchronizeRun(client, run);
        router.push(`/research/${run.id}`);
      },
      onError(error) {
        if (
          error instanceof ApiError &&
          (error.error?.code === "KEY_CONFLICT" ||
            error.error?.code === "KEY_EXPIRED")
        ) {
          locked.current = true;
        }
      },
    },
  );

  const code =
    mutation.error instanceof ApiError ? mutation.error.error?.code : undefined;
  const requiresReset =
    mutation.isSuccess || code === "KEY_CONFLICT" || code === "KEY_EXPIRED";

  function submit(request: HiringRequest) {
    if (locked.current || requiresReset) return;
    mutation.submit(() => ({ request, key: crypto.randomUUID() }));
  }

  function reset() {
    if (!mutation.reset()) return;
    locked.current = false;
  }

  return { ...mutation, requiresReset, submit, reset };
}
