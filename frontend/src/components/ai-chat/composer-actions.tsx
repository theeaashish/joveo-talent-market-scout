import { ArrowUp, Loader2, Mic, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ModelMenu } from "./model-menu";
import type { Model } from "./constants";
import type { ChatModelOption, DataAttributes } from "./types";

interface ComposerActionsProps {
  model: Model;
  effort: number;
  onModelChange?: (model: Model) => void;
  onEffortChange?: (effort: number) => void;
  disabled: boolean;
  showModelMenu?: boolean;
  modelSelectorDisabled?: boolean;
  effortSelectorDisabled?: boolean;
  isGenerating: boolean;
  isCancelling: boolean;
  sendDisabled: boolean;
  onCancel?: () => void;
  onVoiceClick?: () => void;
  models?: readonly ChatModelOption[];
  submitButtonData?: DataAttributes;
}

export function ComposerActions({
  model,
  effort,
  onModelChange,
  onEffortChange,
  disabled,
  showModelMenu = true,
  modelSelectorDisabled = false,
  effortSelectorDisabled = false,
  isGenerating,
  isCancelling,
  sendDisabled,
  onCancel,
  onVoiceClick,
  models,
  submitButtonData,
}: ComposerActionsProps) {
  const isBusy = isGenerating || isCancelling;
  const canStop = isGenerating && Boolean(onCancel);

  return (
    <div className="flex shrink-0 items-center gap-1.5">
      {showModelMenu && (
        <ModelMenu
          model={model}
          effort={effort}
          onModelChange={onModelChange}
          onEffortChange={onEffortChange}
          disabled={disabled}
          modelSelectorDisabled={modelSelectorDisabled}
          effortSelectorDisabled={effortSelectorDisabled}
          models={models}
        />
      )}

      {onVoiceClick && (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          disabled={disabled || isBusy}
          onClick={onVoiceClick}
          aria-label="Voice input"
          className="size-8 rounded-full text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          <Mic className="size-4" />
        </Button>
      )}

      <Button
        {...submitButtonData}
        variant="default"
        size="icon"
        type={isBusy ? "button" : "submit"}
        disabled={
          isCancelling ||
          (isGenerating && !canStop) ||
          (!isGenerating && sendDisabled)
        }
        onClick={canStop ? onCancel : undefined}
        aria-label={
          isCancelling
            ? "Stopping generation"
            : canStop
              ? "Stop generation"
              : isGenerating
                ? "Submitting request"
                : "Send message"
        }
        className="size-8 rounded-full"
      >
        {isCancelling || (isGenerating && !canStop) ? (
          <Loader2 className="size-3.5 animate-spin" />
        ) : canStop ? (
          <Square className="size-3 fill-current" />
        ) : (
          <ArrowUp className="size-4" strokeWidth={2.2} />
        )}
      </Button>
    </div>
  );
}
