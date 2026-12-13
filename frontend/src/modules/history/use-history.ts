"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import {
  historyQueryOptions,
  retainedHistory,
  type HistoryFilters,
} from "./api";

export function useHistory(filters?: HistoryFilters) {
  return useInfiniteQuery({
    ...historyQueryOptions(filters),
    // Timers can be delayed in a suspended tab.
    select: (data) => retainedHistory(data, Date.now()),
  });
}
