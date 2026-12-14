import { z } from "zod";
import { currencySchema } from "@/lib/api/schemas";
import {
  clarificationSchema,
  count,
  country,
  days,
  hiringRequestSchema,
  positive,
  runIdSchema,
  scopeSchema,
  stopReason,
} from "./schemas";

export const confidence = z.enum(["Low", "Medium", "High"]);
export const dimension = z.enum(["demand", "compensation", "skills"]);
// Pydantic serializes Decimal as text, including trailing zeros and exponents.
export const decimal = z.string().regex(/^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/);

const timestamp = z.iso.datetime({ offset: true });
const strings = z.array(z.string());
const textMap = z.record(z.string(), z.string());
const factId = z.string().min(1);
const references = z.array(factId).min(1);
const rank = z.strictObject({
  name: z.string(),
  count: positive,
  fact_id: factId,
});

const metrics = z.strictObject({
  n: positive,
  a: positive,
  k: count,
  f: count,
  h: count,
  r: count,
  j: count,
  l: count,
  unknown_dates: count,
  newest_age_seconds: z.int().nullable(),
  missing_employers: count,
  distinct_employers: count,
  employers: z.array(rank).max(5),
  titles: z.array(rank).min(1).max(3),
  skills: z.array(rank).max(5),
  d: count,
  c: count,
  disclosure: decimal,
  currency: currencySchema.nullable(),
  period: z.literal("year"),
  q1: decimal.nullable(),
  median: decimal.nullable(),
  q3: decimal.nullable(),
  unavailable: textMap,
});

const plan = z.strictObject({
  role: scopeSchema.shape.role.unwrap(),
  variants: scopeSchema.shape.candidate_titles.max(2),
  country,
  geography: z.enum(["country", "city", "statewide"]),
  location: scopeSchema.shape.location.unwrap(),
  region: scopeSchema.shape.region,
  seniority: scopeSchema.shape.seniority,
  work_mode: scopeSchema.shape.work_mode,
  required_skills: scopeSchema.shape.required_skills,
  preferred_skills: scopeSchema.shape.preferred_skills,
  currency_decision: scopeSchema.shape.currency_decision,
  as_of: timestamp,
  windows_days: z.tuple([z.literal(30), z.literal(45), z.literal(60)]),
  target: positive.max(300),
  source: z.string(),
  limits: z.strictObject({
    page_size: positive.max(50),
    max_pages: positive.max(24),
    max_rows: positive.max(600),
    max_requests: positive.max(26),
    max_retries: count.max(2),
  }),
});

const dispositions = {
  requests: count,
  raw: count,
  skipped: count,
  malformed: count,
  duplicates: count,
  exclusions: z.record(z.string(), count),
};
const attempt = z.strictObject({
  round_index: count,
  days,
  promoted: count,
  selection: z
    .strictObject({ query: z.string(), country, where: z.string(), days })
    .nullable(),
  pages: z.array(
    z.strictObject({
      page: positive,
      failures: strings,
      fingerprint: z.string().nullable(),
      gain: z.int(),
      date_only: count,
      ...dispositions,
    }),
  ),
  outcome: z.enum([
    "target",
    "exhausted",
    "zeros",
    "repeated",
    "budget",
    "failure",
    "local",
  ]),
});

const notes = z.strictObject({
  request: hiringRequestSchema,
  exchanges: z.array(
    z.strictObject({
      pause_id: z.string(),
      questions: clarificationSchema.shape.questions,
      answers: textMap,
    }),
  ),
  plan,
  attempts: z.array(attempt).min(1).max(3),
  stop_reason: stopReason,
  stats: z.strictObject({
    ...dispositions,
    pages: count,
    excluded: count,
    overflow: count,
    retained: count,
  }),
  n: count,
  a: count,
  failed: z.record(z.string(), strings),
  skipped: z.record(z.string(), strings),
  truncated: strings,
  incomplete_snippets: strings,
  ordering: z.string(),
  warnings: strings,
  limitations: strings,
  usage: z.array(
    z.strictObject({
      stage: z.string(),
      model: z.string(),
      outcome: z.enum(["valid", "invalid_output", "transient", "unavailable"]),
      quota_exhausted: z.boolean(),
      reserved: count,
      input_tokens: count.nullable(),
      output_tokens: count.nullable(),
      thinking_tokens: count.nullable(),
      seconds: z.number().nonnegative(),
    }),
  ),
  fallback: z.boolean(),
  versions: textMap,
});

const report = {
  schema_version: positive,
  policy_version: positive,
  run_id: runIdSchema,
  scope: scopeSchema,
  attribution: z.string(),
  as_of: timestamp,
};
const sentence = z.strictObject({
  text: z.string().min(1),
  fact_ids: references,
});
const brief = z.strictObject({
  ...report,
  kind: z.literal("brief"),
  run_notes: notes.extend({ n: positive, a: positive }),
  summary: z.array(sentence).min(2).max(3),
  metrics,
  insights: z
    .array(
      sentence.extend({
        id: factId,
        dimension,
        confidence,
        reasons: strings.min(1),
        support_count: count,
        base_count: count,
      }),
    )
    .min(1),
  recommendations: z.strictObject({
    title: z.string(),
    band: z.tuple([decimal, decimal]).nullable(),
    skills: strings.max(3),
    fact_ids: references,
    reasons: strings,
  }),
  outlook: z.strictObject({
    label: z.enum(["Favourable", "Competitive", "Hard to fill"]),
    basis: z.enum(["proxy", "planning_assumption"]),
    confidence,
    reason: z.string().min(1),
    fact_ids: references,
  }),
});

const noEvidence = z.strictObject({
  ...report,
  kind: z.literal("no_evidence"),
  run_notes: notes.extend({
    n: z.literal(0),
    a: z.literal(0),
    stop_reason: z.enum(["ROUNDS_EXHAUSTED", "SCOPE_EXHAUSTED"]),
    stats: notes.shape.stats.extend({
      retained: z.literal(0),
      pages: positive,
      skipped: z.literal(0),
    }),
  }),
  reason: z.string(),
  unavailable: z
    .array(dimension)
    .refine((values) => new Set(values).size === 3),
  next_search: z.string(),
});

export const reportSchema = z.discriminatedUnion("kind", [brief, noEvidence]);
export type ResearchReport = z.infer<typeof reportSchema>;
