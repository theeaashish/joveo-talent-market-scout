export function ResearchPrompt({ prompt }: { prompt: string }) {
  return (
    <p
      dir="auto"
      className="ms-auto w-fit max-w-[min(42rem,90%)] rounded-2xl border border-line bg-inset px-4 py-3 text-[14.5px] leading-6 whitespace-pre-wrap text-ink"
    >
      {prompt}
    </p>
  );
}
