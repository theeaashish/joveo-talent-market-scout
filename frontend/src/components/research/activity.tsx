"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Check,
  ChevronDown,
  CircleAlert,
  Clock,
  Compass,
  FileText,
  Globe,
  Lightbulb,
  LoaderCircle,
  MessageCircle,
  RotateCw,
  Search,
  SlidersHorizontal,
} from "lucide-react";
import type { Activity, RunView } from "@/modules/research/schemas";

export function describeActivity(event: Activity): string {
  const { kind, payload: p } = event;
  switch (kind) {
    case "intake_started":
      return "Reading the hiring request";
    case "clarification_requested":
      return "Waiting for your answers";
    case "answers_accepted":
      return "Received your answers";
    case "scope_resolved":
      return [p.role, p.location, p.country].join(" · ");
    case "planning_started":
      return "Planning the search";
    case "query_selected":
      return `Searching for “${p.query}” in ${p.where || p.country} · Last ${p.days} days`;
    case "search_broadened":
      return `Expanding to ${p.days} days · ${p.eligible} matches so far`;
    case "fetch_started":
      return `Fetching job listings · Page ${p.page}`;
    case "fetch_retry":
      return `Retrying page ${p.page}`;
    case "fetch_wait":
      return `Waiting ${Math.ceil(p.seconds)}s before the next search request`;
    case "fetch_failed":
      return `Couldn’t retrieve page ${p.page}`;
    case "page_filtered":
      return `Page ${p.page} · ${p.eligible} eligible · ${p.duplicates} duplicates`;
    case "search_finished":
      return `Found ${p.eligible} eligible postings from ${p.raw} listings`;
    case "analysis_started":
      return `Analyzing ${p.postings} job postings in ${p.batches} batches`;
    case "batch_finished":
      return `Batch ${p.batch} · ${p.analysed} analyzed · ${p.failed} failed · ${p.skipped} skipped`;
    case "quota_wait":
      return `Waiting ${Math.ceil(p.seconds)}s for model capacity`;
    case "model_attempt_failed":
      return "Model request unsuccessful";
    case "model_retry":
      return "Retrying the model request";
    case "statistics_started":
      return "Calculating pay, demand and skill trends";
    case "report_started":
      return "Writing the market report";
    case "report_fallback":
      return "Building the report from verified statistics";
    case "completed":
      return "Research complete";
    case "failed":
      return "Research stopped";
  }
}

function ThoughtIcon({
  kind,
  active,
}: {
  kind: Activity["kind"];
  active?: boolean;
}) {
  const cls = active
    ? "size-3.5 shrink-0 text-ink-2"
    : "size-3.5 shrink-0 text-ink-3";

  switch (kind) {
    case "intake_started":
    case "report_started":
    case "report_fallback":
      return <FileText aria-hidden strokeWidth={1.75} className={cls} />;
    case "clarification_requested":
    case "answers_accepted":
      return <MessageCircle aria-hidden strokeWidth={1.75} className={cls} />;
    case "scope_resolved":
    case "planning_started":
      return <Compass aria-hidden strokeWidth={1.75} className={cls} />;
    case "query_selected":
    case "search_broadened":
      return <Globe aria-hidden strokeWidth={1.75} className={cls} />;
    case "fetch_started":
      return <Search aria-hidden strokeWidth={1.75} className={cls} />;
    case "fetch_retry":
    case "model_retry":
      return <RotateCw aria-hidden strokeWidth={1.75} className={cls} />;
    case "fetch_wait":
    case "quota_wait":
      return <Clock aria-hidden strokeWidth={1.75} className={cls} />;
    case "fetch_failed":
    case "model_attempt_failed":
    case "failed":
      return <CircleAlert aria-hidden strokeWidth={1.75} className={cls} />;
    case "page_filtered":
    case "search_finished":
      return (
        <SlidersHorizontal aria-hidden strokeWidth={1.75} className={cls} />
      );
    case "analysis_started":
    case "batch_finished":
    case "statistics_started":
      return <Lightbulb aria-hidden strokeWidth={1.75} className={cls} />;
    case "completed":
      return <Check aria-hidden strokeWidth={1.75} className={cls} />;
  }
}

