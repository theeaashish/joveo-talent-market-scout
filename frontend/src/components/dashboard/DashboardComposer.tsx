"use client";

import { useState } from "react";
import {
  AiChatComposer,
  DEFAULT_EFFORT,
  type ChatModelOption,
  type ComposerSubmitData,
} from "@/components/ai-chat";
import { useCreateResearch } from "@/modules/research/hooks/use-create-research";

const RESEARCH_MODELS: readonly ChatModelOption[] = [
  {
    id: "gemini-3.5-flash-lite",
    label: "Gemini 3.5 Flash-Lite",
    shortLabel: "Flash-Lite",
    description: "Primary market scout model",
  },
  {
    id: "gemini-3.1-flash-lite",
    label: "Gemini 3.1 Flash-Lite",
    shortLabel: "3.1 Flash-Lite",
    description: "Fallback synthesis model",
  },
];

export function DashboardComposer() {
  const [value, setValue] = useState("");
  const [model, setModel] = useState(RESEARCH_MODELS[0].id);
  const [effort, setEffort] = useState(DEFAULT_EFFORT);
  const { submit, reset, isPending, isError, error, requiresReset } =
    useCreateResearch();

  const handleSubmit = ({ text }: ComposerSubmitData) => {
    if (!text) return;
    if (requiresReset) reset();
    submit({ request_text: text });
  };

  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-12 sm:px-6">
      <div className="flex w-full max-w-2xl flex-col items-center gap-6">
        <h2 className="text-center text-2xl font-medium tracking-[-0.02em] text-ink">
          What role are you hiring for?
        </h2>

        <AiChatComposer
          value={value}
          onChange={setValue}
          model={model}
          onModelChange={setModel}
          models={RESEARCH_MODELS}
          effort={effort}
          onEffortChange={setEffort}
          status={isPending ? "submitting" : isError ? "error" : "idle"}
          placeholder="Describe the role, location, seniority, or currency…"
          onSubmit={handleSubmit}
          onCancel={reset}
        />

        {isError && error && (
          <p role="alert" className="text-center text-xs text-destructive">
            {error.message}
          </p>
        )}
      </div>
    </div>
  );
}
