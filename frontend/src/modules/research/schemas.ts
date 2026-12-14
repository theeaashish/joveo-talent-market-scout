import { z } from "zod";
import { currencySchema as currency } from "@/lib/api/schemas";

// Python str.strip uses Unicode whitespace, including some controls rejected below.
const strip = (value: string) =>
  value.replace(/^\p{White_Space}+|\p{White_Space}+$/gu, "");

function publicText(max: number, trim = false) {
  return z
    .string()
    .refine((value) => strip(value).length > 0, "Enter a nonblank value.")
    .refine(
      (value) => !/[\p{Cc}@]|https?:\/\/|(?:\p{Nd}[ .()+-]*){8}/u.test(value),
      "Use public hiring criteria without contacts, URLs or control characters.",
    )
    .transform((value) => (trim ? strip(value) : value))
    .refine(
      (value) => Array.from(value).length <= max,
      `Use at most ${max} characters.`,
    );
}

const name = publicText(120);
const level = publicText(40);
const skills = z.array(publicText(60)).max(8);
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
    review_plan: z.literal(false).optional(),
  })
  .refine((request) =>
    Boolean(request.request_text || request.role || request.location),
  );

export const scopeSchema = z.strictObject({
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
  preferred_skills: skills.optional(),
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

export const clarificationSchema = z.strictObject({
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

export type Clarification = z.infer<typeof clarificationSchema>;

const answer = publicText(240, true);
const selectionSchema = z.strictObject({
  option: answer,
  text: answer.nullish(),
});

function answerFor(options: string[]) {
  return z.union([answer, selectionSchema]).superRefine((value, ctx) => {
    const selection = typeof value === "string" ? null : value;
    if (selection && !options.includes(selection.option)) {
      ctx.addIssue({ code: "custom", message: "Unknown option." });
      return;
    }
    if (selection && selection.option !== "Other" && selection.text != null) {
      ctx.addIssue({ code: "custom", message: "Custom text requires Other." });
      return;
    }
    const text =
      typeof value === "string"
        ? value
        : value.option === "Other"
          ? value.text
          : value.option;
    if (!text || text.toLowerCase() === "other") {
      ctx.addIssue({
        code: "custom",
        message: "Provide a custom answer for Other.",
      });
    }
  });
}

export function clarificationResponseSchema(pause: Clarification) {
  const fields = Object.fromEntries(
    pause.questions.map(({ id, options }) => [id, answerFor(options)]),
  );
  return z.strictObject({
    kind: z.literal("clarification"),
    pause_id: z.literal(pause.pause_id),
    answers: z.strictObject(fields),
  });
}

export type ClarificationResponse = z.infer<
  ReturnType<typeof clarificationResponseSchema>
>;

export const positive = z.int().positive();
export const count = z.int().nonnegative();
export const country = z.string().regex(/^[A-Z]{2}$/);
export const days = z.literal([30, 45, 60]);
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

export const stopReason = z.enum([
  "TARGET_MET",
  "ROUNDS_EXHAUSTED",
  "SCOPE_EXHAUSTED",
  "STALLED",
  "BUDGET",
  "PROVIDER_ERROR",
  "MODEL_ERROR",
]);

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
    exclusions: z.record(z.string(), count).optional(),
    reason: stopReason,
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
export const runIdSchema = z.guid().toLowerCase();

export const runViewSchema = z.object({
  id: runIdSchema,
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
  activities: z
    .array(activitySchema)
    .max(128)
    .refine(
      (entries) =>
        entries.every(
          (entry, index) =>
            !index || entry.sequence > entries[index - 1].sequence,
        ),
      "Expected increasing activity sequences.",
    ),
});

export type HiringRequest = z.infer<typeof hiringRequestSchema>;
export type Activity = z.infer<typeof activitySchema>;
export type RunView = z.infer<typeof runViewSchema>;
