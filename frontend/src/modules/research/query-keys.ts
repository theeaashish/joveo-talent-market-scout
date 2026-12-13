export const researchKeys = {
  all: ["research"] as const,
  run: (id: string) => [...researchKeys.all, "runs", id] as const,
};
