"use client";

import { Suspense, use, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { notFound } from "next/navigation";
import { AlertCircle, Clock, MessageSquareMore } from "lucide-react";
import { ResearchComposer } from "@/components/research/research-composer";
import { SearchSummary } from "@/components/research/search-summary";
import { ResearchActivity } from "@/components/research/activity";
import { ResearchPrompt } from "@/components/research/research-prompt";
import { formatDateTime } from "@/components/research/format";
import {
  Questionnaire,
  clarificationToQuestions,
  toClarificationResponse,
} from "@/components/questionnaire";
import { useResearch } from "@/modules/research/hooks/use-research";
import { useResumeResearch } from "@/modules/research/hooks/use-resume-research";
import { transientFailure } from "@/modules/research/outputs";
import { runIdSchema } from "@/modules/research/schemas";

const ResearchResults = dynamic(
  () =>
    import("@/components/research/research-results").then(
      (module) => module.ResearchResults,
    ),
  {
    loading: () => (
      <p role="status" className="text-sm text-ink-2">
        Loading results…
      </p>
    ),
  },
);

function ResearchLoading() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
      <p role="status" className="text-sm text-ink-2">
        Loading research…
      </p>
    </div>
  );
}

function Status({ id }: { id: string }) {
  const { data, dataUpdatedAt, error, refetch, isPollingFallback } =
    useResearch(id);
  const resume = useResumeResearch(id);
  const [deadlinePassed, setDeadlinePassed] = useState(false);

  const expiresAtMs = data?.expires_at ? Date.parse(data.expires_at) : null;

  useEffect(() => {
    if (!expiresAtMs || Number.isNaN(expiresAtMs)) return;
    const remaining = expiresAtMs - Date.now();
    if (remaining <= 0) {
      queueMicrotask(() => setDeadlinePassed(true));
      return;
    }
    const timer = setTimeout(() => setDeadlinePassed(true), remaining);
    return () => clearTimeout(timer);
  }, [expiresAtMs]);

  if (error?.status === 404 || error?.status === 410) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
        <div className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2">
          Research unavailable or expired.
        </div>
      </div>
    );
  }

  if (error?.status === 401 || error?.status === 403) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
        <div
          role="alert"
          className="rounded-card border border-red/30 bg-red/5 p-5 text-sm text-ink"
        >
          Access denied for this research run. Check your API credentials and
          try again.
        </div>
      </div>
    );
  }

  if (error && (!data || !transientFailure(error))) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-red/30 bg-red/5 p-5 text-sm text-ink"
        >
          <span>{error.message}</span>
          <button
            type="button"
            className="font-medium text-accent-ink underline underline-offset-4"
            onClick={() => refetch()}
          >
            Try again
          </button>
        </div>
      </div>
    );
  }

  if (!data) {
    return <ResearchLoading />;
  }

  const isExpired = Boolean(
    expiresAtMs !== null &&
    !Number.isNaN(expiresAtMs) &&
    (deadlinePassed || (dataUpdatedAt > 0 && expiresAtMs <= dataUpdatedAt)),
  );
  if (isExpired) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6">
        <div className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2">
          This research run has expired and is no longer available.
        </div>
      </div>
    );
  }

  const { request, pause, problem, status } = data;
  const prompt =
    request.request_text ||
    [
      request.seniority,
      request.role,
      request.location,
      request.work_mode,
      ...(request.required_skills ?? []),
      request.currency,
    ]
      .filter(Boolean)
      .join(" · ");

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shell-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="mx-auto max-w-5xl space-y-6 px-4 py-6 wrap-anywhere sm:px-6 sm:pt-8">
          <ResearchPrompt prompt={prompt} />

          {error && transientFailure(error) && (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-3 rounded-control border border-line bg-inset/70 px-3.5 py-2 text-xs text-ink-2"
            >
              <span className="flex items-center gap-2">
                <AlertCircle aria-hidden className="size-3.5 text-orange" />
                Could not refresh status ({error.message}). Showing last saved
                state.
              </span>
              <button
                type="button"
                onClick={() => refetch()}
                className="font-medium text-accent-ink underline underline-offset-4"
              >
                Retry
              </button>
            </div>
          )}

          <div className="space-y-1.5">
            <ResearchActivity
              run={data}
              statusNote={
                (status === "queued" || status === "running") &&
                isPollingFallback ? (
                  <span className="inline-flex items-center gap-1.5 text-[11.5px] text-ink-3">
                    <Clock aria-hidden className="size-3" />
                    Refreshing periodically
                  </span>
                ) : undefined
              }
            />
            <SearchSummary run={data} />
          </div>

          {status === "awaiting_clarification" && pause && (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-card border border-line bg-surface px-4 py-3 text-[13px] text-ink-2"
            >
              <MessageSquareMore
                aria-hidden
                className="mt-0.5 size-4 shrink-0 text-accent-ink"
              />
              <div className="space-y-0.5">
                <p className="font-medium text-ink">
                  Waiting for your clarification below before searching postings
                </p>
                {pause.expires_at && (
                  <p className="text-xs text-ink-3 tabular-nums">
                    Clarification window open until{" "}
                    {formatDateTime(pause.expires_at)}
                  </p>
                )}
              </div>
            </div>
          )}

          {status === "completed" &&
            (data.result_kind ? (
              <ResearchResults id={id} />
            ) : (
              <p className="text-sm text-ink-2">Research result unavailable.</p>
            ))}

          {status === "failed" && (
            <div
              role="alert"
              className="space-y-2 rounded-card border border-red/30 bg-red/5 p-5"
            >
              <h2 className="text-lg font-semibold text-ink">
                Research stopped
              </h2>
              <p className="text-sm text-ink">
                {problem?.message ?? "The search could not be completed."}
              </p>
              {problem?.next_action && (
                <p className="text-sm text-ink-2">{problem.next_action}</p>
              )}
            </div>
          )}
        </div>
      </div>

      <div className="mx-auto w-full max-w-3xl shrink-0 space-y-2 px-4 pt-2 pb-5 sm:px-6">
        {status === "awaiting_clarification" && pause && (
          <Questionnaire
            key={pause.pause_id}
            questions={clarificationToQuestions(pause)}
            isSubmitting={resume.isPending}
            error={resume.error?.message ?? null}
            onSubmit={(answers) => {
              resume.submit(toClarificationResponse(pause, answers));
            }}
          />
        )}
        <ResearchComposer docked />
      </div>
    </div>
  );
}

function Investigation({ params }: PageProps<"/research/[id]">) {
  const id = runIdSchema.safeParse(use(params).id);
  if (!id.success) notFound();
  return <Status key={id.data} id={id.data} />;
}

export default function Page(props: PageProps<"/research/[id]">) {
  return (
    <Suspense fallback={<ResearchLoading />}>
      <Investigation {...props} />
    </Suspense>
  );
}
