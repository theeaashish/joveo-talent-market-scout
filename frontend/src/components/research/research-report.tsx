"use client";

import { useEffect, useState } from "react";
import { Check, Copy, Download, FileCode, Info } from "lucide-react";
import { Streamdown } from "streamdown";
import { useMarkdownReport } from "@/modules/research/hooks/use-outputs";
import type { ResearchReport as Report } from "@/modules/research/report-schema";
import { buildReportFileSlug } from "./format";
import { ReportCharts } from "./report-charts";
import { ReportFindings } from "./report-findings";
import { ReportHeader } from "./report-header";
import { ReportKpiGrid } from "./report-kpi-grid";
import { ReportRecommendations } from "./report-recommendations";
import { ReportSummaryOutlook } from "./report-summary-outlook";
import { ReportTransparency } from "./report-transparency";

function Markdown({ children }: { children: string }) {
  return (
    <Streamdown
      mode="static"
      className="space-y-4 text-[14.5px] leading-[1.65] text-ink [&_h1]:text-2xl [&_h1]:font-semibold [&_h1]:tracking-tight [&_h2]:mt-6 [&_h2]:text-lg [&_h2]:font-semibold [&_h2]:tracking-tight [&_h3]:text-sm [&_h3]:font-semibold [&_li]:ps-1 [&_table]:w-full [&_table]:border-collapse [&_table]:text-sm [&_td]:border-b [&_td]:border-line [&_td]:px-3 [&_td]:py-2 [&_th]:border-b [&_th]:border-line-strong [&_th]:px-3 [&_th]:py-2 [&_th]:text-start [&_th]:font-medium [&_th]:text-ink-2 [&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:ps-5"
    >
      {children}
    </Streamdown>
  );
}

