"use client";

import { useSyncExternalStore } from "react";
import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { useHistory } from "@/modules/history/use-history";
import { HISTORY_PAGE_SIZE } from "@/modules/history/constants";

const subscribe = () => () => {};

export default function HistoryPage() {
  // The sidebar can populate the shared query before this page hydrates.
  const hydrated = useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
  return (
    <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      <h2 className="mb-5 text-2xl font-semibold tracking-tight">
        Research history
      </h2>
      {hydrated ? <HistoryList /> : <HistoryLoading />}
    </div>
  );
}

function HistoryList() {
  const {
    data,
    error,
    isPending,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
    refetch,
  } = useHistory({ limit: HISTORY_PAGE_SIZE });
  const runs = data?.pages.flatMap((page) => page.items);
  if (isPending) return <HistoryLoading />;
  return (
    <>
      {!runs?.length && !hasNextPage && !error && (
        <p className="text-ink-2">
          No saved searches yet.{" "}
          <Link className="underline underline-offset-4" href="/dashboard">
            Start research
          </Link>
        </p>
      )}
      <ul className="divide-y divide-line">
        {runs?.map((run) => (
          <li key={run.id}>
            <Link
              href={"/research/" + run.id}
              className="flex items-center justify-between gap-4 py-4 hover:text-accent-ink"
            >
              <div className="min-w-0 wrap-anywhere">
                <p className="font-medium">
                  {[run.role, run.location].filter(Boolean).join(" · ") ||
                    "Untitled research"}
                </p>
                <p className="mt-1 text-sm text-ink-2">
                  {new Date(run.created_at).toLocaleString(undefined, {
                    dateStyle: "medium",
                    timeStyle: "short",
                  })}{" "}
                  ·{" "}
                  {run.status === "awaiting_clarification"
                    ? "Needs your input"
                    : run.result_kind === "no_evidence"
                      ? "No matching jobs"
                      : run.status}
                </p>
              </div>
              <ChevronRight
                aria-hidden
                className="size-4 shrink-0 rtl:rotate-180"
              />
            </Link>
          </li>
        ))}
      </ul>
      {error && <p role="alert">{error.message}</p>}
      {(hasNextPage || error) && (
        <button
          className="mt-4 rounded-control bg-inset px-4 py-2 text-sm hover:bg-hover"
          disabled={isFetchingNextPage}
          onClick={() => (hasNextPage ? fetchNextPage() : refetch())}
        >
          {error ? "Try again" : isFetchingNextPage ? "Loading…" : "Load more"}
        </button>
      )}
    </>
  );
}

function HistoryLoading() {
  return (
    <div
      role="status"
      className="divide-y divide-line motion-safe:animate-pulse"
    >
      <span className="sr-only">Loading research…</span>
      {Array.from({ length: 6 }, (_, index) => (
        <div key={index} aria-hidden="true" className="space-y-3 py-5">
          <div className="h-4 w-2/3 max-w-80 rounded bg-hover-2" />
          <div className="h-3 w-1/2 max-w-60 rounded bg-hover-2" />
        </div>
      ))}
    </div>
  );
}
