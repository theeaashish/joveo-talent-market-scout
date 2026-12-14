import { useState } from "react";
import { useReport } from "@/modules/research/hooks/use-outputs";
import { ResearchJobs } from "./research-jobs";
import { ResearchReport } from "./research-report";

export function ResearchResults({ id }: { id: string }) {
  const [view, setView] = useState<"Report" | "Evidence">("Report");
  const [factId, setFactId] = useState("");
  const [factSet, setFactSet] = useState<"support" | "base">("support");
  const { data, error, isPending, isExpired, refetch } = useReport(id);

  if (isExpired) {
    return (
      <div className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2">
        Research unavailable or expired.
      </div>
    );
  }

  const handleSelectFact = (
    nextFactId: string,
    nextSet: "support" | "base" = "support",
  ) => {
    setFactId(nextFactId);
    setFactSet(nextSet);
    setView("Evidence");
  };

  return (
    <div className="space-y-6">
      <div
        role="group"
        aria-label="Research results"
        className="flex items-center gap-6 border-b border-line"
      >
        {(["Report", "Evidence"] as const).map((label) => {
          const active = label === view;
          return (
            <button
              type="button"
              key={label}
              onClick={() => setView(label)}
              aria-pressed={active}
              className={`relative inline-flex items-center gap-1.5 pb-2.5 text-[13.5px] font-medium transition-colors duration-150 ${
                active ? "text-ink" : "text-ink-3 hover:text-ink-2"
              }`}
            >
              <span>{label}</span>
              {label === "Evidence" && data && (
                <span className="text-xs font-normal text-ink-3 tabular-nums">
                  {data.run_notes.n}
                </span>
              )}
              {active && (
                <span
                  aria-hidden
                  className="absolute inset-x-0 -bottom-px h-[1.5px] bg-ink"
                />
              )}
            </button>
          );
        })}
      </div>

      {view === "Report" ? (
        <ResearchReport
          id={id}
          report={data}
          reportLoading={isPending}
          reportError={error}
          onRetryReport={() => {
            void refetch();
          }}
          onSelectFact={handleSelectFact}
        />
      ) : (
        <ResearchJobs
          id={id}
          report={data}
          fact={factId}
          factSet={factSet}
          onFactChange={(nextFact) => {
            setFactId(nextFact);
            if (!nextFact) setFactSet("support");
          }}
          onFactSetChange={setFactSet}
        />
      )}
    </div>
  );
}