function triggerDownload(filename: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ResearchReport({
  id,
  report,
  reportLoading = false,
  reportError,
  onRetryReport,
  onSelectFact,
}: {
  id: string;
  report?: Report;
  reportLoading?: boolean;
  reportError?: Error | null;
  onRetryReport?: () => void;
  onSelectFact?: (factId: string, set?: "support" | "base") => void;
}) {
  const [formatView, setFormatView] = useState<"Brief" | "Markdown">("Brief");
  const [copied, setCopied] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const markdownRequested =
    formatView === "Markdown" || (!report && !reportLoading);
  const markdownQuery = useMarkdownReport(id, markdownRequested);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  if (markdownQuery.isExpired) {
    return (
      <div className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2">
        Research unavailable or expired.
      </div>
    );
  }

  const resolveMarkdownText = async (): Promise<string | null> => {
    setActionError(null);
    if (markdownQuery.data) return markdownQuery.data;
    const result = await markdownQuery.refetch();
    if (result.data) return result.data;
    setActionError(
      result.error?.message ?? "Could not retrieve Markdown report.",
    );
    return null;
  };

  const handleCopyMarkdown = async () => {
    const md = await resolveMarkdownText();
    if (!md) return;
    try {
      await navigator.clipboard.writeText(md);
      setCopied(true);
    } catch {
      setActionError("Clipboard access was denied.");
    }
  };

  const handleDownloadMarkdown = async () => {
    const md = await resolveMarkdownText();
    if (!md) return;
    const slug = report
      ? buildReportFileSlug(report)
      : `research-${id.slice(0, 8)}`;
    triggerDownload(`${slug}.md`, md, "text/markdown;charset=utf-8");
  };

  const handleDownloadJson = () => {
    if (!report) return;
    const slug = buildReportFileSlug(report);
    triggerDownload(
      `${slug}.json`,
      JSON.stringify(report, null, 2),
      "application/json;charset=utf-8",
    );
  };

  // Fallback for direct Markdown rendering when structured JSON report is absent.
  if (!report) {
    if (markdownQuery.error?.status === 404) {
      return (
        <div className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2">
          Research unavailable or expired.
        </div>
      );
    }
    if (reportError && !markdownQuery.data) {
      return (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-red/30 bg-red/5 p-4 text-sm text-ink"
        >
          <span>{reportError.message}</span>
          {onRetryReport && (
            <button
              type="button"
              className="font-medium text-accent-ink underline underline-offset-4"
              onClick={onRetryReport}
            >
              Try again
            </button>
          )}
        </div>
      );
    }
    if (!markdownQuery.data && markdownQuery.error) {
      return (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-red/30 bg-red/5 p-4 text-sm text-ink"
        >
          <span>{markdownQuery.error.message}</span>
          <button
            type="button"
            className="font-medium text-accent-ink underline underline-offset-4"
            onClick={() => markdownQuery.refetch()}
          >
            Try again
          </button>
        </div>
      );
    }
    if (!markdownQuery.data) {
      return (
        <div role="status" className="space-y-4">
          <p className="text-sm text-ink-2">Loading report…</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {Array.from({ length: 4 }).map((_, index) => (
              <div
                key={index}
                className="h-24 rounded-card border border-line bg-surface/60"
              />
            ))}
          </div>
        </div>
      );
    }
    return (
      <article
        dir="auto"
        className="rounded-card border border-line bg-surface p-5 wrap-anywhere text-ink sm:p-6"
      >
        <Markdown>{markdownQuery.data}</Markdown>
      </article>
    );
  }

  return (
    <div className="space-y-5">
      {/* Format toggle & export toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Report format"
          className="inline-flex items-center gap-1 rounded-control border border-line bg-inset p-0.5 text-xs"
        >
          {(["Brief", "Markdown"] as const).map((mode) => {
            const active = formatView === mode;
            return (
              <button
                key={mode}
                type="button"
                aria-pressed={active}
                onClick={() => setFormatView(mode)}
                className={`rounded-[6px] px-2.5 py-1 font-medium transition-colors duration-150 ${
                  active
                    ? "bg-surface text-ink shadow-xs"
                    : "text-ink-2 hover:text-ink"
                }`}
              >
                {mode}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <button
            type="button"
            onClick={handleCopyMarkdown}
            disabled={markdownQuery.isFetching}
            className="inline-flex items-center gap-1.5 rounded-control border border-line bg-surface px-2.5 py-1.5 font-medium text-ink-2 transition-colors hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            {copied ? (
              <Check aria-hidden className="size-3.5 text-green" />
            ) : (
              <Copy aria-hidden className="size-3.5" />
            )}
            <span>{copied ? "Copied" : "Copy report"}</span>
          </button>

          <button
            type="button"
            onClick={handleDownloadMarkdown}
            disabled={markdownQuery.isFetching}
            className="inline-flex items-center gap-1.5 rounded-control border border-line bg-surface px-2.5 py-1.5 font-medium text-ink-2 transition-colors hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            <Download aria-hidden className="size-3.5" />
            <span>Download .md</span>
          </button>

          <button
            type="button"
            onClick={handleDownloadJson}
            className="inline-flex items-center gap-1.5 rounded-control border border-line bg-surface px-2.5 py-1.5 font-medium text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
          >
            <FileCode aria-hidden className="size-3.5" />
            <span>Download .json</span>
          </button>
        </div>
      </div>

      {actionError && (
        <p role="alert" className="text-xs text-red">
          {actionError}
        </p>
      )}

      {reportError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-control border border-line bg-inset/60 px-3.5 py-2 text-xs text-ink-2"
        >
          <span>
            Could not refresh report ({reportError.message}). Showing cached
            brief.
          </span>
          {onRetryReport && (
            <button
              type="button"
              onClick={onRetryReport}
              className="font-medium text-accent-ink underline underline-offset-4"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {formatView === "Markdown" ? (
        markdownQuery.error && !markdownQuery.data ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-red/30 bg-red/5 p-4 text-sm text-ink"
          >
            <span>
              Could not load Markdown view ({markdownQuery.error.message}). The
              structured brief remains available.
            </span>
            <button
              type="button"
              className="font-medium text-accent-ink underline underline-offset-4"
              onClick={() => markdownQuery.refetch()}
            >
              Try again
            </button>
          </div>
        ) : !markdownQuery.data ? (
          <p role="status" className="text-sm text-ink-2">
            Loading Markdown report…
          </p>
        ) : (
          <article
            dir="auto"
            className="rounded-card border border-line bg-surface p-5 wrap-anywhere text-ink sm:p-6"
          >
            <Markdown>{markdownQuery.data}</Markdown>
          </article>
        )
      ) : report.kind === "no_evidence" ? (
        <article dir="auto" className="space-y-6 wrap-anywhere text-ink">
          <ReportHeader report={report} />
          <section className="space-y-3 rounded-card border border-line bg-surface p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-ink">
              <Info aria-hidden className="size-4 text-ink-3" />
              <h2>No matching evidence found</h2>
            </div>
            <p className="max-w-[65ch] text-[14px] leading-relaxed text-ink-2">
              {report.reason}
            </p>
            <div className="rounded-control border border-line bg-inset/60 px-3.5 py-2.5 text-[13.5px] text-ink">
              <span className="font-medium">Suggested next search: </span>
              {report.next_search}
            </div>
          </section>
          <ReportTransparency report={report} />
        </article>
      ) : (
        <article dir="auto" className="space-y-6 wrap-anywhere text-ink">
          <ReportHeader report={report} />
          <ReportKpiGrid report={report} onSelectFact={onSelectFact} />
          <ReportSummaryOutlook report={report} onSelectFact={onSelectFact} />
          <ReportCharts report={report} onSelectFact={onSelectFact} />
          <ReportRecommendations report={report} onSelectFact={onSelectFact} />
          <ReportFindings report={report} onSelectFact={onSelectFact} />
          <ReportTransparency report={report} />
        </article>
      )}
    </div>
  );
}
