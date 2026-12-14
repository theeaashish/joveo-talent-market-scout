import {
  AlertCircle,
  Award,
  BriefcaseBusiness,
  CalendarClock,
  Clock,
  Coins,
  Globe,
  Laptop,
  MapPin,
} from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";
import {
  formatDateTime,
  formatSearchWindowDays,
  formatWorkMode,
  parseAttributionLink,
} from "./format";

const PARTIAL_WARNINGS = new Set([
  "SHORTFALL",
  "BUDGET",
  "TRUNCATED",
  "STALLED",
  "PROVIDER_ERROR",
  "MODEL_ERROR",
  "ROUNDS_EXHAUSTED",
]);

export function ReportHeader({ report }: { report: ResearchReport }) {
  const { plan, n, stats, warnings } = report.run_notes;
  const maxDays = formatSearchWindowDays(report);
  const source = parseAttributionLink(report.attribution);
  const locationLabel = [plan.location, plan.region, plan.country]
    .filter(Boolean)
    .join(", ");

  const requiredSkills = report.scope.required_skills;
  const preferredSkills = report.scope.preferred_skills ?? [];
  const hasPartialCoverage =
    report.kind === "brief" &&
    (n < plan.target || warnings.some((w) => PARTIAL_WARNINGS.has(w)));

  return (
    <header className="space-y-4 border-b border-line pb-5">
      <div className="space-y-1.5">
        <h1 className="text-2xl font-semibold tracking-[-0.02em] text-balance text-ink sm:text-[26px]">
          {plan.role} — {plan.location}, {plan.country}
        </h1>
        {plan.variants.length > 0 && (
          <p className="text-[13px] text-ink-2">
            Searched title variants: {[plan.role, ...plan.variants].join(", ")}
          </p>
        )}
      </div>

      <dl className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px] text-ink-2">
        <div className="flex items-center gap-1.5">
          <BriefcaseBusiness
            aria-hidden
            className="size-3.5 shrink-0 text-ink-3"
          />
          <dt className="sr-only">Searched role</dt>
          <dd className="font-medium text-ink">{plan.role}</dd>
        </div>

        <div className="flex items-center gap-1.5">
          <MapPin aria-hidden className="size-3.5 shrink-0 text-ink-3" />
          <dt className="sr-only">Location</dt>
          <dd>
            {locationLabel} ({plan.geography})
          </dd>
        </div>

        <div className="flex items-center gap-1.5">
          <Award aria-hidden className="size-3.5 shrink-0 text-ink-3" />
          <dt className="sr-only">Seniority level</dt>
          <dd>{plan.seniority ?? "All seniority levels"}</dd>
        </div>

        {plan.work_mode !== "any" && (
          <div className="flex items-center gap-1.5">
            <Laptop aria-hidden className="size-3.5 shrink-0 text-ink-3" />
            <dt className="sr-only">Work arrangement filter</dt>
            <dd>{formatWorkMode(plan.work_mode)}</dd>
          </div>
        )}

        <div className="flex items-center gap-1.5">
          <CalendarClock aria-hidden className="size-3.5 shrink-0 text-ink-3" />
          <dt className="sr-only">Search date and time</dt>
          <dd className="tabular-nums">{formatDateTime(report.as_of)}</dd>
        </div>

        <div className="flex items-center gap-1.5">
          <Clock aria-hidden className="size-3.5 shrink-0 text-ink-3" />
          <dt className="sr-only">Search period</dt>
          <dd className="tabular-nums">Last {maxDays} days</dd>
        </div>

        {plan.currency_decision.selected && (
          <div className="flex items-center gap-1.5">
            <Coins aria-hidden className="size-3.5 shrink-0 text-ink-3" />
            <dt className="sr-only">Reporting currency</dt>
            <dd>
              {plan.currency_decision.selected} / year
              {plan.currency_decision.mismatch &&
                plan.currency_decision.native &&
                ` (native ${plan.currency_decision.native})`}
            </dd>
          </div>
        )}

        <div className="flex items-center gap-1.5">
          <Globe aria-hidden className="size-3.5 shrink-0 text-ink-3" />
          <dt className="sr-only">Data source</dt>
          <dd>
            {source.href ? (
              <a
                href={source.href}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-accent-ink underline-offset-4 hover:underline"
              >
                {source.label}
              </a>
            ) : (
              <span>{source.label}</span>
            )}
          </dd>
        </div>
      </dl>

      {(requiredSkills.length > 0 || preferredSkills.length > 0) && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {requiredSkills.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-ink">Required filter:</span>
              {requiredSkills.map((skill) => (
                <span
                  key={skill}
                  className="rounded-chip border border-line-strong bg-surface px-2 py-0.5 font-medium text-ink"
                >
                  {skill}
                </span>
              ))}
            </div>
          )}
          {preferredSkills.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium text-ink-2">
                Preferred (ranking):
              </span>
              {preferredSkills.map((skill) => (
                <span
                  key={skill}
                  className="rounded-chip border border-line bg-inset px-2 py-0.5 text-ink-2"
                >
                  {skill}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {hasPartialCoverage && (
        <div
          role="status"
          className="flex items-start gap-2 rounded-control border border-line bg-inset/60 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-ink-2"
        >
          <AlertCircle
            aria-hidden
            className="mt-0.5 size-4 shrink-0 text-orange"
          />
          <p className="tabular-nums">
            <strong className="font-medium text-ink">Partial sample:</strong>{" "}
            Retained {n} eligible postings out of a {plan.target}-posting target
            ({stats.raw} retrieved). Small or filtered samples reduce
            confidence.
          </p>
        </div>
      )}
    </header>
  );
}
