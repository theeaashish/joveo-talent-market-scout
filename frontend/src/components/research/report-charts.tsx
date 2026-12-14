"use client";

import { useSyncExternalStore, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ArrowUpRight, Info } from "lucide-react";
import type { ResearchReport } from "@/modules/research/report-schema";
import { formatMoney, formatNewestAge, formatSearchWindowDays } from "./format";

type Brief = Extract<ResearchReport, { kind: "brief" }>;

const emptySubscribe = () => () => {};

function useHydrated(): boolean {
  return useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );
}

function usePrefersReducedMotion(): boolean {
  return useSyncExternalStore(
    (onStoreChange) => {
      if (typeof window === "undefined" || !window.matchMedia) return () => {};
      const media = window.matchMedia("(prefers-reduced-motion: reduce)");
      media.addEventListener("change", onStoreChange);
      return () => media.removeEventListener("change", onStoreChange);
    },
    () =>
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches,
    () => false,
  );
}

function ChartCard({
  title,
  subtitle,
  meta,
  children,
  footer,
}: {
  title: string;
  subtitle?: string | null;
  meta?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <section className="flex min-w-0 flex-col justify-between gap-4 rounded-card border border-line bg-surface p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-0.5">
          <h3 className="text-[15px] font-semibold tracking-[-0.015em] text-ink">
            {title}
          </h3>
          {subtitle && (
            <p className="text-[12.5px] text-ink-2 tabular-nums">{subtitle}</p>
          )}
        </div>
        {meta}
      </div>
      <div className="min-w-0">{children}</div>
      {footer && (
        <div className="border-t border-line pt-3 text-xs text-ink-3">
          {footer}
        </div>
      )}
    </section>
  );
}

function TooltipBox({
  title,
  rows,
}: {
  title: string;
  rows: { label: string; value: string }[];
}) {
  return (
    <div className="rounded-control border border-line bg-popover px-3 py-2 text-xs shadow-raised">
      <p className="font-medium text-ink">{title}</p>
      <div className="mt-1 space-y-0.5">
        {rows.map((row) => (
          <p
            key={row.label}
            className="flex items-center justify-between gap-4 text-ink-2"
          >
            <span>{row.label}</span>
            <span className="font-medium text-ink tabular-nums">
              {row.value}
            </span>
          </p>
        ))}
      </div>
    </div>
  );
}

function UnavailableBox({ message }: { message: string }) {
  return (
    <div className="flex min-h-44 items-center gap-2.5 rounded-control border border-dashed border-line-strong bg-inset/40 px-4 py-6 text-[13px] text-ink-2">
      <Info aria-hidden className="size-4 shrink-0 text-ink-3" />
      <p className="leading-relaxed text-pretty">{message}</p>
    </div>
  );
}

