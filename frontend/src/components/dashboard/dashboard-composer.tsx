import { ResearchComposer } from "@/components/research/research-composer";

export function DashboardComposer() {
  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-12 sm:px-6">
      <div className="flex w-full max-w-2xl flex-col items-center gap-6">
        <h2 className="text-center text-2xl font-medium tracking-[-0.02em] text-ink">
          What role are you hiring for?
        </h2>

        <ResearchComposer />
      </div>
    </div>
  );
}
