import { z } from "zod";

function publicText(max: number) {
  return z
    .string()
    .refine(
      (value) =>
        value.trim().length > 0 &&
        Array.from(value).length <= max &&
        !/[\p{Cc}@]|https?:\/\/|(?:\p{Nd}[ .()+-]*){8}/u.test(value),
    );
}

const name = publicText(120);
const level = publicText(40);
const skills = z.array(publicText(60)).max(8);
const currency = z.string().regex(/^[A-Z]{3}$/);
const mode = z.enum(["any", "remote", "hybrid", "on_site"]);
const field = z.enum([
  "role",
  "location",
  "seniority",
  "work_mode",
  "required_skills",
  "currency",
]);
const source = z.enum([
  "clarification",
  "structured",
  "prose",
  "memory",
  "native",
  "default",
]);
const resultKind = z.enum(["brief", "no_evidence"]);

// HiringRequest serializes supplied fields only. Defaults change idempotent replay.
export const hiringRequestSchema = z
  .strictObject({
    request_text: publicText(2000).optional(),
    role: name.optional(),
    location: name.optional(),
    seniority: level.optional(),
    work_mode: mode.optional(),
    required_skills: skills.optional(),
    currency: currency.optional(),
    target: z.int().min(1).max(300).optional(),
    review_plan: z.boolean().optional(),
  })
  .refine((request) =>
    Boolean(request.request_text || request.role || request.location),
  );

const scopeSchema = z.strictObject({
  role: name.nullable(),
  candidate_titles: z.array(name),
  location: name.nullable(),
  country: z.string().nullable(),
  geography: z.enum([
    "city",
    "region",
    "statewide",
    "country",
    "ambiguous",
    "missing",
  ]),
  region: name.nullish(),
  seniority: level.nullable(),
  work_mode: mode,
  required_skills: skills,
  currency_decision: z.strictObject({
    requested: currency.nullable(),
    native: currency.nullable(),
    selected: currency.nullable(),
    origin: source.nullable(),
    mismatch: z.boolean(),
  }),
  provenance: z.partialRecord(field, source),
  overrides: z.partialRecord(
    field,
    z.union([z.string(), z.array(z.string()), z.null()]),
  ),
});

const clarificationSchema = z.strictObject({
  kind: z.literal("clarification").default("clarification"),
  pause_id: z.string(),
  questions: z.array(
    z.strictObject({
      id: z.string(),
      field,
      text: z.string(),
      options: z.array(z.string()),
    }),
  ),
  expires_at: z.string().nullable(),
});

const positive = z.int().positive();
const count = z.int().nonnegative();
const country = z.string().regex(/^[A-Z]{2}$/);
const days = z.literal([30, 45, 60]);
const page = { days, page: positive };
const counts = { raw: count, duplicates: count, eligible: count };
const seconds = z.number().positive();

function entry<const K extends string, P extends z.ZodRawShape>(
  kind: K[],
  payload: P,
) {
  return z.strictObject({
    sequence: positive,
    timestamp: z.iso.datetime({ offset: true }),
    kind: z.literal(kind),
    payload: z.strictObject(payload),
  });
}

export const activitySchema = z.discriminatedUnion("kind", [
  entry(["intake_started"], { turn: positive }),
  entry(["clarification_requested", "answers_accepted"], {
    turn: positive,
    questions: positive,
  }),
  entry(["scope_resolved"], {
    role: name,
    location: name,
    country,
    target: positive,
  }),
  entry(
    [
      "planning_started",
      "statistics_started",
      "report_started",
      "report_fallback",
    ],
    {},
  ),
  entry(["query_selected"], {
    days,
    query: name,
    where: z.union([name, z.literal("")]),
    country,
  }),
  entry(["search_broadened"], {
    days,
    reason: z.literal("below_target"),
    eligible: count,
    promoted: count,
  }),
  entry(["fetch_started", "fetch_retry", "fetch_failed"], page),
  entry(["fetch_wait"], {
    ...page,
    seconds,
    reason: z.enum(["rate_limit", "transient"]),
  }),
  entry(["page_filtered"], { ...page, ...counts }),
  entry(["search_finished"], {
    ...counts,
    reason: z.enum([
      "TARGET_MET",
      "ROUNDS_EXHAUSTED",
      "SCOPE_EXHAUSTED",
      "STALLED",
      "BUDGET",
      "PROVIDER_ERROR",
      "MODEL_ERROR",
    ]),
  }),
  entry(["analysis_started"], { batches: positive, postings: positive }),
  entry(["batch_finished"], {
    batch: positive,
    analysed: count,
    failed: count,
    skipped: count,
  }),
  entry(["quota_wait"], { call: positive, seconds }),
  entry(["model_retry"], { call: positive }),
  entry(["model_attempt_failed"], {
    call: positive,
    reason: z.enum(["invalid_output", "unavailable", "transient"]),
  }),
  entry(["completed"], { result_kind: resultKind }),
  entry(["failed"], { code: z.string().regex(/^[A-Z_]{1,64}$/) }),
]);

const datetime = z.iso.datetime({ offset: true, local: true });
export const runViewSchema = z.object({
  id: z.guid(),
  status: z.enum([
    "queued",
    "running",
    "awaiting_clarification",
    "completed",
    "failed",
  ]),
  stage: z.enum(["intake", "plan", "search", "analysis", "report", "finished"]),
  created_at: datetime,
  updated_at: datetime,
  expires_at: datetime.nullable(),
  request: hiringRequestSchema,
  resolved_scope: scopeSchema.nullable(),
  pause: clarificationSchema.nullable(),
  result_kind: resultKind.nullable(),
  warnings: z.array(z.string()),
  problem: z
    .object({
      code: z.string(),
      message: z.string(),
      next_action: z.string(),
      retryable: z.boolean(),
    })
    .nullable(),
  activities: z.array(activitySchema),
});

export type HiringRequest = z.infer<typeof hiringRequestSchema>;
export type Activity = z.infer<typeof activitySchema>;
export type RunView = z.infer<typeof runViewSchema>;
