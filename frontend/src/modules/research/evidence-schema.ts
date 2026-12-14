import { z } from "zod";
import { currencySchema, nextCursor, pageLimit } from "@/lib/api/schemas";
import { confidence, decimal, dimension } from "./report-schema";
import { count, positive } from "./schemas";

export const evidenceFiltersSchema = z.strictObject({
  fact_id: z
    .string()
    .min(1)
    .refine((value) => Array.from(value).length <= 200)
    .optional(),
  set: z.enum(["support", "base"]).default("support"),
  limit: pageLimit,
  order: z.enum(["id", "relevance"]).optional(),
});

const timestamp = z.iso.datetime({ offset: true });
const text = z.string().nullable();
const span = z
  .string()
  .min(1)
  .refine((value) => Array.from(value).length <= 200)
  .nullable();
const evidenceId = z.string().min(1).max(40);

const extraction = z.strictObject({
  evidence_id: evidenceId,
  employer: span,
  recency: span,
  pay: span,
  period: span,
  currency: span,
  work_mode: span,
  skills: z
    .array(
      z
        .string()
        .min(1)
        .refine((value) => Array.from(value).length <= 60),
    )
    .max(8),
});
const pay = z.strictObject({
  source: z.enum(["provider", "text", "none"]),
  disclosed: z.boolean(),
  low: decimal.nullable(),
  high: decimal.nullable(),
  currency: currencySchema.nullable(),
  period: text,
  factor: positive.nullable(),
  annual: decimal.nullable(),
  reason: text,
});

// build_index projects selected Posting fields. evidence_page attaches the
// fact metadata per row and omits both private ID lists.
const item = z
  .strictObject({
    evidence_id: evidenceId,
    provider: z.string(),
    provider_id: text,
    title: z.string(),
    company: text,
    location: text,
    created: timestamp.nullable(),
    url: z.url({ protocol: /^https$/ }).nullable(),
    origins: z
      .array(
        z.strictObject({
          round_index: count,
          page: positive,
          position: positive,
          retrieved_at: timestamp,
          provider_id: text,
        }),
      )
      .min(1),
    skill_spans: z.record(z.string(), z.string()),
    salary_min: text,
    salary_max: text,
    salary_currency: currencySchema.nullable(),
    salary_period: z.enum(["year", "month", "week", "hour"]).nullable(),
    salary_is_predicted: z.boolean().nullable(),
    full_time: z.boolean().nullable(),
    snippet_incomplete: z.boolean(),
    extraction: extraction.nullable(),
    pay,
    calculation: z
      .strictObject({
        dimension,
        calculation: z.string(),
        unit: z.string(),
        coverage: count,
        confidence,
        reasons: z.array(z.string()),
      })
      .nullable(),
  })
  .refine(
    (row) => !row.extraction || row.extraction.evidence_id === row.evidence_id,
  );

export const evidencePageSchema = z.strictObject({
  items: z.array(item).max(100),
  next_cursor: nextCursor,
});
export type EvidenceFilters = z.input<typeof evidenceFiltersSchema>;
export type EvidencePage = z.infer<typeof evidencePageSchema>;
