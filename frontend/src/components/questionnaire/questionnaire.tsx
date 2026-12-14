"use client";

import { useRef, useState } from "react";
import { IconCheckmark1Small } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconCheckmark1Small";
import { IconCrossSmall } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconCrossSmall";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type {
  Clarification,
  ClarificationResponse,
} from "@/modules/research/schemas";

export interface QuestionnaireOption {
  value: string;
  label: string;
  description?: string;
}

export interface QuestionnaireQuestion {
  id: string;
  prompt: string;
  options: QuestionnaireOption[];
  multiple?: boolean;
  allowOther?: boolean;
  otherPlaceholder?: string;
  required?: boolean;
}

export type QuestionnaireAnswer =
  string | string[] | { option: string; text: string };

export interface QuestionnaireProps {
  questions: QuestionnaireQuestion[];
  onSubmit: (answers: Record<string, QuestionnaireAnswer>) => void;
  onDismiss?: () => void;
  submitLabel?: string;
  isSubmitting?: boolean;
  error?: string | null;
  className?: string;
}

const OTHER_VALUE = "Other";

type DraftAnswer = {
  selected: string[];
  otherSelected: boolean;
  otherText: string;
};

function isAnswerComplete(
  question: QuestionnaireQuestion,
  draft: DraftAnswer | undefined,
): boolean {
  if (question.required === false) return true;
  if (!draft) return false;
  if (draft.otherSelected) {
    return draft.otherText.trim().length > 0;
  }
  return draft.selected.length > 0;
}

function serializeAnswers(
  questions: QuestionnaireQuestion[],
  drafts: Record<string, DraftAnswer>,
): Record<string, QuestionnaireAnswer> {
  const result: Record<string, QuestionnaireAnswer> = {};
  for (const question of questions) {
    const draft = drafts[question.id];
    if (!draft) continue;

    if (question.multiple) {
      const items = [...draft.selected];
      if (draft.otherSelected && draft.otherText.trim()) {
        items.push(draft.otherText.trim());
      }
      result[question.id] = items;
    } else if (draft.otherSelected) {
      result[question.id] = {
        option: OTHER_VALUE,
        text: draft.otherText.trim(),
      };
    } else if (draft.selected[0] !== undefined) {
      result[question.id] = draft.selected[0];
    }
  }
  return result;
}

/** Map a backend Clarification pause into QuestionnaireQuestion items. */
export function clarificationToQuestions(
  pause: Clarification,
): QuestionnaireQuestion[] {
  return pause.questions.map((q) => {
    const hasExplicitOther = q.options.some(
      (opt) => opt.toLowerCase() === "other",
    );
    const standardOptions = q.options
      .filter((opt) => opt.toLowerCase() !== "other")
      .map((opt) => ({ value: opt, label: opt }));

    return {
      id: q.id,
      prompt: q.text,
      options: standardOptions,
      allowOther: hasExplicitOther || true,
      otherPlaceholder: "Enter your custom answer here",
      required: true,
    };
  });
}

/** Convert Questionnaire answers into a backend ClarificationResponse payload. */
export function toClarificationResponse(
  pause: Clarification,
  answers: Record<string, QuestionnaireAnswer>,
): ClarificationResponse {
  const formatted: ClarificationResponse["answers"] = {};

  for (const q of pause.questions) {
    const raw = answers[q.id];
    const supportsStructuredOther = q.options.some(
      (opt) => opt === OTHER_VALUE,
    );

    if (
      raw &&
      typeof raw === "object" &&
      !Array.isArray(raw) &&
      raw.option === OTHER_VALUE
    ) {
      formatted[q.id] = supportsStructuredOther
        ? { option: OTHER_VALUE, text: raw.text }
        : raw.text;
    } else if (typeof raw === "string") {
      formatted[q.id] = raw;
    } else if (Array.isArray(raw) && raw.length > 0) {
      formatted[q.id] = raw.join(", ");
    }
  }

  return {
    kind: "clarification",
    pause_id: pause.pause_id,
    answers: formatted,
  };
}

function SelectionMark({
  checked,
  multiple,
}: {
  checked: boolean;
  multiple?: boolean;
}) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "flex size-[18px] shrink-0 items-center justify-center border transition-colors duration-150",
        multiple ? "rounded-[5px]" : "rounded-[5px]",
        checked
          ? "border-accent-600 bg-accent-600 text-white"
          : "border-line-strong bg-surface text-transparent",
      )}
    >
      <IconCheckmark1Small size={14} />
    </span>
  );
}

