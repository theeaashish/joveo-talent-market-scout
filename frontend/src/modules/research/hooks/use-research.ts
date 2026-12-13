"use client";

import { useQuery } from "@tanstack/react-query";
import { runQueryOptions } from "../api";

export function useResearch(id: string) {
  return useQuery(runQueryOptions(id));
}
