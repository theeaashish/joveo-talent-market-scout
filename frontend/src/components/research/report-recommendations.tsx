import {
  ArrowUpRight,
  BriefcaseBusiness,
  CheckCircle2,
  Coins,
  Tag,
} from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";
import { formatMoney } from "./format";

type Brief = Extract<ResearchReport, { kind: "brief" }>;

export function ReportRecommendations({
  report,
  onSelectFact,
}: {
  report: Brief;
  onSelectFact?: (factId: string, set?: "support" | "base") => void;
}) {
  const { recommendations, metrics } = report;
  const bandLabel = recommendations.band
    ? `${formatMoney(recommendations.band[0], metrics.currency)} – ${formatMoney(recommendations.band[1], metrics.currency)} / ${metrics.period}`
    : "Withheld pending broader pay evidence";

  return (
    <section
      aria-label="Hiring recommendations"
      className="space-y-4 rounded-card border border-line bg-surface p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold tracking-[-0.015em] text-ink">
          Hiring recommendations
        </h2>
        {onSelectFact && recommendations.fact_ids.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            {recommendations.fact_ids.map((factId) => (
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
          </div>
        )}
      </div>

      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="space-y-1.5 rounded-control border border-line bg-inset/50 p-3.5">
          <dt className="flex items-center gap-1.5 text-xs font-medium text-ink-2">
            <BriefcaseBusiness aria-hidden className="size-3.5 text-ink-3" />
            Target title
          </dt>
          <dd className="text-[14px] font-semibold text-ink">
            {recommendations.title}
          </dd>
          {metrics.titles.length > 0 && (
            <dd className="flex flex-wrap gap-1.5 pt-0.5">
              {metrics.titles.map((title) =>
                onSelectFact ? (
                  <button
                    key={title.fact_id}
                    type="button"
                    onClick={() => onSelectFact(title.fact_id, "support")}
                    className="inline-flex items-center gap-0.5 rounded-chip border border-line bg-surface px-1.5 py-0.5 text-[11.5px] text-ink-2 tabular-nums transition-colors hover:border-line-strong hover:text-ink"
                  >
                    <span>
                      {title.name} ({title.count})
                    </span>
                    <ArrowUpRight aria-hidden className="size-2.5 text-ink-3" />
                  </button>
                ) : (
                  <span
                    key={title.fact_id}
                    className="text-xs text-ink-3 tabular-nums"
                  >
                    {title.name} ({title.count})
                  </span>
                ),
              )}
            </dd>
          )}
        </div>

        <div className="space-y-1 rounded-control border border-line bg-inset/50 p-3.5">
          <dt className="flex items-center gap-1.5 text-xs font-medium text-ink-2">
            <Coins aria-hidden className="size-3.5 text-ink-3" />
            Suggested annual band
          </dt>
          <dd className="text-[14px] font-semibold text-ink tabular-nums">
            {bandLabel}
          </dd>
          {metrics.c > 0 && recommendations.band && (
            <dd className="text-xs text-ink-3 tabular-nums">
              Based on {metrics.c} comparable annual ads in {metrics.currency}
            </dd>
          )}
        </div>

        <div className="space-y-1.5 rounded-control border border-line bg-inset/50 p-3.5">
          <dt className="flex items-center gap-1.5 text-xs font-medium text-ink-2">
            <Tag aria-hidden className="size-3.5 text-ink-3" />
            Priority JD skills
          </dt>
          <dd className="flex flex-wrap gap-1.5">
            {recommendations.skills.length > 0 ? (
              recommendations.skills.map((skill) => (
                <span
                  key={skill}
                  className="rounded-chip border border-line bg-surface px-2 py-0.5 text-xs font-medium text-ink"
                >
                  {skill}
                </span>
              ))
            ) : (
              <span className="text-xs text-ink-3">Insufficient evidence</span>
            )}
          </dd>
        </div>
      </dl>

      {recommendations.reasons.length > 0 && (
        <ul className="max-w-[68ch] space-y-2 pt-1 text-[13.5px] leading-relaxed text-ink-2">
          {recommendations.reasons.map((reason) => (
            <li key={reason} className="flex items-start gap-2">
              <CheckCircle2
                aria-hidden
                className="mt-0.5 size-4 shrink-0 text-accent-ink"
              />
              <span>{reason}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
