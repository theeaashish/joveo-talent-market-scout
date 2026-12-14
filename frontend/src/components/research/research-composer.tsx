"use client";

import { useState, useTransition } from "react";
import {
  Briefcase,
  Calendar,
  DollarSign,
  Globe,
  SlidersHorizontal,
} from "lucide-react";
import {
  AiChatComposer,
  DEFAULT_EFFORT,
  type AddMenuSection,
  type ComposerSubmitData,
} from "@/components/ai-chat";
import { ResearchPrompt } from "./research-prompt";
import { ApiError } from "@/lib/api/errors";
import { useCreateResearch } from "@/modules/research/hooks/use-create-research";

function appendClause(current: string, clause: string): string {
  const trimmed = current.trim();
  if (!trimmed) return clause;
  if (trimmed.toLowerCase().includes(clause.toLowerCase())) return trimmed;
  const separator = /[.!?]$/.test(trimmed) ? " " : ", ";
  return `${trimmed}${separator}${clause}`;
}

export function ResearchComposer({ docked = false }: { docked?: boolean }) {
  const [navigating, startNavigation] = useTransition();
  const [value, setValue] = useState("");
  const {
    submit,
    reset,
    isPending,
    isError,
    error,
    requiresReset,
    canRetry,
    retry,
  } = useCreateResearch(startNavigation);

  const locked = canRetry || requiresReset;
  const retryAfter =
    error instanceof ApiError ? error.headers?.get("Retry-After") : null;

  const handleSubmit = ({ text }: ComposerSubmitData) => {
    if (!text || locked) return;
    submit({ request_text: text.replace(/\s+/g, " ") });
  };

  const handleStartFresh = () => {
    reset();
  };

  if (isPending || navigating) {
    return (
      <div className="absolute inset-0 z-10 overflow-y-auto bg-canvas">
        <div className="mx-auto max-w-5xl space-y-6 px-4 py-6 wrap-anywhere sm:px-6 sm:pt-8">
          <ResearchPrompt prompt={value.trim().replace(/\s+/g, " ")} />
          <p
            role="status"
            className="flex items-center gap-2 text-sm text-ink-2"
          >
            <span
              aria-hidden
              className="size-2 rounded-full bg-accent-ink motion-safe:animate-pulse"
            />
            Starting research…
          </p>
        </div>
      </div>
    );
  }

  const addMenuSections: readonly AddMenuSection[] = [
    {
      heading: "Sample briefs",
      items: [
        {
          id: "template-city",
          icon: <Briefcase className="size-4 shrink-0" />,
          title: "Role & city brief",
          desc: "Senior Backend Engineers in Bengaluru (INR)",
          onClick: () =>
            setValue(
              "Senior Backend Engineers in Bengaluru, India in INR over the last 30 days",
            ),
        },
        {
          id: "template-remote",
          icon: <Globe className="size-4 shrink-0" />,
          title: "Remote hiring benchmark",
          desc: "Product Designers · Remote US · USD",
          onClick: () =>
            setValue(
              "Product Designers, remote in the US, salary ranges in USD over the last 30 days",
            ),
        },
      ],
    },
    {
      heading: "Add scope detail",
      items: [
        {
          id: "helper-pay",
          icon: <DollarSign className="size-4 shrink-0" />,
          title: "Salary & top employers focus",
          desc: "Include median compensation and employer mix",
          onClick: () =>
            setValue((prev) =>
              appendClause(
                prev,
                "include salary ranges, top employers, and core skills",
              ),
            ),
        },
        {
          id: "helper-window",
          icon: <Calendar className="size-4 shrink-0" />,
          title: "Last 30 days window",
          desc: "Limit initial scan to recent postings",
          onClick: () =>
            setValue((prev) => appendClause(prev, "over the last 30 days")),
        },
        {
          id: "helper-all-seniority",
          icon: <SlidersHorizontal className="size-4 shrink-0" />,
          title: "All seniority levels",
          desc: "Avoid narrowing to a single level",
          onClick: () =>
            setValue((prev) =>
              appendClause(prev, "across all seniority levels"),
            ),
        },
      ],
    },
  ];

  return (
    <div className="w-full space-y-2">
      <AiChatComposer
        value={value}
        onChange={setValue}
        disabled={locked}
        model="gemini-3.5-flash-lite"
        effort={DEFAULT_EFFORT}
        showModelMenu={false}
        sections={addMenuSections}
        status={isError ? "error" : "idle"}
        placeholder={
          docked
            ? "New search…"
            : "Describe the role, location, seniority, or currency…"
        }
        onSubmit={handleSubmit}
      />

      {requiresReset && !isError && (
        <div
          role="status"
          className="flex items-center justify-center gap-2 text-xs text-ink-2"
        >
          <span>Request submitted.</span>
          <button
            type="button"
            className="font-medium text-accent-ink underline underline-offset-4"
            onClick={handleStartFresh}
          >
            New request
          </button>
        </div>
      )}

      {isError && error && (
        <p role="alert" className="text-center text-xs text-destructive">
          {canRetry ? "Submission unconfirmed. " : `${error.message} `}
          {retryAfter ? `Wait ${retryAfter}s before retrying. ` : null}
          {canRetry && (
            <>
              <button
                type="button"
                className="font-medium underline underline-offset-4"
                onClick={retry}
              >
                Retry request
              </button>
              {" · "}
            </>
          )}
          <button
            type="button"
            className="font-medium underline underline-offset-4"
            onClick={handleStartFresh}
          >
            New request
          </button>
        </p>
      )}
    </div>
  );
}
