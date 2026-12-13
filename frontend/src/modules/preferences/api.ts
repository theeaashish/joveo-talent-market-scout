import { queryOptions } from "@tanstack/react-query";
import { z } from "zod";
import { apiRequest } from "@/lib/api/client";
import type { ApiError } from "@/lib/api/errors";
import { currencySchema } from "@/lib/api/schemas";

const preferencesSchema = z.strictObject({
  currency: currencySchema.nullable(),
});
export const preferenceUpdateSchema = z.strictObject({
  currency: currencySchema,
});
export type Preferences = z.infer<typeof preferencesSchema>;
export type PreferenceUpdate = z.infer<typeof preferenceUpdateSchema>;

export const preferenceKeys = {
  current: ["preferences"] as const,
  update: ["preferences", "update"] as const,
  clear: ["preferences", "clear"] as const,
};

export function preferencesQueryOptions() {
  return queryOptions<Preferences, ApiError>({
    queryKey: preferenceKeys.current,
    async queryFn({ signal }) {
      const response = await apiRequest("/preferences", preferencesSchema, {
        signal,
      });
      return response.data;
    },
  });
}

export async function updatePreferences(input: PreferenceUpdate) {
  const body = preferenceUpdateSchema.parse(input);
  const response = await apiRequest("/preferences", preferenceUpdateSchema, {
    method: "PUT",
    body,
  });
  return response.data;
}

export async function clearPreferences() {
  await apiRequest("/preferences", z.void(), { method: "DELETE" });
  return { currency: null };
}
