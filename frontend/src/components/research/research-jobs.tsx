import { useMemo, useState } from "react";
import {
  ArrowUpRight,
  Banknote,
  Building2,
  Calendar,
  CheckCircle2,
  Filter,
  Laptop,
  MapPin,
  X,
} from "lucide-react";
import { Streamdown } from "streamdown";
import { Button } from "@/components/ui/button";
import { useEvidence } from "@/modules/research/hooks/use-outputs";
import type { ResearchReport } from "@/modules/research/report-schema";
import {
  collectTraceableFacts,
  formatDateTime,
  formatExtractedWorkArrangement,
  formatMoney,
  type TraceableFact,
} from "./format";

const FACT_GROUPS: TraceableFact["group"][] = [
  "Demand & recency",
  "Compensation",
  "Skills",
  "Employers",
  "Titles",
];

export function ResearchJobs({
  id,
  report,
  fact: controlledFact,
  factSet: controlledSet,
  onFactChange,
  onFactSetChange,
}: {
  id: string;
  report?: ResearchReport;
  fact?: string;
  factSet?: "support" | "base";
  onFactChange?: (fact: string) => void;
  onFactSetChange?: (set: "support" | "base") => void;
}) {
  const preferred = report?.scope.preferred_skills ?? [];
  const [uncontrolledFact, setUncontrolledFact] = useState("");
  const [uncontrolledSet, setUncontrolledSet] = useState<"support" | "base">(
    "support",
  );
  const fact = controlledFact ?? uncontrolledFact;
  const factSet = controlledSet ?? uncontrolledSet;
  const setFact = onFactChange ?? setUncontrolledFact;
  const setFactSet = onFactSetChange ?? setUncontrolledSet;

  const traceableFacts = useMemo(
    () => (report?.kind === "brief" ? collectTraceableFacts(report) : []),
    [report],
  );

  const {
    data,
    error,
    isExpired,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
    refetch,
  } = useEvidence(id, {
    ...(fact && { fact_id: fact, set: factSet }),
    ...(preferred.length && { order: "relevance" }),
  });

  const jobs = data?.pages.flatMap((page) => page.items);
  const calculation = fact ? (jobs?.[0]?.calculation ?? null) : null;
  const activeFactMeta = traceableFacts.find((item) => item.id === fact);

  if (isExpired || error?.status === 404) {
    return (
      <div className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2">
        Research unavailable or expired.
      </div>
    );
  }

  return (
    <section aria-label="Job posting evidence" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-surface px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          {traceableFacts.length > 0 && (
            <label className="flex flex-wrap items-center gap-2 text-[13px] font-medium text-ink-2">
              <Filter aria-hidden className="size-3.5 text-ink-3" />
              <span>Filter by skill or finding</span>
              <select
                className="max-w-full rounded-control border border-line-strong bg-surface px-2.5 py-1.5 text-[13px] text-ink outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
                value={fact}
                onChange={(e) => setFact(e.target.value)}
              >
                <option value="">All collected postings</option>
                {FACT_GROUPS.map((group) => {
                  const groupItems = traceableFacts.filter(
                    (item) => item.group === group,
                  );
                  if (!groupItems.length) return null;
                  return (
                    <optgroup key={group} label={group}>
                      {groupItems.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.label}
                          {item.countLabel ? ` (${item.countLabel})` : ""}
                        </option>
                      ))}
                    </optgroup>
                  );
                })}
              </select>
            </label>
          )}

          {fact && (
            <div
              role="group"
              aria-label="Evidence set"
              className="inline-flex items-center rounded-control border border-line bg-inset p-0.5 text-xs"
            >
              {(
                [
                  { id: "support", label: "Supporting" },
                  { id: "base", label: "Calculation base" },
                ] as const
              ).map((option) => {
                const active = factSet === option.id;
                return (
                  <button
                    key={option.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setFactSet(option.id)}
                    className={`rounded-[6px] px-2.5 py-1 font-medium transition-colors duration-150 ${
                      active
                        ? "bg-surface text-ink shadow-xs"
                        : "text-ink-2 hover:text-ink"
                    }`}
                  >
                    {option.label}
                  </button>
                );
              })}
            </div>
          )}

          {fact && (
            <button
              type="button"
              onClick={() => setFact("")}
              className="inline-flex items-center gap-1 rounded-chip px-2 py-1 text-xs text-ink-2 hover:bg-hover hover:text-ink"
            >
              <X aria-hidden className="size-3" />
              <span>Clear</span>
            </button>
          )}

          {preferred.length > 0 && (
            <span className="rounded-chip border border-line bg-inset px-2.5 py-1 text-xs text-ink-2">
              Ranked by preferred skills: {preferred.join(", ")}
            </span>
          )}
        </div>

        {report && (
          <Streamdown mode="static" className="text-xs text-ink-3">
            {report.attribution}
          </Streamdown>
        )}
      </div>

      {fact && calculation && (
        <div
          aria-label="Fact calculation metadata"
          className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-inset/50 px-4 py-3 text-xs text-ink-2"
        >
          <div className="space-y-0.5">
            <p className="font-medium text-ink">
              {activeFactMeta?.label ?? fact} ·{" "}
              <span className="font-mono text-[11px] text-ink-3">{fact}</span>
            </p>
            <p className="text-ink-2">
              Method: {calculation.calculation} · Unit: {calculation.unit} ·
              Coverage:{" "}
              <span className="tabular-nums">{calculation.coverage}</span>
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="rounded-chip border border-line bg-surface px-2 py-0.5 font-medium text-ink">
              {`${calculation.confidence} confidence`}
            </span>
            {calculation.reasons.map((reason) => (
              <span
                key={reason}
                className="rounded-chip border border-line bg-surface px-2 py-0.5 text-[11px] text-ink-3 capitalize"
              >
                {reason.replaceAll("_", " ").toLowerCase()}
              </span>
            ))}
          </div>
        </div>
      )}

      {!jobs && !error && (
        <p role="status" className="text-sm text-ink-2">
          Loading evidence…
        </p>
      )}

      {jobs?.length === 0 && !hasNextPage && (
        <div className="rounded-card border border-line bg-surface p-6 text-sm text-ink-2">
          No matching job postings were retained for this filter.
        </div>
      )}

      <ul className="space-y-3">
        {jobs?.map((job) => {
          const matches = preferred.filter((skill) =>
            Object.hasOwn(job.skill_spans, skill),
          );
          const arrangement = formatExtractedWorkArrangement(
            job.extraction?.work_mode,
          );
          const pay = job.pay;
          const range = [...new Set([pay.low, pay.high].filter(Boolean))]
            .map((amount) =>
              Number(amount).toLocaleString(undefined, {
                maximumFractionDigits: 8,
              }),
            )
            .join(" – ");
          const retrievedAt = job.origins[0]?.retrieved_at;

          return (
            <li
              key={job.evidence_id}
              className="space-y-2.5 rounded-card border border-line bg-surface p-4 transition-colors duration-150 hover:border-line-strong"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <h3 className="min-w-0 text-[15px] font-semibold tracking-[-0.01em] text-ink">
                  {job.url ? (
                    <a
                      className="inline-flex items-center gap-1 underline-offset-4 hover:underline"
                      href={job.url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      <span>{job.title}</span>
                      <ArrowUpRight
                        aria-hidden
                        className="size-4 shrink-0 text-accent-ink"
                      />
                    </a>
                  ) : (
                    job.title
                  )}
                </h3>
                {pay.disclosed && range ? (
                  <span className="inline-flex shrink-0 items-center gap-1.5 rounded-chip border border-line bg-inset px-2.5 py-1 text-xs font-medium text-ink tabular-nums">
                    <Banknote aria-hidden className="size-3.5 text-green" />
                    {[pay.currency, range, pay.period && "per " + pay.period]
                      .filter(Boolean)
                      .join(" ")}
                    {pay.annual && (
                      <span className="text-ink-3">
                        · {formatMoney(pay.annual, pay.currency, true)}/yr
                      </span>
                    )}
                  </span>
                ) : (
                  <span className="shrink-0 rounded-chip border border-line bg-inset px-2 py-0.5 text-[11px] text-ink-3">
                    {job.salary_is_predicted
                      ? "Predicted pay excluded"
                      : "Pay undisclosed"}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px] text-ink-2">
                {job.company && (
                  <span className="inline-flex items-center gap-1.5">
                    <Building2 aria-hidden className="size-3.5 text-ink-3" />
                    {job.company}
                  </span>
                )}
                {job.location && (
                  <span className="inline-flex items-center gap-1.5">
                    <MapPin aria-hidden className="size-3.5 text-ink-3" />
                    {job.location}
                  </span>
                )}
                {arrangement && (
                  <span className="inline-flex items-center gap-1.5">
                    <Laptop aria-hidden className="size-3.5 text-ink-3" />
                    {arrangement}
                  </span>
                )}
              </div>

              {(matches.length > 0 ||
                (job.extraction?.skills.length ?? 0) > 0) && (
                <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                  {matches.length > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-chip bg-accent-tint px-2 py-0.5 text-xs font-medium text-accent-ink">
                      <CheckCircle2 aria-hidden className="size-3" />
                      Matched {matches.join(", ")}
                    </span>
                  )}
                  {job.extraction?.skills.map((skill) => (
                    <span
                      key={skill}
                      className="rounded-chip border border-line bg-inset px-2 py-0.5 text-xs text-ink-2"
                    >
                      {skill}
                    </span>
                  ))}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
                <span>Source: {job.provider}</span>
                {job.created && (
                  <span className="inline-flex items-center gap-1 tabular-nums">
                    <Calendar aria-hidden className="size-3" />
                    Posted {new Date(job.created).toLocaleDateString()}
                  </span>
                )}
                {retrievedAt && (
                  <span className="tabular-nums">
                    Retrieved {formatDateTime(retrievedAt)}
                  </span>
                )}
                <span className="font-mono text-[11px]">{job.evidence_id}</span>
              </div>
            </li>
          );
        })}
      </ul>

      {error && (
        <p role="alert" className="text-sm text-red">
          {error.message}
        </p>
      )}

      {(hasNextPage || error) && (
        <div className="pt-1">
          <Button
            type="button"
            variant="outline"
            disabled={isFetchingNextPage}
            onClick={() => (hasNextPage ? fetchNextPage() : refetch())}
          >
            {isFetchingNextPage
              ? "Loading…"
              : error
                ? "Try again"
                : "Load more jobs"}
          </Button>
        </div>
      )}
    </section>
  );
}