export function ReportCharts({
  report,
  onSelectFact,
}: {
  report: Brief;
  onSelectFact?: (factId: string, set?: "support" | "base") => void;
}) {
  const hydrated = useHydrated();
  const reducedMotion = usePrefersReducedMotion();
  const { metrics, recommendations, scope } = report;
  const maxDays = formatSearchWindowDays(report);
  const newestAge = formatNewestAge(metrics.newest_age_seconds);

  const recencyBuckets = [
    {
      window: "0–7d",
      description: "Last 7 days",
      postings: metrics.f,
      factId: "recent" as string | undefined,
    },
    {
      window: "8–14d",
      description: "Preceding 7 days",
      postings: Math.max(0, metrics.h - metrics.f),
      factId: "previous" as string | undefined,
    },
    {
      window: maxDays > 14 ? `15–${maxDays}d` : "Older",
      description: `Earlier in ${maxDays}d window`,
      postings: Math.max(0, metrics.k - metrics.h),
      factId: "volume" as string | undefined,
    },
    ...(metrics.unknown_dates > 0
      ? [
          {
            window: "Undated",
            description: "Missing publication date",
            postings: metrics.unknown_dates,
            factId: "volume" as string | undefined,
          },
        ]
      : []),
  ];

  const hasPayQuartiles =
    metrics.c > 0 &&
    metrics.q1 !== null &&
    metrics.median !== null &&
    metrics.q3 !== null;

  const compensationData = hasPayQuartiles
    ? [
        {
          tier: "25th (Q1)",
          amount: Number(metrics.q1),
          fill: "var(--chart-2)",
        },
        {
          tier: "Median (50th)",
          amount: Number(metrics.median),
          fill: "var(--chart-1)",
        },
        {
          tier: "75th (Q3)",
          amount: Number(metrics.q3),
          fill: "var(--chart-3)",
        },
      ]
    : [];

  const skillsData = metrics.skills.map((skill) => ({
    ...skill,
    share: metrics.a > 0 ? Math.round((skill.count / metrics.a) * 100) : 0,
  }));

  const maxEmployerCount = metrics.employers[0]?.count ?? 1;
  const requiredSet = new Set(
    scope.required_skills.map((s) => s.trim().toLowerCase()),
  );

  return (
    <section
      aria-label="Market intelligence breakdown"
      className="grid grid-cols-1 gap-4 lg:grid-cols-2"
    >
      {/* Posting recency distribution */}
      <ChartCard
        title="Posting recency"
        subtitle={
          metrics.k > 0
            ? `${metrics.k} of ${metrics.n} postings dated across ${maxDays}d window`
            : "No dated postings in sample"
        }
        meta={
          newestAge && (
            <span className="rounded-chip border border-line bg-inset px-2 py-0.5 text-[11.5px] font-medium text-ink-2 tabular-nums">
              Newest {newestAge}
            </span>
          )
        }
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2 tabular-nums">
            <span>
              Last 7 days:{" "}
              <strong className="font-medium text-ink">{metrics.f}</strong> (
              {metrics.k > 0 ? Math.round((metrics.f / metrics.k) * 100) : 0}%
              of dated)
            </span>
            {onSelectFact && metrics.k > 0 ? (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => onSelectFact("recent", "support")}
                  className="inline-flex items-center gap-0.5 font-medium text-ink-2 hover:text-ink"
                >
                  <span>0–7d</span>
                  <ArrowUpRight aria-hidden className="size-3" />
                </button>
                <button
                  type="button"
                  onClick={() => onSelectFact("previous", "support")}
                  className="inline-flex items-center gap-0.5 font-medium text-ink-2 hover:text-ink"
                >
                  <span>8–14d</span>
                  <ArrowUpRight aria-hidden className="size-3" />
                </button>
              </div>
            ) : (
              <span>
                {metrics.unknown_dates > 0
                  ? `${metrics.unknown_dates} undated`
                  : "All postings dated"}
              </span>
            )}
          </div>
        }
      >
        {metrics.k === 0 ? (
          <UnavailableBox
            message={
              metrics.unavailable.recent ??
              "No publication timestamps were supplied for these postings."
            }
          />
        ) : (
          <div className="h-[210px] w-full min-w-0">
            {hydrated ? (
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <BarChart
                  data={recencyBuckets}
                  margin={{ top: 8, right: 10, left: -16, bottom: 0 }}
                  barSize={40}
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--line)"
                    strokeDasharray="3 3"
                  />
                  <XAxis
                    dataKey="window"
                    tickLine={false}
                    axisLine={false}
                    tick={{ fill: "var(--ink-3)", fontSize: 12 }}
                    dy={6}
                  />
                  <YAxis
                    allowDecimals={false}
                    tickLine={false}
                    axisLine={false}
                    tick={{ fill: "var(--ink-3)", fontSize: 12 }}
                  />
                  <Tooltip
                    cursor={{ fill: "var(--hover)", opacity: 0.6 }}
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const item = payload[0]?.payload as {
                        window: string;
                        description: string;
                        postings: number;
                      };
                      const pct =
                        metrics.n > 0
                          ? Math.round((item.postings / metrics.n) * 100)
                          : 0;
                      return (
                        <TooltipBox
                          title={`${item.window} · ${item.description}`}
                          rows={[
                            {
                              label: "Collected postings",
                              value: `${item.postings} (${pct}% of sample)`,
                            },
                          ]}
                        />
                      );
                    }}
                  />
                  <Bar
                    dataKey="postings"
                    fill="var(--chart-1)"
                    radius={[6, 6, 0, 0]}
                    isAnimationActive={!reducedMotion}
                    animationDuration={300}
                  />
                </BarChart>
              </ResponsiveContainer>
            ) : null}
          </div>
        )}
      </ChartCard>

      {/* Compensation benchmarks */}
      <ChartCard
        title="Compensation benchmarks"
        subtitle={
          hasPayQuartiles
            ? `Annual ${metrics.currency ?? ""} quartiles · ${metrics.c} of ${metrics.n} comparable`
            : `${metrics.d} of ${metrics.n} disclosed · ${metrics.c} comparable`
        }
        meta={
          <span className="rounded-chip border border-line bg-inset px-2 py-0.5 text-[11.5px] font-medium text-ink-2 tabular-nums">
            {Number(metrics.disclosure).toFixed(0)}% disclosed
          </span>
        }
        footer={
          <div className="space-y-1.5">
            {hasPayQuartiles ? (
              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 tabular-nums">
                <span>
                  25th{" "}
                  <strong className="font-medium text-ink">
                    {formatMoney(metrics.q1!, metrics.currency, true)}
                  </strong>
                </span>
                <span>
                  Median{" "}
                  <strong className="font-medium text-ink">
                    {formatMoney(metrics.median!, metrics.currency, true)}
                  </strong>
                </span>
                <span>
                  75th{" "}
                  <strong className="font-medium text-ink">
                    {formatMoney(metrics.q3!, metrics.currency, true)}
                  </strong>
                </span>
                {recommendations.band && (
                  <span>
                    Target{" "}
                    <strong className="font-medium text-accent-ink">
                      {formatMoney(
                        recommendations.band[0],
                        metrics.currency,
                        true,
                      )}
                      –
                      {formatMoney(
                        recommendations.band[1],
                        metrics.currency,
                        true,
                      )}
                    </strong>
                  </span>
                )}
              </div>
            ) : (
              <p>
                {metrics.d === 0
                  ? "No postings in the collected sample disclosed salary."
                  : `Pay disclosed on ${metrics.d} postings, but ${metrics.c} yielded comparable annual amounts.`}
              </p>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
              <span>
                Middle 50% (25th–75th pct), not min/max. Annualized{" "}
                {metrics.currency ?? "currency"}.
              </span>
              {onSelectFact && (metrics.c > 0 || metrics.d > 0) && (
                <div className="flex items-center gap-2">
                  {metrics.c > 0 && (
                    <button
                      type="button"
                      onClick={() => onSelectFact("pay", "support")}
                      className="inline-flex items-center gap-0.5 font-medium text-ink-2 hover:text-ink"
                    >
                      <span>Comparable</span>
                      <ArrowUpRight aria-hidden className="size-3" />
                    </button>
                  )}
                  {metrics.d > 0 && (
                    <button
                      type="button"
                      onClick={() => onSelectFact("disclosure", "support")}
                      className="inline-flex items-center gap-0.5 font-medium text-ink-2 hover:text-ink"
                    >
                      <span>Disclosed</span>
                      <ArrowUpRight aria-hidden className="size-3" />
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        }
      >
        {!hasPayQuartiles ? (
          <UnavailableBox
            message={
              metrics.d === 0
                ? "Undisclosed pay: zero collected postings included salary data."
                : (metrics.unavailable.pay ??
                  "Insufficient comparable annual salary observations to calculate quartiles.")
            }
          />
        ) : (
          <div className="h-[210px] w-full min-w-0">
            {hydrated ? (
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <BarChart
                  data={compensationData}
                  margin={{ top: 8, right: 10, left: -4, bottom: 0 }}
                  barSize={42}
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--line)"
                    strokeDasharray="3 3"
                  />
                  <XAxis
                    dataKey="tier"
                    tickLine={false}
                    axisLine={false}
                    tick={{ fill: "var(--ink-3)", fontSize: 12 }}
                    dy={6}
                  />
                  <YAxis
                    tickLine={false}
                    axisLine={false}
                    width={62}
                    tick={{ fill: "var(--ink-3)", fontSize: 12 }}
                    tickFormatter={(value: number) =>
                      formatMoney(value, metrics.currency, true)
                    }
                  />
                  <Tooltip
                    cursor={{ fill: "var(--hover)", opacity: 0.6 }}
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const item = payload[0]?.payload as {
                        tier: string;
                        amount: number;
                      };
                      return (
                        <TooltipBox
                          title={item.tier}
                          rows={[
                            {
                              label: "Annual pay",
                              value: formatMoney(
                                item.amount,
                                metrics.currency,
                                false,
                              ),
                            },
                          ]}
                        />
                      );
                    }}
                  />
                  <Bar
                    dataKey="amount"
                    radius={[6, 6, 0, 0]}
                    isAnimationActive={!reducedMotion}
                    animationDuration={300}
                  >
                    {compensationData.map((entry) => (
                      <Cell key={entry.tier} fill={entry.fill} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : null}
          </div>
        )}
      </ChartCard>

      {/* Skills in demand */}
      <ChartCard
        title="Skills in demand"
        subtitle={
          skillsData.length > 0
            ? `Top ${skillsData.length} normalized skills across ${metrics.a} analyzed postings`
            : "No recurring skill mentions met threshold"
        }
        footer={
          <div className="space-y-2">
            {scope.required_skills.length > 0 && (
              <p className="text-[11.5px] leading-relaxed text-ink-2">
                Selection bias note: required skills (
                {scope.required_skills.join(", ")}) filtered every posting, so
                their counts reflect the search filter rather than open-market
                prevalence.
              </p>
            )}
            {skillsData.length > 0 && onSelectFact ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="me-1 text-ink-3">Evidence:</span>
                {skillsData.map((skill) => (
                  <button
                    key={skill.fact_id}
                    type="button"
                    onClick={() => onSelectFact(skill.fact_id, "support")}
                    className="inline-flex items-center gap-1 rounded-chip border border-line bg-inset px-2 py-0.5 text-[11.5px] font-medium text-ink-2 transition-colors duration-150 hover:border-line-strong hover:bg-hover hover:text-ink"
                  >
                    <span>{skill.name}</span>
                    {requiredSet.has(skill.name.toLowerCase()) && (
                      <span className="text-[10px] text-ink-3">(filter)</span>
                    )}
                    <ArrowUpRight aria-hidden className="size-3 text-ink-3" />
                  </button>
                ))}
              </div>
            ) : (
              <span>
                Calculated against {metrics.a} analyzed postings ({metrics.n}{" "}
                total collected).
              </span>
            )}
          </div>
        }
      >
        {skillsData.length === 0 ? (
          <UnavailableBox
            message={
              metrics.unavailable.skills ??
              "No recurring technical skills were identified in analyzed postings."
            }
          />
        ) : (
          <div className="h-[210px] w-full min-w-0">
            {hydrated ? (
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <BarChart
                  data={skillsData}
                  layout="vertical"
                  margin={{ top: 4, right: 16, left: 4, bottom: 4 }}
                  barSize={18}
                >
                  <CartesianGrid
                    horizontal={false}
                    stroke="var(--line)"
                    strokeDasharray="3 3"
                  />
                  <XAxis
                    type="number"
                    allowDecimals={false}
                    tickLine={false}
                    axisLine={false}
                    tick={{ fill: "var(--ink-3)", fontSize: 12 }}
                  />
                  <YAxis
                    type="category"
                    dataKey="name"
                    width={106}
                    tickLine={false}
                    axisLine={false}
                    tick={{ fill: "var(--ink)", fontSize: 12.5 }}
                  />
                  <Tooltip
                    cursor={{ fill: "var(--hover)", opacity: 0.6 }}
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const item = payload[0]?.payload as {
                        name: string;
                        count: number;
                        share: number;
                      };
                      return (
                        <TooltipBox
                          title={item.name}
                          rows={[
                            {
                              label: "Mentions",
                              value: `${item.count} of ${metrics.a} analyzed`,
                            },
                            {
                              label: "Share of analyzed",
                              value: `${item.share}%`,
                            },
                          ]}
                        />
                      );
                    }}
                  />
                  <Bar
                    dataKey="count"
                    fill="var(--chart-1)"
                    radius={[0, 4, 4, 0]}
                    isAnimationActive={!reducedMotion}
                    animationDuration={300}
                  />
                </BarChart>
              </ResponsiveContainer>
            ) : null}
          </div>
        )}
      </ChartCard>

      {/* Top hiring employers */}
      <ChartCard
        title="Active employers"
        subtitle={
          metrics.employers.length > 0
            ? `${metrics.distinct_employers} unique employers across ${metrics.n} postings`
            : "No named employer data in sample"
        }
        meta={
          metrics.j > 0 && (
            <span className="rounded-chip border border-line bg-inset px-2 py-0.5 text-[11.5px] font-medium text-ink-2 tabular-nums">
              {metrics.j} hiring in 7d
            </span>
          )
        }
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2 tabular-nums">
            <span>
              Largest 7d employer group:{" "}
              <strong className="font-medium text-ink">{metrics.l}</strong>{" "}
              {metrics.l === 1 ? "ad" : "ads"}
            </span>
            <div className="flex items-center gap-3">
              {metrics.missing_employers > 0 && (
                <span>{metrics.missing_employers} unnamed</span>
              )}
              {onSelectFact && metrics.j > 0 && (
                <button
                  type="button"
                  onClick={() => onSelectFact("advertisers", "support")}
                  className="inline-flex items-center gap-0.5 font-medium text-ink-2 hover:text-ink"
                >
                  <span>7d employers</span>
                  <ArrowUpRight aria-hidden className="size-3" />
                </button>
              )}
            </div>
          </div>
        }
      >
        {metrics.employers.length === 0 ? (
          <UnavailableBox
            message={
              metrics.unavailable.employers ??
              "No named employer concentration was found in this sample."
            }
          />
        ) : (
          <ul className="space-y-3 py-1">
            {metrics.employers.map((employer) => {
              const barPct = Math.max(
                8,
                Math.round((employer.count / maxEmployerCount) * 100),
              );
              const sharePct =
                metrics.n > 0
                  ? Math.round((employer.count / metrics.n) * 100)
                  : 0;
              return (
                <li key={employer.fact_id} className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-3 text-[13px]">
                    {onSelectFact ? (
                      <button
                        type="button"
                        onClick={() =>
                          onSelectFact(employer.fact_id, "support")
                        }
                        className="inline-flex min-w-0 items-center gap-1 truncate font-medium text-ink hover:text-accent-ink"
                      >
                        <span className="truncate">{employer.name}</span>
                        <ArrowUpRight
                          aria-hidden
                          className="size-3 shrink-0 text-ink-3"
                        />
                      </button>
                    ) : (
                      <span className="min-w-0 truncate font-medium text-ink">
                        {employer.name}
                      </span>
                    )}
                    <span className="shrink-0 text-xs text-ink-2 tabular-nums">
                      {employer.count} {employer.count === 1 ? "ad" : "ads"} ·{" "}
                      {sharePct}%
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-inset">
                    <div
                      className="h-full rounded-full bg-accent-500 transition-[width] duration-300 ease-out"
                      style={{ width: `${barPct}%` }}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </ChartCard>
    </section>
  );
}
