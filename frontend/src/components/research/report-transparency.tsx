import { ChevronDown, FileText } from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";
import {
  formatDateTime,
  formatSearchWindowDays,
  formatStopReason,
  formatWorkMode,
} from "./format";

function sumDict(record: Record<string, string[]>): number {
  return Object.values(record).reduce((acc, list) => acc + list.length, 0);
}

export function ReportTransparency({ report }: { report: ResearchReport }) {
  const { run_notes, scope } = report;
  const { plan, stats, attempts, exchanges, warnings, limitations, usage } =
    run_notes;
  const failedCount = sumDict(run_notes.failed);
  const skippedCount = sumDict(run_notes.skipped);
  const exclusions = Object.entries(stats.exclusions).sort(
    (a, b) => b[1] - a[1],
  );
  const maxDays = formatSearchWindowDays(report);

  return (
    <details className="group rounded-card border border-line bg-surface">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-5 py-3.5 text-[13.5px] font-medium text-ink-2 transition-colors duration-150 hover:text-ink [&::-webkit-details-marker]:hidden">
        <span className="flex items-center gap-2">
          <FileText aria-hidden className="size-4 text-ink-3" />
          <span>Research notes, coverage &amp; methodology</span>
        </span>
        <ChevronDown
          aria-hidden
          className="size-4 text-ink-3 transition-transform duration-200 ease-out group-open:rotate-180"
        />
      </summary>

      <div className="space-y-5 border-t border-line px-5 py-4 text-[13px] leading-relaxed text-ink-2">
        {/* Coverage summary grid */}
        <section className="space-y-2">
          <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
            Sample &amp; collection funnel
          </h3>
          <dl className="grid grid-cols-2 gap-3 rounded-control border border-line bg-inset/40 p-3.5 sm:grid-cols-4">
            <div>
              <dt className="text-[11.5px] text-ink-3">Target vs retained</dt>
              <dd className="font-medium text-ink tabular-nums">
                {run_notes.n} / {plan.target} target
              </dd>
            </div>
            <div>
              <dt className="text-[11.5px] text-ink-3">
                Retrieved &amp; dupes
              </dt>
              <dd className="font-medium text-ink tabular-nums">
                {stats.raw} raw · {stats.duplicates} dupes
              </dd>
            </div>
            <div>
              <dt className="text-[11.5px] text-ink-3">
                Excluded / skipped / overflow
              </dt>
              <dd className="font-medium text-ink tabular-nums">
                {stats.excluded} excl · {stats.skipped} skip · {stats.overflow}{" "}
                over
              </dd>
            </div>
            <div>
              <dt className="text-[11.5px] text-ink-3">Analysis coverage</dt>
              <dd className="font-medium text-ink tabular-nums">
                {run_notes.a} analyzed · {failedCount} failed · {skippedCount}{" "}
                skipped
              </dd>
            </div>
          </dl>
        </section>

        {/* Resolved scope & currency */}
        <section className="space-y-2">
          <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
            Resolved scope &amp; source
          </h3>
          <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">Role &amp; variants</dt>
              <dd className="text-end font-medium text-ink">
                {[plan.role, ...plan.variants].join(", ")}
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">Location &amp; geography</dt>
              <dd className="text-end font-medium text-ink">
                {[plan.location, plan.region, plan.country]
                  .filter(Boolean)
                  .join(", ")}{" "}
                ({plan.geography})
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">Seniority &amp; work mode</dt>
              <dd className="text-end font-medium text-ink">
                {scope.seniority ?? "Unspecified"} ·{" "}
                {formatWorkMode(scope.work_mode)}
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">Currency decision</dt>
              <dd className="text-end font-medium text-ink">
                {plan.currency_decision.selected ?? "Unavailable"} (
                {plan.currency_decision.origin ?? "none"}
                {plan.currency_decision.mismatch &&
                plan.currency_decision.native
                  ? `, native ${plan.currency_decision.native}`
                  : ""}
                )
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">Search window &amp; as-of</dt>
              <dd className="text-end font-medium text-ink tabular-nums">
                Up to {maxDays} days · {formatDateTime(report.as_of)}
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">Stop reason &amp; ordering</dt>
              <dd className="text-end font-medium text-ink">
                {formatStopReason(run_notes.stop_reason)} · ordering{" "}
                {run_notes.ordering}
              </dd>
            </div>
          </dl>
          {Object.keys(scope.overrides).length > 0 && (
            <p className="text-xs text-ink-3">
              Explicit overrides:{" "}
              {Object.entries(scope.overrides)
                .map(
                  ([k, v]) =>
                    `${k} (${Array.isArray(v) ? v.join(", ") : String(v)})`,
                )
                .join(" · ")}
            </p>
          )}
        </section>

        {/* Compensation coverage */}
        {report.kind === "brief" ? (
          <section className="space-y-1.5">
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Pay disclosure &amp; comparable coverage
            </h3>
            <p className="tabular-nums">
              {report.metrics.d} of {report.metrics.n} postings disclosed pay (
              {report.metrics.disclosure}%), yielding {report.metrics.c}{" "}
              comparable {report.metrics.period}ly observations in{" "}
              {report.metrics.currency ?? "the selected currency"}.
            </p>
          </section>
        ) : (
          <section className="space-y-1.5">
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Pay &amp; signal coverage
            </h3>
            <p>
              Zero retained postings matched the criteria. Demand, compensation,
              and skill measures are marked unavailable (
              {report.unavailable.join(", ")}).
            </p>
          </section>
        )}

        {/* Search rounds / broadening attempts */}
        {attempts.length > 0 && (
          <section className="space-y-2">
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Search rounds &amp; broadening ({attempts.length})
            </h3>
            <ul className="space-y-1 text-xs tabular-nums">
              {attempts.map((attempt) => (
                <li
                  key={attempt.round_index}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-chip bg-inset/50 px-2.5 py-1.5"
                >
                  <span className="font-medium text-ink">
                    Round {attempt.round_index + 1} ·{" "}
                    {attempt.selection?.query ?? "Local recheck"}
                    {attempt.selection?.where
                      ? ` in ${attempt.selection.where}`
                      : ""}
                  </span>
                  <span className="text-ink-2">
                    {attempt.days}d window · {attempt.pages.length} pages ·{" "}
                    {attempt.promoted} promoted · {attempt.outcome}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {/* Exclusions if any */}
        {exclusions.length > 0 && (
          <section className="space-y-1.5">
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Exclusion reasons (can overlap)
            </h3>
            <div className="flex flex-wrap gap-1.5">
              {exclusions.map(([reason, count]) => (
                <span
                  key={reason}
                  className="rounded-chip border border-line bg-inset px-2 py-0.5 text-xs tabular-nums"
                >
                  {reason}: {count}
                </span>
              ))}
            </div>
          </section>
        )}

        {/* Clarifications */}
        {exchanges.length > 0 && (
          <section className="space-y-2">
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Clarification history
            </h3>
            <ul className="space-y-1.5 text-xs">
              {exchanges.flatMap((exchange) =>
                exchange.questions.map((question) => (
                  <li
                    key={`${exchange.pause_id}-${question.id}`}
                    className="rounded-chip bg-inset/50 px-3 py-2"
                  >
                    <p className="text-ink-3">{question.text}</p>
                    <p className="mt-0.5 font-medium text-ink">
                      {exchange.answers[question.id] ?? "—"}
                    </p>
                  </li>
                )),
              )}
            </ul>
          </section>
        )}

        {/* Warnings, assumptions & limitations */}
        {(warnings.length > 0 || limitations.length > 0) && (
          <section className="space-y-2">
            <h3 className="text-xs font-semibold tracking-wide text-ink uppercase">
              Warnings &amp; assumptions
            </h3>
            {warnings.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {warnings.map((code) => (
                  <span
                    key={code}
                    className="rounded-chip border border-line bg-inset px-2 py-0.5 font-mono text-[11px] text-ink-2"
                  >
                    {code}
                  </span>
                ))}
              </div>
            )}
            {limitations.length > 0 && (
              <ul className="list-disc space-y-1 ps-5">
                {limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            )}
          </section>
        )}

        {/* Confidence & model diagnostics */}
        <section className="space-y-1.5 border-t border-line pt-3 text-xs text-ink-3">
          <p>
            Policy confidence checks support volume, coverage ratio, and sample
            completeness. Brief composition{" "}
            {run_notes.fallback
              ? "used deterministic fallback ordering of verified facts."
              : "used model-assisted brief selection over verified facts."}
          </p>
          {usage.length > 0 && (
            <p className="tabular-nums">
              Model stages: {usage.length} calls ·{" "}
              {usage
                .map((call) => `${call.stage} (${call.outcome})`)
                .join(", ")}
            </p>
          )}
          <p className="font-mono text-[11px]">
            Run {report.run_id} · schema v{report.schema_version} · policy v
            {report.policy_version}
          </p>
        </section>
      </div>
    </details>
  );
}
