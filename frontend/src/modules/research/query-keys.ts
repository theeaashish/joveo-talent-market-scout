import type { EvidenceFilters } from "./evidence-schema";

export const researchKeys = {
  all: ["research"] as const,
  runs: ["research", "runs"] as const,
  run: (id: string) => [...researchKeys.runs, id.toLowerCase()] as const,
  outputs: (id: string) =>
    [...researchKeys.all, "outputs", id.toLowerCase()] as const,
  report: (id: string, format: "json" | "markdown") =>
    [...researchKeys.outputs(id), "result", format] as const,
  evidence: (id: string, filters: EvidenceFilters) =>
    [...researchKeys.outputs(id), "evidence", filters] as const,
  submission: (scope: string) =>
    [...researchKeys.all, "submission", scope] as const,
};
