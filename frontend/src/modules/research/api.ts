import { queryOptions } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { researchKeys } from "./query-keys";
import { runViewSchema } from "./schemas";

export function runQueryOptions(id: string) {
  const runId = runViewSchema.shape.id.parse(id);

  return queryOptions({
    queryKey: researchKeys.run(runId),
    queryFn: async ({ signal }) => {
      const response = await apiRequest(`/runs/${runId}`, runViewSchema, {
        signal,
      });
      return response.data;
    },
  });
}
