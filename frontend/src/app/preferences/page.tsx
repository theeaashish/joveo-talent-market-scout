"use client";

import { useState, type FormEvent } from "react";
import { Check, Coins, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { preferenceUpdateSchema } from "@/modules/preferences/api";
import {
  useClearPreferences,
  usePreferences,
  useUpdatePreferences,
} from "@/modules/preferences/hooks";

const PRESET_CURRENCIES = [
  { code: "USD", label: "USD — US Dollar" },
  { code: "INR", label: "INR — Indian Rupee" },
  { code: "EUR", label: "EUR — Euro" },
  { code: "GBP", label: "GBP — British Pound" },
  { code: "CAD", label: "CAD — Canadian Dollar" },
  { code: "AUD", label: "AUD — Australian Dollar" },
] as const;

export default function PreferencesPage() {
  const preferencesQuery = usePreferences();
  const updateMutation = useUpdatePreferences();
  const clearMutation = useClearPreferences();

  const [draftCurrency, setDraftCurrency] = useState<string | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const savedCurrency = preferencesQuery.data?.currency ?? null;
  const inputCurrency = draftCurrency ?? savedCurrency ?? "";
  const isBusy = updateMutation.isPending || clearMutation.isPending;

  const handleSave = async (event: FormEvent) => {
    event.preventDefault();
    setValidationError(null);
    setStatusMessage(null);

    const normalized = inputCurrency.trim().toUpperCase();
    const parsed = preferenceUpdateSchema.safeParse({ currency: normalized });
    if (!parsed.success) {
      setValidationError(
        "Enter a valid 3-letter uppercase ISO currency code (e.g. USD, INR).",
      );
      return;
    }

    try {
      const saved = await updateMutation.mutateAsync(parsed.data);
      setDraftCurrency(null);
      setStatusMessage(
        `Default reporting currency saved as ${saved.currency}.`,
      );
    } catch {
      // Error renders cleanly from mutation state without discarding user input.
    }
  };

  const handleReset = async () => {
    setValidationError(null);
    setStatusMessage(null);
    try {
      await clearMutation.mutateAsync();
      setDraftCurrency("");
      setStatusMessage(
        "Default currency cleared. New searches will use each market's native currency.",
      );
    } catch {
      // Preserve UI accuracy when reset fails (e.g. 503).
    }
  };

  const mutationError =
    validationError ??
    updateMutation.error?.message ??
    clearMutation.error?.message ??
    null;

  return (
    <div className="mx-auto max-w-2xl px-4 py-8 sm:px-6 sm:py-10">
      <div className="space-y-6">
        <header className="space-y-1.5">
          <h2 className="text-2xl font-semibold tracking-[-0.02em] text-ink">
            User preferences
          </h2>
          <p className="max-w-[60ch] text-[14px] leading-relaxed text-ink-2">
            Set a default reporting currency for new market research runs.
            Requests that name a currency explicitly always override this
            preference, and existing completed briefs never change
            retroactively.
          </p>
        </header>

        {preferencesQuery.isPending ? (
          <div
            role="status"
            className="rounded-card border border-line bg-surface p-5 text-sm text-ink-2"
          >
            Loading saved preferences…
          </div>
        ) : preferencesQuery.error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-red/30 bg-red/5 p-5 text-sm text-ink"
          >
            <span>{preferencesQuery.error.message}</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => preferencesQuery.refetch()}
            >
              Try again
            </Button>
          </div>
        ) : (
          <form
            onSubmit={handleSave}
            className="space-y-5 rounded-card border border-line bg-surface p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-4">
              <div className="flex items-center gap-2">
                <Coins aria-hidden className="size-4 text-ink-3" />
                <span className="text-sm font-medium text-ink">
                  Default reporting currency
                </span>
              </div>
              <span className="rounded-chip border border-line bg-inset px-2.5 py-0.5 text-xs font-medium text-ink tabular-nums">
                {savedCurrency
                  ? `Saved: ${savedCurrency}`
                  : "Unset (market native)"}
              </span>
            </div>

            <div className="space-y-2.5">
              <p className="text-xs font-medium text-ink-2">Quick select</p>
              <div className="flex flex-wrap gap-2">
                {PRESET_CURRENCIES.map((preset) => {
                  const selected =
                    inputCurrency.trim().toUpperCase() === preset.code;
                  return (
                    <button
                      key={preset.code}
                      type="button"
                      disabled={isBusy}
                      aria-pressed={selected}
                      onClick={() => {
                        setValidationError(null);
                        setStatusMessage(null);
                        setDraftCurrency(preset.code);
                      }}
                      className={`rounded-control border px-3 py-1.5 text-xs font-medium transition-colors duration-150 disabled:opacity-50 ${
                        selected
                          ? "border-accent-500 bg-accent-tint/60 text-ink"
                          : "border-line bg-inset/50 text-ink-2 hover:border-line-strong hover:text-ink"
                      }`}
                    >
                      {preset.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="currency-code">ISO currency code</Label>
              <Input
                id="currency-code"
                name="currency"
                type="text"
                inputMode="text"
                maxLength={3}
                autoComplete="off"
                placeholder="USD or INR"
                disabled={isBusy}
                value={inputCurrency}
                aria-invalid={Boolean(validationError)}
                onChange={(event) => {
                  setValidationError(null);
                  setStatusMessage(null);
                  setDraftCurrency(event.target.value.toUpperCase());
                }}
                className="max-w-44 uppercase"
              />
              <p className="text-xs text-ink-3">
                Three-letter ISO 4217 code (for example, USD or INR).
              </p>
            </div>

            {mutationError && (
              <p role="alert" className="text-xs text-destructive">
                {mutationError}
              </p>
            )}

            {statusMessage && !mutationError && (
              <p
                role="status"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-green"
              >
                <Check aria-hidden className="size-3.5" />
                {statusMessage}
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
              <Button
                type="button"
                variant="outline"
                disabled={isBusy || savedCurrency === null}
                onClick={handleReset}
              >
                <RotateCcw aria-hidden className="size-3.5" />
                <span>
                  {clearMutation.isPending ? "Resetting…" : "Reset preference"}
                </span>
              </Button>

              <Button type="submit" variant="default" disabled={isBusy}>
                {updateMutation.isPending ? "Saving…" : "Save currency"}
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
