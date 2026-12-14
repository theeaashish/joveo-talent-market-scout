import { ArrowUpRight } from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";
import { formatMoney } from "./format";

type Brief = Extract<ResearchReport, { kind: "brief" }>;

type StatCardItem = {
  label: string;
  value: string;
  detail: string;
  factId?: string;
  traceLabel?: string;
};

export function ReportKpiGrid({
  report,
  onSelectFact,
}: {
  report: Brief;
  onSelectFact?: (factId: string, set?: "support" | "base") => void;
}) {
  const { metrics, run_notes } = report;
  const disclosurePct = `${Number(metrics.disclosure).toFixed(0)}%`;

  const medianFormatted =
    metrics.median && metrics.c > 0
      ? formatMoney(metrics.median, metrics.currency, true)
      : metrics.d === 0
        ? "Undisclosed"
        : "Insufficient data";

  const medianDetail =
    metrics.c > 0 && metrics.q1 && metrics.q3
      ? `Middle 50% (25th–75th): ${formatMoney(metrics.q1, metrics.currency, true)}–${formatMoney(metrics.q3, metrics.currency, true)} · ${metrics.c} comp. annual`
      : metrics.d > 0
        ? `${metrics.d} disclosed; 0 comparable annual in ${metrics.currency ?? "selected currency"}`
        : "No disclosed salaries in collected sample";

  const stats: StatCardItem[] = [
    {
      label: "Collected sample",
      value: metrics.n.toLocaleString(),
      detail: `${run_notes.stats.raw} retrieved · sample, not total market`,
      factId: "volume",
      traceLabel: "Inspect sample",
    },
    {
      label: "Unique employers",
      value: metrics.distinct_employers.toLocaleString(),
      detail:
        metrics.missing_employers > 0
          ? `${metrics.missing_employers} postings lacked employer`
          : "All collected postings named an employer",
      factId: metrics.employers.length > 0 ? "volume" : undefined,
      traceLabel: "Inspect postings",
    },
    {
      label: metrics.currency
        ? `Median annual pay (${metrics.currency})`
        : "Median annual pay",
      value: medianFormatted,
      detail: medianDetail,
      factId: metrics.c > 0 ? "pay" : undefined,
      traceLabel: "Inspect comparable pay",
    },
    {
      label: "Salary disclosure",
      value: disclosurePct,
      detail: `${metrics.d} of ${metrics.n} postings disclosed pay`,
      factId: metrics.d > 0 ? "disclosure" : undefined,
      traceLabel: "Inspect disclosed pay",
    },
  ];

  return (
    <section aria-label="Key market metrics">
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {stats.map((stat) => (
          <div
            key={stat.label}
            className="flex min-w-0 flex-col justify-between gap-2 rounded-card border border-line bg-surface p-4"
          >
            <div className="flex items-start justify-between gap-2">
              <dt className="text-[12.5px] font-medium text-ink-2">
                {stat.label}
              </dt>
              {stat.factId && onSelectFact && (
                <button
                  type="button"
                  onClick={() => onSelectFact(stat.factId!, "support")}
                  title={stat.traceLabel}
                  aria-label={`${stat.traceLabel} (${stat.label})`}
                  className="flex size-5 shrink-0 items-center justify-center rounded-chip text-ink-3 transition-colors hover:bg-hover hover:text-ink"
                >
                  <ArrowUpRight aria-hidden className="size-3.5" />
                </button>
              )}
            </div>
            <dd className="text-[22px] leading-tight font-semibold tracking-[-0.02em] text-ink tabular-nums">
              {stat.value}
            </dd>
            <dd className="text-[12px] leading-snug text-ink-3 tabular-nums">
              {stat.detail}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
