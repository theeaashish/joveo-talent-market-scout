"use client";

import { Suspense, use } from "react";
import { notFound } from "next/navigation";
import { useResearch } from "@/modules/research/hooks/use-research";
import { runIdSchema } from "@/modules/research/schemas";

function Status({ id }: { id: string }) {
  const { data, error } = useResearch(id);
  if (error?.status === 404) return <p>Research unavailable or expired.</p>;
  if (error) return <p>{error.message}</p>;
  return <p>{data?.status ?? "Loading research…"}</p>;
}

function Investigation({ params }: PageProps<"/research/[id]">) {
  const id = runIdSchema.safeParse(use(params).id);
  if (!id.success) notFound();
  return (
    <div className="px-4 py-6 sm:px-6">
      <Status id={id.data} />
    </div>
  );
}

export default function Page(props: PageProps<"/research/[id]">) {
  return (
    <Suspense fallback={null}>
      <Investigation {...props} />
    </Suspense>
  );
}
