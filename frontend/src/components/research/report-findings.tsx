import {
  ArrowUpRight,
  ChevronDown,
  Shield,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";

type Brief = Extract<ResearchReport, { kind: "brief" }>;
type Confidence = Brief["insights"][number]["confidence"];

const DIMENSION_LABELS: Record<"demand" | "compensation" | "skills", string> = {
  demand: "Demand evidence",
  compensation: "Compensation evidence",
  skills: "Skills evidence",
};

function ConfidencePill({ level }: { level: Confidence }) {
  if (level === "High") {
    return (
      <span className="inline-flex items-center gap-1 rounded-chip bg-green/12 px-2 py-0.5 text-[11.5px] font-medium text-green">
        <ShieldCheck aria-hidden className="size-3" />
        High confidence
      </span>
    );
  }
  if (level === "Medium") {
    return (
      <span className="inline-flex items-center gap-1 rounded-chip bg-orange/14 px-2 py-0.5 text-[11.5px] font-medium text-orange">
        <Shield aria-hidden className="size-3" />
        Medium confidence
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-chip border border-line bg-inset px-2 py-0.5 text-[11.5px] font-medium text-ink-2">
      <ShieldAlert aria-hidden className="size-3 text-ink-3" />
      Low confidence
    </span>
  );
}

export function ReportFindings({
  report,
  onSelectFact,
}: {
  report: Brief;
  onSelectFact?: (factId: string, set?: "support" | "base") => void;
}) {
  return (
    <section aria-label="Evidence findings" className="space-y-4">
      <h2 className="text-base font-semibold tracking-[-0.015em] text-ink">
        Verified findings
      </h2>
      <div className="space-y-4">
        {(["demand", "compensation", "skills"] as const).map((dimension) => {
          const findings = report.insights.filter(
            (item) => item.dimension === dimension,
          );
          if (!findings.length) return null;
          return (
            <section
              key={dimension}
              className="rounded-card border border-line bg-surface"
            >
              <div className="flex items-center justify-between border-b border-line px-5 py-3">
                <h3 className="text-[13.5px] font-semibold text-ink">
                  {DIMENSION_LABELS[dimension]}
                </h3>
                <span className="rounded-chip bg-inset px-2 py-0.5 text-[11.5px] font-medium text-ink-2 tabular-nums">
                  {findings.length}
                </span>
              </div>
              <ul className="divide-y divide-line">
                {findings.map((item) => (
                  <li key={item.id} className="space-y-2.5 px-5 py-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <p className="max-w-[68ch] text-[14px] leading-relaxed text-ink">
                        {item.text}
                      </p>
                      {onSelectFact && (
                        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onSelectFact(item.id, "support")}
                            className="inline-flex items-center gap-1 rounded-chip border border-line bg-inset px-2 py-1 text-[11.5px] font-medium text-ink-2 tabular-nums transition-colors hover:border-line-strong hover:text-ink"
                          >
                            <span>Supporting ({item.support_count})</span>
                            <ArrowUpRight aria-hidden className="size-3" />
                          </button>
                          {item.base_count !== item.support_count && (
                            <button
                              type="button"
                              onClick={() => onSelectFact(item.id, "base")}
                              className="inline-flex items-center gap-1 rounded-chip border border-line bg-surface px-2 py-1 text-[11.5px] font-medium text-ink-3 tabular-nums transition-colors hover:border-line-strong hover:text-ink"
                            >
                              <span>Base ({item.base_count})</span>
                              <ArrowUpRight aria-hidden className="size-3" />
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                    <details className="group text-xs text-ink-2">
                      <summary className="inline-flex w-fit cursor-pointer list-none items-center gap-2 rounded-control py-0.5 transition-colors hover:text-ink [&::-webkit-details-marker]:hidden">
                        <ConfidencePill level={item.confidence} />
                        <span className="text-ink-3 tabular-nums">
                          {item.support_count} of {item.base_count}
                        </span>
                        <ChevronDown
                          aria-hidden
                          className="size-3.5 text-ink-3 transition-transform duration-200 ease-out group-open:rotate-180"
                        />
                      </summary>
                      <div className="mt-2 flex flex-wrap items-center gap-1.5 ps-0.5">
                        {item.reasons.map((reason) => (
                          <span
                            key={reason}
                            className="rounded-chip border border-line bg-inset px-2 py-0.5 text-[11px] text-ink-2 capitalize"
                          >
                            {reason.replaceAll("_", " ").toLowerCase()}
                          </span>
                        ))}
                        <span className="font-mono text-[11px] text-ink-3">
                          {item.id}
                        </span>
                      </div>
                    </details>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
    </section>
  );
}
