"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ZodError } from "zod";
import type { ApiError } from "@/lib/api/errors";
import {
  clearPreferences,
  preferenceKeys,
  preferencesQueryOptions,
  updatePreferences,
  type Preferences,
  type PreferenceUpdate,
} from "./api";

export function usePreferences() {
  return useQuery(preferencesQueryOptions());
}

function usePreferenceWrite() {
  const client = useQueryClient();
  return {
    scope: { id: "preferences" },
    retry: false,
    networkMode: "always" as const,
    async onSuccess(saved: Preferences) {
      const queryKey = preferenceKeys.current;
      await client.cancelQueries({ queryKey, exact: true });
      client.setQueryData(queryKey, saved);
    },
  };
}

export function useUpdatePreferences() {
  return useMutation<PreferenceUpdate, ApiError | ZodError, PreferenceUpdate>({
    ...usePreferenceWrite(),
    mutationKey: preferenceKeys.update,
    mutationFn: updatePreferences,
  });
}

export function useClearPreferences() {
  return useMutation<Preferences, ApiError>({
    ...usePreferenceWrite(),
    mutationKey: preferenceKeys.clear,
    mutationFn: clearPreferences,
  });
}
