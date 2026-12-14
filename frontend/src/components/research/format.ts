import type { ResearchReport } from "@/modules/research/report-schema";

type Brief = Extract<ResearchReport, { kind: "brief" }>;

export interface TraceableFact {
  id: string;
  label: string;
  group:
    "Demand & recency" | "Compensation" | "Skills" | "Employers" | "Titles";
  countLabel?: string;
}

const KNOWN_FACT_META: Record<
  string,
  {
    label: string;
    group: TraceableFact["group"];
  }
> = {
  volume: {
    label: "Collected sample (all eligible)",
    group: "Demand & recency",
  },
  recent: { label: "Recent postings (last 7 days)", group: "Demand & recency" },
  fortnight: { label: "Last 14 days dated", group: "Demand & recency" },
  previous: { label: "8–14 days ago dated", group: "Demand & recency" },
  advertisers: { label: "Recent named employers (7d)", group: "Employers" },
  disclosure: { label: "Salary disclosed", group: "Compensation" },
  pay: { label: "Comparable annual pay", group: "Compensation" },
  analysis: { label: "Assessed for skills", group: "Skills" },
};

export function formatMoney(
  amount: string | number,
  currency: string | null,
  compact = false,
): string {
  const value = typeof amount === "string" ? Number(amount) : amount;
  if (!Number.isFinite(value)) return String(amount);
  const code = currency ?? "USD";

  if (compact && code === "INR") {
    const abs = Math.abs(value);
    if (abs >= 10_000_000) {
      return `₹${(value / 10_000_000).toFixed(1).replace(/\.0$/, "")}Cr`;
    }
    if (abs >= 100_000) {
      return `₹${(value / 100_000).toFixed(1).replace(/\.0$/, "")}L`;
    }
    if (abs >= 1_000) {
      return `₹${(value / 1_000).toFixed(0)}K`;
    }
  }

  try {
    const locale = code === "INR" ? "en-IN" : undefined;
    return new Intl.NumberFormat(locale, {
      style: currency ? "currency" : "decimal",
      ...(currency ? { currency } : {}),
      ...(compact
        ? { notation: "compact", maximumFractionDigits: 1 }
        : { maximumFractionDigits: 0 }),
    }).format(value);
  } catch {
    return currency
      ? `${currency} ${value.toLocaleString()}`
      : value.toLocaleString();
  }
}

export function formatSearchWindowDays(report: ResearchReport): number {
  const days = report.run_notes.attempts.map((attempt) => attempt.days);
  return days.length ? Math.max(...days) : 30;
}

export function formatDateTime(iso: string): string {
  const parsed = Date.parse(iso);
  if (Number.isNaN(parsed)) return iso;
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(parsed));
}

export function formatNewestAge(seconds: number | null): string | null {
  if (seconds === null || !Number.isFinite(seconds)) return null;
  if (seconds < 60) return "Just now";
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.round(seconds / 3600)}h ago`;
  const days = Math.round(seconds / 86_400);
  return `${days}d ago`;
}

export function formatWorkMode(mode: string): string {
  switch (mode) {
    case "remote":
      return "Remote";
    case "hybrid":
      return "Hybrid";
    case "on_site":
      return "On-site";
    case "any":
      return "Any work mode";
    default:
      return mode;
  }
}

export function formatExtractedWorkArrangement(
  span: string | null | undefined,
): string | null {
  const raw = span?.trim();
  if (!raw) return null;
  const normalized = raw
    .toLowerCase()
    .replaceAll("-", "_")
    .replace(/\s+/g, "_");
  switch (normalized) {
    case "remote":
      return "Remote";
    case "hybrid":
      return "Hybrid";
    case "on_site":
    case "onsite":
      return "On-site";
    default:
      return raw;
  }
}

export function formatStopReason(reason: string): string {
  switch (reason) {
    case "TARGET_MET":
      return "Sample target reached";
    case "ROUNDS_EXHAUSTED":
      return "Search windows exhausted";
    case "SCOPE_EXHAUSTED":
      return "No further matching pages";
    case "STALLED":
      return "Search stalled";
    case "BUDGET":
      return "Request budget reached";
    case "PROVIDER_ERROR":
      return "Provider error stopped search";
    case "MODEL_ERROR":
      return "Model error stopped search";
    default:
      return reason.replaceAll("_", " ").toLowerCase();
  }
}

export function parseAttributionLink(attribution: string): {
  label: string;
  href?: string;
} {
  const match = attribution.match(
    /^\s*\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)\s*$/,
  );
  if (match) {
    return { label: match[1], href: match[2] };
  }
  return { label: attribution };
}

export function buildReportFileSlug(report: ResearchReport): string {
  const raw = [report.run_notes.plan.role, report.run_notes.plan.location]
    .filter(Boolean)
    .join("-")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return raw || `research-${report.run_id.slice(0, 8)}`;
}

export function collectTraceableFacts(report: Brief): TraceableFact[] {
  const byId = new Map<string, TraceableFact>();

  const addFact = (fact: TraceableFact) => {
    if (!byId.has(fact.id)) {
      byId.set(fact.id, fact);
    }
  };

  for (const skill of report.metrics.skills) {
    addFact({
      id: skill.fact_id,
      label: skill.name,
      group: "Skills",
      countLabel: `${skill.count}/${report.metrics.a}`,
    });
  }

  for (const employer of report.metrics.employers) {
    addFact({
      id: employer.fact_id,
      label: employer.name,
      group: "Employers",
      countLabel: `${employer.count}/${report.metrics.n}`,
    });
  }

  for (const title of report.metrics.titles) {
    addFact({
      id: title.fact_id,
      label: title.name,
      group: "Titles",
      countLabel: `${title.count}/${report.metrics.n}`,
    });
  }

  const extraIds = [
    ...report.insights.map((item) => item.id),
    ...report.summary.flatMap((s) => s.fact_ids),
    ...report.recommendations.fact_ids,
    ...report.outlook.fact_ids,
  ];

  for (const id of extraIds) {
    if (byId.has(id)) continue;
    const known = KNOWN_FACT_META[id];
    if (known) {
      addFact({ id, label: known.label, group: known.group });
      continue;
    }
    const insight = report.insights.find((item) => item.id === id);
    if (insight) {
      addFact({
        id,
        label: id.replaceAll(".", " · "),
        group:
          insight.dimension === "compensation"
            ? "Compensation"
            : insight.dimension === "skills"
              ? "Skills"
              : "Demand & recency",
        countLabel: `${insight.support_count}/${insight.base_count}`,
      });
    }
  }

  return Array.from(byId.values());
}
