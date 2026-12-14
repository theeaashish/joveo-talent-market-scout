import { AlertTriangle, ArrowUpRight, Scale, TrendingUp } from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";

type Brief = Extract<ResearchReport, { kind: "brief" }>;

function OutlookBadge({ label }: { label: Brief["outlook"]["label"] }) {
  if (label === "Favourable") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-chip bg-green/12 px-2.5 py-1 text-xs font-medium text-green">
        <TrendingUp aria-hidden className="size-3.5 shrink-0" />
        Favourable
      </span>
    );
  }
  if (label === "Hard to fill") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-chip bg-red/12 px-2.5 py-1 text-xs font-medium text-red">
        <AlertTriangle aria-hidden className="size-3.5 shrink-0" />
        Hard to fill
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-chip bg-orange/14 px-2.5 py-1 text-xs font-medium text-orange">
      <Scale aria-hidden className="size-3.5 shrink-0" />
      Competitive
    </span>
  );
}

export function ReportSummaryOutlook({
  report,
  onSelectFact,
}: {
  report: Brief;
  onSelectFact?: (factId: string, set?: "support" | "base") => void;
}) {
  const { summary, outlook, metrics } = report;

  return (
    <section
      aria-label="Executive brief and hiring outlook"
      className="grid grid-cols-1 gap-4 lg:grid-cols-12"
    >
      <div className="flex min-w-0 flex-col justify-between gap-4 rounded-card border border-line bg-surface p-5 lg:col-span-7">
        <div className="space-y-3">
          <h2 className="text-base font-semibold tracking-[-0.015em] text-ink">
            Market brief
          </h2>
          <div className="max-w-[65ch] space-y-2.5 text-[14.5px] leading-[1.6] text-pretty text-ink">
            {summary.map((sentence, index) => (
              <p key={`${index}-${sentence.fact_ids.join(",")}`}>
                <span>{sentence.text}</span>
                {onSelectFact && sentence.fact_ids.length > 0 && (
                  <span className="ms-1.5 inline-flex flex-wrap items-center gap-1 align-baseline">
                    {sentence.fact_ids.map((factId) => (
                      <button
                        key={factId}
                        type="button"
                        onClick={() => onSelectFact(factId, "support")}
                        className="inline-flex items-center gap-0.5 rounded-chip border border-line bg-inset px-1.5 py-0.5 font-mono text-[11px] font-medium text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
                      >
                        {factId}
                        <ArrowUpRight aria-hidden className="size-2.5" />
                      </button>
                    ))}
                  </span>
                )}
              </p>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 border-t border-line pt-3 text-xs text-ink-3 tabular-nums">
          <span>
            Skills assessed:{" "}
            <strong className="font-medium text-ink">{metrics.a}</strong> of{" "}
            {metrics.n} collected postings
          </span>
          {onSelectFact ? (
            <button
              type="button"
              onClick={() => onSelectFact("fortnight", "support")}
              className="inline-flex items-center gap-1 transition-colors hover:text-ink"
            >
              <span>
                Last 14 days:{" "}
                <strong className="font-medium text-ink">{metrics.h}</strong>{" "}
                dated adverts
              </span>
              <ArrowUpRight aria-hidden className="size-3" />
            </button>
          ) : (
            <span>
              Last 14 days:{" "}
              <strong className="font-medium text-ink">{metrics.h}</strong>{" "}
              dated adverts
            </span>
          )}
        </div>
      </div>

      <div className="flex min-w-0 flex-col justify-between gap-4 rounded-card border border-line bg-surface p-5 lg:col-span-5">
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold tracking-[-0.015em] text-ink">
              Hiring outlook
            </h2>
            <OutlookBadge label={outlook.label} />
          </div>
          <p className="text-[13.5px] leading-[1.55] text-pretty text-ink-2">
            {outlook.reason}
          </p>
          <p className="text-xs leading-relaxed text-ink-3">
            Demand-based proxy from employer advert volume and recency; does not
            directly measure candidate supply or time to hire.
          </p>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3 text-xs text-ink-3">
          <span>
            {outlook.basis === "proxy"
              ? "Demand-based proxy"
              : "Planning assumption"}
          </span>
          <div className="flex items-center gap-2">
            <span className="rounded-chip border border-line bg-inset px-2 py-0.5 font-medium text-ink-2">
              {outlook.confidence} confidence
            </span>
            {onSelectFact && (
              <button
                type="button"
                onClick={() => onSelectFact("recent", "support")}
                className="inline-flex items-center gap-0.5 font-medium text-accent-ink hover:underline"
              >
                <span>Evidence</span>
                <ArrowUpRight aria-hidden className="size-3" />
              </button>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
