import { ChevronDown, SlidersHorizontal } from "lucide-react";
import type { RunView } from "@/modules/research/schemas";

const labels: Record<string, string> = {
  role: "Job title",
  seniority: "Seniority",
  location: "Location",
  work_mode: "Work arrangement",
  too_old: "Outside date range",
  unknown_date: "Missing date",
  future: "Future date",
  malformed: "Invalid listing",
  skipped: "Skipped",
  overflow: "Over collection limit",
};

export function SearchSummary({ run }: { run: RunView }) {
  const event = run.activities.findLast(
    (item) => item.kind === "search_finished",
  );
  if (!event) return null;
  const { raw, eligible, reason, exclusions } = event.payload;
  const counts = Object.entries(exclusions ?? {}).sort((a, b) => b[1] - a[1]);
  const preferred = run.resolved_scope?.preferred_skills;
  const required = run.resolved_scope?.required_skills;
  if (
    !counts.length &&
    !preferred?.length &&
    !required?.length &&
    reason !== "BUDGET"
  ) {
    return null;
  }

  return (
    <details open={run.status === "failed"} className="group">
      <summary className="-ms-1.5 inline-flex w-fit cursor-pointer list-none items-center gap-2 rounded-control px-1.5 py-1 text-[13px] font-medium text-ink-2 transition-colors duration-150 hover:text-ink [&::-webkit-details-marker]:hidden">
        <SlidersHorizontal
          aria-hidden
          strokeWidth={1.75}
          className="size-3.5 shrink-0 text-ink-3"
        />
        <span className="tabular-nums">
          {eligible} eligible out of {raw} listings
        </span>
        {reason === "BUDGET" && (
          <span className="text-xs font-normal text-ink-3">
            · Search limit reached
          </span>
        )}
        <ChevronDown
          aria-hidden
          strokeWidth={1.85}
          className="size-3.5 shrink-0 text-ink-3 transition-transform duration-200 ease-out group-open:rotate-180"
        />
      </summary>
      <div className="mt-2 max-w-xl space-y-2.5 rounded-control border border-line bg-surface/60 p-3.5 text-[13px] text-ink-2">
        {(!!required?.length || !!preferred?.length) && (
          <div className="flex flex-wrap gap-3 text-xs">
            {!!required?.length && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-medium text-ink">Required skills:</span>
                {required.map((skill) => (
                  <span
                    key={skill}
                    className="rounded-chip border border-line bg-inset px-2 py-0.5 text-ink"
                  >
                    {skill}
                  </span>
                ))}
              </div>
            )}
            {!!preferred?.length && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-medium text-ink">Preferred skills:</span>
                {preferred.map((skill) => (
                  <span
                    key={skill}
                    className="rounded-chip border border-line bg-inset px-2 py-0.5 text-ink"
                  >
                    {skill}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}
        {!!counts.length && (
          <div className="space-y-1.5">
            <p className="text-xs text-ink-3">
              A listing can miss more than one criterion.
            </p>
            <dl className="grid grid-cols-1 gap-x-6 gap-y-1 sm:grid-cols-2">
              {counts.map(([key, count]) => (
                <div
                  className="flex items-center justify-between gap-3 py-0.5"
                  key={key}
                >
                  <dt className="min-w-0 truncate text-xs text-ink-2">
                    {key.startsWith("skill:")
                      ? "No confirmed match for " + key.slice(6)
                      : (labels[key] ?? key)}
                  </dt>
                  <dd className="shrink-0 text-xs font-medium text-ink tabular-nums">
                    {count}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </div>
    </details>
  );
}
