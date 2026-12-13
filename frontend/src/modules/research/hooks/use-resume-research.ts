"use client";

import { useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { ApiError } from "@/lib/api/errors";
import { resumeResearch, synchronizeRun } from "../api";
import { researchKeys } from "../query-keys";
import {
  runIdSchema,
  type ClarificationResponse,
  type RunView,
} from "../schemas";
import { useSubmission } from "./use-submission";

export function useResumeResearch(id: string) {
  const client = useQueryClient();
  const runId = runIdSchema.parse(id);
  const queryKey = researchKeys.run(runId);
  const mutation = useSubmission<{
    pause: RunView["pause"];
    reply: ClarificationResponse;
  }>(runId, {
    async mutationFn({ pause, reply }) {
      if (!pause) {
        throw new z.ZodError([
          {
            code: "custom",
            path: ["pause_id"],
            message: "No pending clarification. Refresh the research.",
          },
        ]);
      }
      return resumeResearch(runId, pause, reply);
    },
    onSuccess: (run) => synchronizeRun(client, run),
    async onError(error) {
      if (!(error instanceof ApiError)) return;
      const code = error.error?.code;
      if (
        code === "STALE_PAUSE" ||
        code === "REPLY_CONFLICT" ||
        error.status === 404
      ) {
        await client.invalidateQueries({ queryKey, exact: true });
      }
    },
  });

  function submit(reply: ClarificationResponse) {
    const run = client.getQueryData<RunView>(queryKey);
    const pause = run?.status === "awaiting_clarification" ? run.pause : null;
    mutation.submit(() => ({ pause, reply }));
  }

  return { ...mutation, submit };
}
