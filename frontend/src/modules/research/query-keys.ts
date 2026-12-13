export const researchKeys = {
  all: ["research"] as const,
  run: (id: string) => [...researchKeys.all, "runs", id.toLowerCase()] as const,
  submission: (scope: string) =>
    [...researchKeys.all, "submission", scope] as const,
};
