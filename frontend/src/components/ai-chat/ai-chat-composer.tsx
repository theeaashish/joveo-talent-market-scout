"use client";

import {
  memo,
  useCallback,
  useEffect,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import {
  ChevronDown,
  Folder,
  GitBranch,
  Infinity as InfinityIcon,
} from "lucide-react";

import { cn } from "@/lib/utils";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { AddMenu, type AddMenuProps } from "./add-menu";
import { ComposerActions } from "./composer-actions";
import { ContextMeter } from "./context-meter";
import { MenuRadioGroup } from "./menu-radio-group";
import {
  menuHeadingClassName,
  popoverSurfaceClassName,
} from "./popover-surface";
import { ProjectMenu, projectTriggerClassName } from "./project-menu";
import type { Model } from "./constants";
import type {
  ChatModelOption,
  ComposerAttachment,
  ComposerMode,
  ComposerStatus,
  ComposerSubmitData,
  DataAttributes,
  ProjectInfo,
} from "./types";
import { useComposerAutosize } from "@/hooks/ai-chat/use-composer-autosize";

export interface BranchInfo {
  id: string;
  name: string;
}

export type { ProjectInfo };

export interface AiChatComposerProps extends AddMenuProps {
  value: string;
  onChange: (value: string) => void;

  model: Model;
  effort: number;

  onModelChange?: (model: Model) => void;
  onEffortChange?: (effort: number) => void;

  models?: readonly ChatModelOption[];

  modelSelectorDisabled?: boolean;
  effortSelectorDisabled?: boolean;
  modeSelectorDisabled?: boolean;
  showModelMenu?: boolean;
  showAddMenu?: boolean;

  status?: ComposerStatus;

  mode?: ComposerMode;
  onModeChange?: (mode: ComposerMode) => void;

  attachments?: ComposerAttachment[];

  onSubmit: (data: ComposerSubmitData) => void;
  onCancel?: () => void;

  onVoiceClick?: () => void;

  branch?: BranchInfo;
  onBranchClick?: () => void;

  project?: ProjectInfo;
  projects?: readonly ProjectInfo[];
  onProjectChange?: (projectId: string) => void;
  projectPlaceholder?: string;
  projectSelectorDisabled?: boolean;
  onProjectClick?: () => void;
  projectControl?: ReactNode;

  contextUsage?: number;

  placeholder?: string;
  disabled?: boolean;
  className?: string;
  controlData?: {
    surface?: DataAttributes;
    submitButton?: DataAttributes;
  };
}

const MODES: readonly { value: ComposerMode; label: string }[] = [
  { value: "chat", label: "Chat" },
  { value: "plan", label: "Plan" },
  { value: "agent", label: "Agent" },
];

export const AiChatComposer = memo(function AiChatComposer({
  value,
  onChange,
  model,
  effort,
  onModelChange,
  onEffortChange,
  models,
  modelSelectorDisabled = false,
  effortSelectorDisabled = false,
  modeSelectorDisabled = false,
  showModelMenu = true,
  showAddMenu = true,
  status = "idle",
  mode = "chat",
  onModeChange,
  attachments,
  onSubmit,
  onCancel,
  onVoiceClick,
  branch,
  onBranchClick,
  project,
  projects,
  onProjectChange,
  projectPlaceholder,
  projectSelectorDisabled,
  onProjectClick,
  projectControl,
  contextUsage,
  sections,
  onFilesClick,
  onGoalClick,
  onPlanClick,
  onDocumentsClick,
  onSpreadsheetsClick,
  onPresentationsClick,
  onCodeClick,
  placeholder = "Ask me anything",
  disabled = false,
  className,
  controlData,
}: AiChatComposerProps) {
  const {
    isMultiline,
    containerRef,
    textareaRef,
    ghostRef,
    addMenuRef,
    actionsRef,
    ghostWidth,
  } = useComposerAutosize(value);

  const [modeMenuOpen, setModeMenuOpen] = useState(false);

  const isGenerating = status === "submitting" || status === "streaming";
  const isCancelling = status === "cancelling";
  const isBusy = isGenerating || isCancelling;
  const controlsDisabled = disabled || isBusy;

  const isModeDisabled = controlsDisabled || modeSelectorDisabled;

  useEffect(() => {
    if (isModeDisabled) setModeMenuOpen(false);
  }, [isModeDisabled]);

  const isModeMenuOpen = modeMenuOpen && !isModeDisabled;

  const hasUploadingAttachments =
    attachments?.some((a) => a.status === "uploading") ?? false;
  const hasFailedAttachments =
    attachments?.some((a) => a.status === "error") ?? false;
  const hasReadyAttachments =
    attachments?.some((a) => a.status === "ready") ?? false;

  const canSubmit =
    (value.trim().length > 0 || hasReadyAttachments) &&
    !controlsDisabled &&
    !hasUploadingAttachments &&
    !hasFailedAttachments;

  const isSendDisabled = isCancelling
    ? true
    : isGenerating
      ? false
      : !canSubmit;
  const currentModeLabel = MODES.find((m) => m.value === mode)?.label ?? "Chat";

  const addMenuProps: AddMenuProps = {
    disabled: controlsDisabled,
    sections,
    onFilesClick,
    onGoalClick,
    onPlanClick,
    onDocumentsClick,
    onSpreadsheetsClick,
    onPresentationsClick,
    onCodeClick,
  };

  const handleSubmit = useCallback(() => {
    if (isCancelling) return;

    if (isGenerating) {
      onCancel?.();
      return;
    }

    if (!canSubmit) return;

    onSubmit({
      text: value.trim(),
      model,
      effort,
      mode,
      attachments: attachments ?? [],
    });
  }, [
    isCancelling,
    isGenerating,
    canSubmit,
    value,
    model,
    effort,
    mode,
    attachments,
    onSubmit,
    onCancel,
  ]);

  const handleFormSubmit = (event: FormEvent) => {
    event.preventDefault();
    handleSubmit();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter") return;
    if (event.shiftKey || event.altKey) return;
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) {
      return;
    }

    event.preventDefault();
    handleSubmit();
  };

  const handleContainerMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    if (controlsDisabled) return;
    const target = event.target as HTMLElement | null;
    if (
      !target ||
      target.closest(
        "button, a, input, textarea, select, [role='button'], [role='slider'], [role='radio']",
      )
    ) {
      return;
    }
    event.preventDefault();
    textareaRef.current?.focus();
  };

  const hasProjectSelector = Boolean(projects?.length && onProjectChange);

  const hasFooterItems =
    Boolean(branch) ||
    Boolean(project) ||
    hasProjectSelector ||
    Boolean(projectControl) ||
    Boolean(onModeChange) ||
    typeof contextUsage === "number";

  return (
    <div className={cn("w-full", className)}>
      {/* Offscreen ghost: measures text against the pill-mode width so multiline
          detection never feeds back through the wider multiline layout. */}
      <div
        ref={ghostRef}
        aria-hidden="true"
        className="pointer-events-none fixed top-0 -left-2499.75 invisible select-none whitespace-pre-wrap wrap-break-word text-sm leading-snug"
        style={{ width: `${ghostWidth}px` }}
      />

      <form onSubmit={handleFormSubmit} aria-busy={isBusy} className="relative">
        {/* Single CSS Grid container: morphs cleanly between 1-row pill and 2-row
            card without unmounting AddMenu, textarea, or ComposerActions. */}
        <div
          {...controlData?.surface}
          ref={containerRef}
          onMouseDown={handleContainerMouseDown}
          className={cn(
            "relative grid items-center transition-[border-color,box-shadow,border-radius,padding] duration-150 ease-out",
            showAddMenu
              ? "grid-cols-[auto_minmax(0,1fr)_auto]"
              : "grid-cols-[minmax(0,1fr)_auto] ps-2.5",
            "border border-zinc-200/80 bg-white/95 dark:border-zinc-800 dark:bg-zinc-900/95",
            "shadow-[0_2px_8px_rgba(0,0,0,0.04),0_12px_24px_-8px_rgba(0,0,0,0.06)] dark:shadow-[0_4px_20px_rgba(0,0,0,0.4)]",
            "focus-within:border-zinc-200/80 dark:focus-within:border-zinc-800",
            isMultiline
              ? "gap-y-1 rounded-2xl p-2 sm:p-2.5"
              : "gap-x-1.5 rounded-[28px] p-1.5",
          )}
        >
          {showAddMenu && (
            <div
              ref={addMenuRef}
              className={cn(
                "shrink-0 justify-self-start",
                isMultiline
                  ? "col-start-1 row-start-2 pt-1"
                  : "col-start-1 row-start-1",
              )}
            >
              <AddMenu {...addMenuProps} />
            </div>
          )}

          <div
            className={cn(
              "min-w-0",
              isMultiline
                ? showAddMenu
                  ? "col-span-3 row-start-1 w-full px-2 pt-1 pb-1"
                  : "col-span-2 row-start-1 w-full px-1 pt-1 pb-1"
                : showAddMenu
                  ? "col-start-2 row-start-1 px-1"
                  : "col-start-1 row-start-1 px-1.5",
            )}
          >
            <textarea
              ref={textareaRef}
              value={value}
              onChange={(event) => onChange(event.target.value)}
              onKeyDown={handleKeyDown}
              placeholder={placeholder}
              aria-label="Message"
              rows={1}
              disabled={controlsDisabled}
              className={cn(
                "block w-full resize-none bg-transparent text-sm text-zinc-900 placeholder:text-zinc-400 outline-none focus:outline-none focus-visible:outline-none focus:ring-0 focus-visible:ring-0 scrollbar-none dark:text-zinc-100 dark:placeholder:text-zinc-500 [&::-webkit-scrollbar]:hidden",
                isMultiline
                  ? "leading-relaxed"
                  : "overflow-hidden py-1 leading-snug",
              )}
            />
          </div>

          <div
            ref={actionsRef}
            className={cn(
              "shrink-0 justify-self-end",
              isMultiline
                ? showAddMenu
                  ? "col-start-3 row-start-2 pt-1"
                  : "col-start-2 row-start-2 pt-1"
                : showAddMenu
                  ? "col-start-3 row-start-1"
                  : "col-start-2 row-start-1",
            )}
          >
            <ComposerActions
              model={model}
              effort={effort}
              onModelChange={onModelChange}
              onEffortChange={onEffortChange}
              disabled={controlsDisabled}
              showModelMenu={showModelMenu}
              modelSelectorDisabled={modelSelectorDisabled}
              effortSelectorDisabled={effortSelectorDisabled}
              isGenerating={isGenerating}
              isCancelling={isCancelling}
              sendDisabled={isSendDisabled}
              onCancel={onCancel}
              onVoiceClick={onVoiceClick}
              models={models}
              submitButtonData={controlData?.submitButton}
            />
          </div>
        </div>

        {/* Footer status row */}
        {hasFooterItems && (
          <div className="mt-2 flex items-center justify-between px-2 text-xs font-medium text-zinc-500 dark:text-zinc-400">
            <div className="flex min-w-0 items-center gap-4">
              {branch ? (
                <button
                  type="button"
                  onClick={onBranchClick}
                  disabled={disabled}
                  className="flex cursor-pointer items-center gap-1.5 rounded-md transition-colors hover:text-zinc-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/60 disabled:opacity-50 dark:hover:text-zinc-100"
                >
                  <GitBranch className="size-3.5 text-zinc-400" />
                  <span>{branch.name}</span>
                </button>
              ) : null}

              {projectControl ??
                (hasProjectSelector && projects && onProjectChange ? (
                  <ProjectMenu
                    project={project}
                    projects={projects}
                    onProjectChange={onProjectChange}
                    placeholder={projectPlaceholder}
                    disabled={projectSelectorDisabled ?? disabled}
                  />
                ) : project ? (
                  <button
                    type="button"
                    onClick={onProjectClick}
                    disabled={disabled}
                    className={projectTriggerClassName}
                  >
                    <Folder
                      className="size-3.5 shrink-0 text-zinc-400"
                      aria-hidden="true"
                    />
                    <span className="truncate">{project.name}</span>
                    <ChevronDown
                      className="size-3 shrink-0 text-zinc-400"
                      aria-hidden="true"
                    />
                  </button>
                ) : null)}
            </div>

            <div className="flex shrink-0 items-center gap-3">
              {!modeSelectorDisabled && onModeChange ? (
                <Popover
                  open={isModeMenuOpen}
                  onOpenChange={(next) =>
                    setModeMenuOpen(isModeDisabled ? false : next)
                  }
                >
                  <PopoverTrigger
                    render={
                      <button
                        type="button"
                        disabled={isModeDisabled}
                        className="flex cursor-pointer items-center gap-1.5 rounded-md transition-colors hover:text-zinc-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/60 disabled:opacity-50 dark:hover:text-zinc-100"
                      />
                    }
                  >
                    <InfinityIcon className="size-3.5 text-zinc-400" />
                    <span>{currentModeLabel}</span>
                    <ChevronDown
                      aria-hidden="true"
                      className={cn(
                        "size-3 text-zinc-400 transition-transform duration-200",
                        isModeMenuOpen && "rotate-180",
                      )}
                    />
                  </PopoverTrigger>

                  <PopoverContent
                    side="top"
                    align="end"
                    sideOffset={12}
                    className={cn(popoverSurfaceClassName, "w-48")}
                  >
                    <p className={cn(menuHeadingClassName, "pt-2")}>Mode</p>
                    <MenuRadioGroup
                      label="Mode"
                      options={MODES}
                      value={mode}
                      onChange={(next) => {
                        if (next !== mode) onModeChange(next);
                        setModeMenuOpen(false);
                      }}
                    />
                  </PopoverContent>
                </Popover>
              ) : (
                <div
                  title={
                    modeSelectorDisabled
                      ? "Mode selection is currently unavailable"
                      : undefined
                  }
                  className={cn(
                    "flex items-center gap-1.5 text-zinc-500 dark:text-zinc-400",
                    modeSelectorDisabled && "cursor-not-allowed opacity-50",
                  )}
                >
                  <InfinityIcon className="size-3.5 text-zinc-400" />
                  <span>{currentModeLabel}</span>
                  {modeSelectorDisabled && (
                    <span className="text-[10px] font-normal text-zinc-400">
                      (Unavailable)
                    </span>
                  )}
                </div>
              )}

              {typeof contextUsage === "number" ? (
                <ContextMeter value={contextUsage} />
              ) : null}
            </div>
          </div>
        )}
      </form>
    </div>
  );
});

AiChatComposer.displayName = "AiChatComposer";
