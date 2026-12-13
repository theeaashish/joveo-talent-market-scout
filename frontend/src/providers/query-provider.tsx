"use client";

import {
  environmentManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { ApiError } from "@/lib/api/errors";
import { observeResearchCache } from "@/modules/research/cache";

export function makeQueryClient() {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        retry(count, error) {
          if (count >= 2 || !(error instanceof ApiError)) return false;
          return (
            error.kind === "network" ||
            (error.kind === "http" &&
              [408, 502, 503, 504].includes(error.status ?? 0))
          );
        },
      },
      mutations: { retry: false },
    },
  });
  observeResearchCache(client);
  return client;
}

let browserClient: QueryClient | undefined;

function getQueryClient() {
  if (environmentManager.isServer()) return makeQueryClient();
  return (browserClient ??= makeQueryClient());
}

export function QueryProvider({ children }: { children: React.ReactNode }) {
  return (
    <QueryClientProvider client={getQueryClient()}>
      {children}
    </QueryClientProvider>
  );
}