function formatDuration(events: Activity[]): string | null {
  if (events.length < 2) return null;
  const start = Date.parse(events[0].timestamp);
  const end = Date.parse(events[events.length - 1].timestamp);
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return null;
  const totalSeconds = Math.max(1, Math.round((end - start) / 1000));
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`;
}

export function ResearchActivity({
  run,
  statusNote,
}: {
  run: RunView;
  statusNote?: ReactNode;
}) {
  const live = run.status === "running" || run.status === "queued";
  const events = run.activities;
  const [manualExpanded, setManualExpanded] = useState<boolean | null>(null);
  const expanded = manualExpanded ?? live;
  const listRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(true);

  useEffect(() => {
    const el = listRef.current;
    if (!el || !live || !expanded || !pinnedRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [events.length, live, expanded]);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    pinnedRef.current = distanceFromBottom < 24;
  };

  const elapsed = formatDuration(events);
  const headerLabel = live
    ? run.status === "queued" && events.length === 0
      ? "Waiting to start"
      : "Thinking"
    : elapsed
      ? `Thought for ${elapsed}`
      : "Thought process";

  const hasSteps = events.length > 0;

  return (
    <section aria-label="Research activity" className="w-full space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          aria-expanded={hasSteps ? expanded : undefined}
          disabled={!hasSteps}
          onClick={() =>
            hasSteps && setManualExpanded((prev) => !(prev ?? live))
          }
          className="-ms-1.5 inline-flex w-fit items-center gap-2 rounded-control px-1.5 py-1 text-[13px] font-medium text-ink-2 transition-colors duration-150 hover:text-ink disabled:cursor-default disabled:hover:text-ink-2"
        >
          {live ? (
            <LoaderCircle
              aria-hidden
              strokeWidth={1.75}
              className="size-3.5 shrink-0 text-ink-2 motion-safe:animate-spin"
            />
          ) : (
            <Lightbulb
              aria-hidden
              strokeWidth={1.75}
              className="size-3.5 shrink-0 text-ink-3"
            />
          )}
          <span
            role={live ? "status" : undefined}
            className={live ? "thought-shimmer" : undefined}
          >
            {headerLabel}
          </span>
          {hasSteps && (
            <ChevronDown
              aria-hidden
              strokeWidth={1.85}
              className="size-3.5 shrink-0 text-ink-3 transition-transform duration-200"
              style={{
                transform: expanded ? "rotate(180deg)" : "rotate(0deg)",
                transitionTimingFunction: "cubic-bezier(0.23, 1, 0.32, 1)",
              }}
            />
          )}
        </button>
        {statusNote}
      </div>

      {hasSteps && (
        <div
          aria-hidden={!expanded}
          className="grid transition-[grid-template-rows,opacity] duration-300"
          style={{
            gridTemplateRows: expanded ? "1fr" : "0fr",
            opacity: expanded ? 1 : 0,
            visibility: expanded ? "visible" : "hidden",
            transitionTimingFunction: "cubic-bezier(0.23, 1, 0.32, 1)",
          }}
        >
          <div className="min-h-0 overflow-hidden">
            <div
              ref={listRef}
              onScroll={handleScroll}
              className="thought-scroll max-h-56 overflow-y-auto overscroll-contain pe-2 sm:max-h-64"
            >
              <ol className="pt-1 ps-0.5">
                {events.map((event, index) => {
                  const isLast = index === events.length - 1;
                  const isActive = live && isLast;
                  return (
                    <li key={event.sequence} className="relative flex gap-3">
                      <div className="flex w-4 shrink-0 flex-col items-center">
                        <span className="mt-[3px] flex items-center justify-center">
                          <ThoughtIcon kind={event.kind} active={isActive} />
                        </span>
                        {!isLast && (
                          <span
                            aria-hidden
                            className="my-1 w-px flex-1 bg-line-strong/75"
                          />
                        )}
                      </div>
                      <div
                        className={`min-w-0 flex-1 ${isLast ? "pb-0.5" : "pb-3"}`}
                      >
                        <p
                          dir="auto"
                          className={`text-[13px] leading-5 ${
                            isActive
                              ? "thought-shimmer font-normal"
                              : "text-ink-2"
                          }`}
                        >
                          {describeActivity(event)}
                        </p>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