export function Questionnaire({
  questions,
  onSubmit,
  onDismiss,
  submitLabel = "Submit",
  isSubmitting = false,
  error = null,
  className,
}: QuestionnaireProps) {
  const [step, setStep] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, DraftAnswer>>({});
  const [validationError, setValidationError] = useState<string | null>(null);
  const otherInputRef = useRef<HTMLInputElement>(null);

  if (questions.length === 0) return null;

  const safeStep = Math.min(step, questions.length - 1);
  const current = questions[safeStep];
  const currentDraft: DraftAnswer = drafts[current.id] ?? {
    selected: [],
    otherSelected: false,
    otherText: "",
  };

  const showOther = current.allowOther !== false;
  const isLastStep = safeStep === questions.length - 1;
  const canProceed = isAnswerComplete(current, currentDraft);
  const useCompactGrid =
    current.options.length >= 2 &&
    current.options.every((opt) => !opt.description && opt.label.length <= 32);

  const updateDraft = (updater: (prev: DraftAnswer) => DraftAnswer) => {
    setValidationError(null);
    setDrafts((prev) => ({
      ...prev,
      [current.id]: updater(
        prev[current.id] ?? {
          selected: [],
          otherSelected: false,
          otherText: "",
        },
      ),
    }));
  };

  const toggleOption = (value: string) => {
    if (isSubmitting) return;
    if (current.multiple) {
      updateDraft((prev) => {
        const exists = prev.selected.includes(value);
        return {
          ...prev,
          selected: exists
            ? prev.selected.filter((item) => item !== value)
            : [...prev.selected, value],
        };
      });
    } else {
      updateDraft((prev) => ({
        ...prev,
        selected: [value],
        otherSelected: false,
      }));
    }
  };

  const selectOther = () => {
    if (isSubmitting) return;
    if (current.multiple) {
      const willSelect = !currentDraft.otherSelected;
      updateDraft((prev) => ({
        ...prev,
        otherSelected: willSelect,
      }));
      if (willSelect) {
        queueMicrotask(() => otherInputRef.current?.focus());
      }
    } else {
      updateDraft((prev) => ({
        ...prev,
        selected: [],
        otherSelected: true,
      }));
      queueMicrotask(() => otherInputRef.current?.focus());
    }
  };

  const handleNextOrSubmit = () => {
    if (isSubmitting) return;
    if (!canProceed) {
      setValidationError(
        currentDraft.otherSelected
          ? "Please enter your custom answer before continuing."
          : "Please select an option to continue.",
      );
      return;
    }

    if (!isLastStep) {
      setValidationError(null);
      setStep((s) => Math.min(questions.length - 1, s + 1));
      return;
    }

    onSubmit(serializeAnswers(questions, drafts));
  };

  const displayError = validationError ?? error;

  return (
    <section
      aria-label="Clarification questionnaire"
      className={cn(
        "shell-scroll max-h-[52dvh] w-full overflow-y-auto overscroll-contain rounded-[20px] border border-zinc-200/80 bg-white/95 p-3.5 shadow-[0_2px_8px_rgba(0,0,0,0.04),0_12px_24px_-8px_rgba(0,0,0,0.06)] dark:border-zinc-800 dark:bg-zinc-900/95 dark:shadow-[0_4px_20px_rgba(0,0,0,0.4)]",
        className,
      )}
    >
      {/* Question header */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-baseline gap-2">
          <h2 className="min-w-0 text-[13.5px] leading-[1.35] font-medium text-balance text-ink">
            {current.prompt}
          </h2>
          {questions.length > 1 && (
            <span className="shrink-0 text-[11.5px] font-medium text-ink-3 tabular-nums">
              {safeStep + 1}/{questions.length}
            </span>
          )}
        </div>
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            disabled={isSubmitting}
            aria-label="Dismiss questionnaire"
            className="flex size-6 shrink-0 items-center justify-center rounded-full bg-hover-2 text-ink-2 transition-colors hover:bg-line-strong hover:text-ink disabled:opacity-50"
          >
            <IconCrossSmall size={14} />
          </button>
        )}
      </div>

      {/* Options list */}
      <div
        role={current.multiple ? "group" : "radiogroup"}
        aria-label={current.prompt}
        className={cn(
          "mt-2.5 grid gap-1.5",
          useCompactGrid ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-1",
        )}
      >
        {current.options.map((option) => {
          const checked = currentDraft.selected.includes(option.value);
          return (
            <button
              key={option.value}
              type="button"
              role={current.multiple ? "checkbox" : "radio"}
              aria-checked={checked}
              disabled={isSubmitting}
              onClick={() => toggleOption(option.value)}
              className={cn(
                "flex w-full items-center justify-between gap-2.5 rounded-[10px] border px-3 py-2 text-start transition-colors duration-150 disabled:pointer-events-none disabled:opacity-60",
                checked
                  ? "border-accent-500 bg-accent-tint/60"
                  : "border-line bg-surface hover:border-line-strong hover:bg-hover",
              )}
            >
              <div className="min-w-0 flex-1">
                <p className="text-[13px] leading-[1.35] font-medium text-ink">
                  {option.label}
                </p>
                {option.description && (
                  <p className="mt-0.5 text-[12px] leading-[1.35] text-ink-2">
                    {option.description}
                  </p>
                )}
              </div>
              <SelectionMark checked={checked} multiple={current.multiple} />
            </button>
          );
        })}

        {showOther && (
          <div
            onClick={() => {
              if (!currentDraft.otherSelected) selectOther();
            }}
            className={cn(
              "rounded-[10px] border px-3 py-2 transition-colors duration-150",
              useCompactGrid && "sm:col-span-2",
              currentDraft.otherSelected
                ? "border-accent-500 bg-accent-tint/60"
                : "cursor-pointer border-line bg-surface hover:border-line-strong hover:bg-hover",
            )}
          >
            <div className="flex items-center justify-between gap-2.5">
              <button
                type="button"
                role={current.multiple ? "checkbox" : "radio"}
                aria-checked={currentDraft.otherSelected}
                disabled={isSubmitting}
                onClick={(event) => {
                  event.stopPropagation();
                  selectOther();
                }}
                className="flex min-w-0 flex-1 items-baseline gap-2 text-start focus-visible:outline-none"
              >
                <span className="shrink-0 text-[13px] leading-[1.35] font-medium text-ink">
                  Other
                </span>
                {!currentDraft.otherSelected && (
                  <span className="min-w-0 truncate text-[12px] leading-[1.35] text-ink-3">
                    {current.otherPlaceholder ??
                      "Enter your custom answer here"}
                  </span>
                )}
              </button>
              <button
                type="button"
                aria-label="Select custom answer"
                disabled={isSubmitting}
                onClick={(event) => {
                  event.stopPropagation();
                  selectOther();
                }}
                className="shrink-0"
              >
                <SelectionMark
                  checked={currentDraft.otherSelected}
                  multiple={current.multiple}
                />
              </button>
            </div>

            {currentDraft.otherSelected && (
              <input
                ref={otherInputRef}
                type="text"
                value={currentDraft.otherText}
                disabled={isSubmitting}
                onChange={(event) => {
                  const nextText = event.target.value;
                  updateDraft((prev) => ({
                    ...prev,
                    otherText: nextText,
                  }));
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    handleNextOrSubmit();
                  }
                }}
                placeholder={
                  current.otherPlaceholder ?? "Enter your custom answer here"
                }
                aria-label="Custom answer"
                className="mt-1.5 w-full bg-transparent text-[16px] leading-[1.4] text-ink outline-none placeholder:text-ink-3 md:text-[13px]"
              />
            )}
          </div>
        )}
      </div>

      {displayError && (
        <p role="alert" className="mt-2 text-[12px] text-destructive">
          {displayError}
        </p>
      )}

      {/* Footer: step indicators + Previous / Next controls */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-line/70 pt-2.5">
        <div
          className="flex flex-wrap items-center gap-1"
          aria-label="Question steps"
        >
          {questions.map((q, index) => {
            const active = index === safeStep;
            return (
              <button
                key={q.id}
                type="button"
                disabled={isSubmitting}
                aria-current={active ? "step" : undefined}
                onClick={() => {
                  setValidationError(null);
                  setStep(index);
                }}
                className={cn(
                  "rounded-full px-2.5 py-0.5 text-[11.5px] font-medium tabular-nums transition-colors duration-150",
                  active
                    ? "bg-accent-50 text-accent-600 dark:bg-accent-500/15 dark:text-accent-400"
                    : "text-ink-2 hover:bg-hover hover:text-ink",
                )}
              >
                Step {index + 1}
              </button>
            );
          })}
        </div>

        <div className="ms-auto flex items-center gap-1.5">
          {questions.length > 1 && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={safeStep === 0 || isSubmitting}
              onClick={() => {
                setValidationError(null);
                setStep((s) => Math.max(0, s - 1));
              }}
            >
              Previous
            </Button>
          )}
          <Button
            type="button"
            variant="default"
            size="sm"
            disabled={isSubmitting}
            onClick={handleNextOrSubmit}
          >
            {isSubmitting ? "Submitting…" : isLastStep ? submitLabel : "Next"}
          </Button>
        </div>
      </div>
    </section>
  );
}
