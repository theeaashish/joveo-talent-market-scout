"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { useHistory } from "@/modules/history/use-history";

export default function HistoryPage() {
  const {
    data,
    error,
    isPending,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
    refetch,
  } = useHistory({ limit: 30 });
  const runs = data?.pages.flatMap((page) => page.items);
  return (
    <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      <h2 className="mb-5 text-2xl font-semibold tracking-tight">
        Research history
      </h2>
      {isPending && <p role="status">Loading research…</p>}
      {!runs?.length && !isPending && !hasNextPage && !error && (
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
    </div>
  );
}
